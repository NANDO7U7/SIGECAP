"""Importación y exportación del Excel institucional del PIF.

Las vistas de apps/capacitaciones/views.py solo traducen a HTTP y registran en el log;
la lógica de lectura y escritura del libro vive aquí.

Posiciones fijas de la hoja «Registro» (índice 0): la importación lee los montos de las
columnas 15-20 y la exportación escribe los 7 montos en las columnas 16-22 (1-based).
No cambie el orden de ENCABEZADOS_REGISTRO sin cambiar también la importación.

Defensas de entrada (OWASP «Unrestricted File Upload» y XML External Entities):
  1. extensión y tamaño del archivo subido;
  2. firma ZIP y partes mínimas de un libro OOXML, para rechazar PDF u otros ZIP renombrados;
  3. tamaño descomprimido declarado (bomba ZIP) y número de partes;
  4. openpyxl en modo read_only + data_only (streaming, sin fórmulas ni macros);
  5. filas y columnas máximas, comprobadas antes de escribir nada en la base de datos.
El XML lo analiza defusedxml (openpyxl lo usa automáticamente si está instalado), que
rechaza DTD con entidades (XXE, «billion laughs»).
"""
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import InvalidOperation
from xml.etree.ElementTree import ParseError

import openpyxl
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import range_boundaries
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet._reader import FORMULA_TAG, VALUE_TAG, WorkSheetParser

from apps.catalogos.codigos_proyecto import esperar_turno_de_alta
from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.core.codigos import anio_desde_fecha, siguiente_codigo_capacitacion
from apps.core.money import USD_EXCEL_FORMAT
from apps.core.montos import validar_monto
from apps.core.permissions import catalog_get_or_create, puede_ver_montos
from apps.costos.models import GastoCapacitacion
from apps.costos.totales import DESCRIPCION_COSTO_PUBLICADO, es_copia_del_costo_publicado
from apps.personas.models import Persona

from ..models import Capacitacion

EXTENSIONES_PERMITIDAS = ('.xlsx', '.xlsm')
MAX_TAMANO_ARCHIVO = 15 * 1024 * 1024  # bytes del archivo subido (comprimido)

FIRMA_ZIP = b'PK\x03\x04'  # cabecera local del primer miembro de todo .xlsx/.xlsm
PARTES_OOXML_OBLIGATORIAS = ('[Content_Types].xml', 'xl/workbook.xml')
MAX_BYTES_DESCOMPRIMIDOS = 50 * 1024 * 1024  # suma de tamaños declarados de todas las partes
MAX_PARTES_ZIP = 1000
MAX_FILAS = 5000            # filas con datos por hoja
MAX_FILAS_RECORRIDAS = 50000  # incluidas las vacías con formato; acota el recorrido
MAX_HORAS = 2_147_483_647    # máximo de la columna en PostgreSQL
MAX_COLUMNAS = 200          # la plantilla oficial declara 105 (A:DA) por el formato

MENSAJE_SIN_ARCHIVO = 'No se adjuntó ningún archivo Excel.'
MENSAJE_EXTENSION = 'Formato no permitido. Solo se aceptan archivos Excel (.xlsx o .xlsm).'
MENSAJE_TAMANO = 'El archivo excede el tamaño máximo permitido (15 MB).'
MENSAJE_PLANTILLA_NO_VALIDA = 'El archivo no corresponde a la plantilla PIF o contiene valores no válidos.'
MENSAJE_NO_ES_EXCEL = 'El archivo no corresponde a la plantilla PIF: no es un libro de Excel (.xlsx o .xlsm) válido.'
MENSAJE_CONTENIDO_EXCESIVO = 'El archivo no corresponde a la plantilla PIF: su contenido descomprimido es demasiado grande.'

# Archivo dañado, XML mal formado o con entidades (defusedxml lanza ValueError),
# columnas faltantes o celdas con valores no numéricos.
ERRORES_DE_FORMATO = (
    InvalidFileException, zipfile.BadZipFile, ParseError, InvalidOperation,
    IndexError, KeyError, TypeError, ValueError,
)

ENCABEZADOS_REGISTRO = [
    "Tipo\n(taller, conferencia, congreso, curso, diplomado, etc.)",
    "Proveedor",
    "Contacto",
    "Localidad (nacional/internacional)",
    "Modalidad (presencial/virtual)",
    "Nombre del evento",
    "Lugar",
    "Fechas de la formación",
    "Horario",
    "Horas totales de duración de la formación",
    "Nombre del participante(s)",
    "Puesto",
    "Unidad/Facultad beneficiada",
    "Código de Proyecto",
    "Área\nsegún programa integral de formación",
    "COSTO PUBLICADO DE LA FORMACIÓN (USD) (incluir monto total por todos los participantes)",
    "Inversión en Honorarios por capacitación/inscripción/comisiones por transferencia (USD)",
    "Inversión en Materiales (USD)",
    "Viáticos de Alimentación (USD)",
    "Gastos por Transporte (USD)",
    "Gastos por Alojamiento (USD)",
    "TOTAL (USD)",
    "Comentarios/Observaciones",
    "Estado",
]
PRIMERA_COLUMNA_MONTOS = 16  # 1-based: «COSTO PUBLICADO …»
ULTIMA_COLUMNA_MONTOS = 22   # 1-based: «TOTAL (USD)»

ENCABEZADOS_PARTICIPANTES = [
    "ID Capacitación", "Código Evento", "Evento", "Fecha", "Participante", "Puesto",
    "Horas programadas", "Proyecto", "Área PIF", "Estado del curso",
    "Horas completadas", "Horas acreditadas", "Estado de aprobación",
]

# Prefijos con los que Excel o LibreOffice interpretan un texto como fórmula
# (OWASP «CSV/Formula Injection»): p. ej. =HYPERLINK(...) o @SUM(...) en un nombre.
PREFIJOS_FORMULA = ('=', '+', '-', '@', '\t', '\r')

# Rubro de GastoCapacitacion por columna de monto de la plantilla (índice 0).
RUBROS_IMPORTACION = (
    (16, 'Inscripción / Honorarios', 'Ejecutado'),
    (17, 'Materiales y Didácticos', 'Ejecutado'),
    (18, 'Alimentación / Coffee Break', 'Ejecutado'),
    (19, 'Transporte / Pasajes', 'Ejecutado'),
    (20, 'Viáticos y Hospedaje', 'Ejecutado'),
    (15, 'Otro', 'Planificado'),  # costo publicado
)


HOJA_GASTOS_SIN_COLUMNA = 'Gastos sin columna'
ENCABEZADOS_GASTOS_SIN_COLUMNA = [
    'Evento', 'Fecha', 'Rubro', 'Planificado (USD)', 'Ejecutado (USD)', 'Estado', 'Comprobante', 'Descripción',
    'TOTAL del evento (USD)',
]
COLUMNA_TIPO = 0
COLUMNA_NOMBRE = 5
COLUMNA_HORAS = 9
COLUMNA_COSTO_PUBLICADO = 15
COLUMNA_TOTAL = 21


class ArchivoExcelNoValido(Exception):
    """Rechazo del archivo. `mensaje` es apto para el usuario: nunca lleva detalles internos."""

    def __init__(self, mensaje):
        super().__init__(mensaje)
        self.mensaje = mensaje


@dataclass(frozen=True)
class ResultadoImportacion:
    importadas: int
    notas_omitidas: int
    filas_sin_desglose: tuple = ()
    # Años de inicio de lo importado: la Consola PIF filtra por año y debe abrir en ellos.
    anios: tuple = ()

    @property
    def advertencia(self):
        """Aviso para el usuario si hay gastos que las columnas del archivo no permiten recuperar."""
        if not self.filas_sin_desglose:
            return ''
        palabra = 'la fila' if len(self.filas_sin_desglose) == 1 else 'las filas'
        return (f'Atención: en {palabra} {_rangos(self.filas_sin_desglose)} hay gastos sin columna propia o el '
                'TOTAL no corresponde a sus rubros. Esos gastos (certificación, alquiler u otros) no se importaron: '
                'regístrelos en la administración de gastos. Su detalle está en la hoja '
                f'«{HOJA_GASTOS_SIN_COLUMNA}», si el archivo la trae.')


def validar_archivo_excel(archivo, *, nombre=None, tamano=None):
    """Comprobaciones previas a abrir el libro. Lanza ArchivoExcelNoValido.

    `archivo` es un objeto binario con seek(); para una ruta en disco (comando de gestión)
    pase el archivo abierto en modo 'rb' junto con su nombre y tamaño.
    """
    if archivo is None:
        raise ArchivoExcelNoValido(MENSAJE_SIN_ARCHIVO)
    nombre = archivo.name if nombre is None else nombre
    tamano = archivo.size if tamano is None else tamano
    if not str(nombre or '').lower().endswith(EXTENSIONES_PERMITIDAS):
        raise ArchivoExcelNoValido(MENSAJE_EXTENSION)
    if tamano > MAX_TAMANO_ARCHIVO:
        raise ArchivoExcelNoValido(MENSAJE_TAMANO)
    validar_contenedor_ooxml(archivo)


def validar_contenedor_ooxml(archivo):
    """Firma ZIP, partes mínimas de un libro OOXML y límites de descompresión.

    Solo lee el directorio central del ZIP: no descomprime nada. El límite usa el tamaño
    declarado de cada parte, que zipfile hace cumplir al leer (trunca la salida a ese
    tamaño y comprueba el CRC), así que una parte no puede descomprimir más de lo declarado.
    """
    archivo.seek(0)
    firma = archivo.read(len(FIRMA_ZIP))
    archivo.seek(0)
    if firma != FIRMA_ZIP:
        raise ArchivoExcelNoValido(MENSAJE_NO_ES_EXCEL)
    try:
        with zipfile.ZipFile(archivo) as contenedor:
            partes = contenedor.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError) as error:
        raise ArchivoExcelNoValido(MENSAJE_NO_ES_EXCEL) from error
    finally:
        archivo.seek(0)

    nombres = {parte.filename for parte in partes}
    if not all(obligatoria in nombres for obligatoria in PARTES_OOXML_OBLIGATORIAS):
        raise ArchivoExcelNoValido(MENSAJE_NO_ES_EXCEL)
    if len(partes) > MAX_PARTES_ZIP \
            or sum(parte.file_size for parte in partes) > MAX_BYTES_DESCOMPRIMIDOS:
        raise ArchivoExcelNoValido(MENSAJE_CONTENIDO_EXCESIVO)


def abrir_libro_seguro(archivo):
    """Abre el libro en streaming y sin fórmulas. Cierre el libro con close() al terminar."""
    return openpyxl.load_workbook(archivo, read_only=True, data_only=True)


def validar_dimensiones_hoja(hoja, max_filas=None):
    """Primera pasada, antes de escribir nada: filas con datos y ancho de las filas.

    En read_only cada fila llega con el ancho que declara la hoja (<dimension>), por lo
    que una hoja que declara miles de columnas se rechaza en la primera fila.
    """
    max_filas = MAX_FILAS if max_filas is None else max_filas
    filas_con_datos = 0
    for recorridas, fila in enumerate(hoja.iter_rows(values_only=True), start=1):
        if len(fila) > MAX_COLUMNAS:
            raise ArchivoExcelNoValido(
                f'La hoja «{hoja.title}» supera el máximo de {MAX_COLUMNAS} columnas.')
        if any(valor not in (None, '') for valor in fila):
            filas_con_datos += 1
        if filas_con_datos > max_filas or recorridas > MAX_FILAS_RECORRIDAS:
            raise ArchivoExcelNoValido(
                f'La hoja «{hoja.title}» supera el máximo de {max_filas} filas. '
                'Divida el archivo e impórtelo por partes.')


def completar_fila(fila, columnas):
    """En read_only una hoja sin <dimension> entrega filas cortas: se rellenan con None."""
    return tuple(fila) + (None,) * (columnas - len(fila))


def _rangos(numeros):
    """Números ordenados en forma compacta: (2, 3, 4, 7) -> «2-4, 7»."""
    tramos = []
    for numero in numeros:
        if tramos and numero == tramos[-1][1] + 1:
            tramos[-1][1] = numero
        else:
            tramos.append([numero, numero])
    return ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in tramos)


def _total_sin_desglosar(celda_total, montos):
    """True si el TOTAL de la fila incluye gastos que no están en las columnas de rubros.

    Con rubros, si los supera. Sin ellos el TOTAL debe ser el costo publicado: si es otro, menor
    o mayor, corresponde a gastos sin columna. Un TOTAL vacío o cero no dice nada.
    """
    if isinstance(celda_total, bool) or not isinstance(celda_total, (int, float)) or celda_total <= 0:
        return False
    rubros = sum(monto for columna, monto in montos.items() if columna != COLUMNA_COSTO_PUBLICADO)
    if rubros:
        return celda_total - float(rubros) >= 0.005
    return abs(celda_total - float(montos[COLUMNA_COSTO_PUBLICADO])) >= 0.005


def _clave_evento(nombre, fecha):
    """Identifica un evento entre las hojas del libro aunque el usuario reordene las filas."""
    fecha = fecha.strftime('%Y-%m-%d') if isinstance(fecha, datetime) else str(fecha or '')[:10]
    return _texto(nombre), fecha


def _eventos_con_gastos_sin_columna(wb):
    """Eventos de la hoja de detalle que añade la exportación, con su TOTAL: {clave: {totales}}.

    Vacío si el libro no la trae. Solo sirve para avisar, así que admite más filas que «Registro».
    """
    if HOJA_GASTOS_SIN_COLUMNA not in wb.sheetnames:
        return {}
    hoja = wb[HOJA_GASTOS_SIN_COLUMNA]
    validar_dimensiones_hoja(hoja, MAX_FILAS_RECORRIDAS)
    columnas = len(ENCABEZADOS_GASTOS_SIN_COLUMNA)
    eventos = {}
    for fila in hoja.iter_rows(min_row=2, values_only=True):
        if any(fila):
            fila = completar_fila(fila, columnas)
            clave = _clave_evento(*map(desanitizar_celda, fila[:2]))
            eventos.setdefault(clave, set()).add(_importe_celda(fila[columnas - 1]))
    return eventos


def _importe_celda(valor):
    """Importe redondeado de una celda numérica; None si está vacía o no es un número."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return round(float(valor), 2)


def _filas_de_eventos(filas_por_clave, eventos):
    """Filas de «Registro» que corresponden a eventos de la hoja de detalle.

    Varios eventos pueden compartir nombre y fecha: se distinguen por su TOTAL y, si no basta,
    se avisa de todos.
    """
    resultado = set()
    for clave, filas in filas_por_clave.items():
        totales = eventos[clave]
        coinciden = [numero for numero, total in filas if total in totales]
        distinguibles = None not in totales and len(coinciden) >= len(totales)
        resultado.update(coinciden if distinguibles else (numero for numero, _ in filas))
    return resultado


def _texto(valor, por_defecto=''):
    return str(valor or por_defecto).strip()


class _Fila:
    """Lee las celdas de una fila y rechaza el archivo indicando fila y columna."""

    def __init__(self, numero, valores):
        self.numero, self.valores = numero, valores

    def error(self, columna, mensaje):
        return ValidationError(f'Fila {self.numero}, columna {columna + 1}: {mensaje}')

    def comprobar_largo(self, columna, texto, modelo, campo, dato):
        largo = modelo._meta.get_field(campo).max_length
        if len(texto) > largo:
            raise self.error(columna, f'{dato} admite como máximo {largo} caracteres.')
        return texto

    def texto(self, columna, modelo, campo, dato, por_defecto=''):
        return self.comprobar_largo(columna, _texto(self.valores[columna], por_defecto), modelo, campo, dato)

    def lista(self, columna):
        return [p.strip() for p in str(self.valores[columna] or '').split('\n') if p.strip()]

    def comprobar_formulas(self, sin_resultado):
        """Una fórmula sin resultado guardado se leería como una celda vacía."""
        columnas = [columna for columna in sorted(sin_resultado) if columna < len(ENCABEZADOS_REGISTRO)]
        if columnas:
            raise self.error(columnas[0], 'la fórmula no tiene un resultado guardado. Abra el archivo en Excel, '
                                          'guárdelo y vuelva a importarlo.')

    def horas(self, columna):
        """Vacío o cero: 8 horas, como siempre. Menos de una hora cuenta como una."""
        try:
            if isinstance(self.valores[columna], bool):
                raise TypeError
            horas = float(self.valores[columna] or 8)
        except (TypeError, ValueError, OverflowError):
            horas = -1
        if not 0 <= horas <= MAX_HORAS:  # también descarta NaN
            raise self.error(columna, 'las horas deben ser un número válido.')
        return max(1, int(horas))


def importar_registro_pif(request, archivo):
    """Importa la hoja «Registro» (o la primera) creando capacitaciones, participantes y gastos.

    Debe llamarse dentro de una transacción: PermissionDenied y ArchivoExcelNoValido se
    propagan para que la vista revierta todo lo importado.
    """
    validar_archivo_excel(archivo)
    try:
        wb = abrir_libro_seguro(archivo)
        try:
            return _importar_hoja_registro(request, wb)
        finally:
            wb.close()
    except ERRORES_DE_FORMATO as error:
        raise ArchivoExcelNoValido(MENSAJE_PLANTILLA_NO_VALIDA) from error


class _LectorDeFormulas(WorkSheetParser):
    """Anota las celdas con una fórmula cuyo resultado no está guardado: se leen vacías.

    Un texto vacío guardado (t="str" con la etiqueta <v>) sí es un resultado. openpyxl entrega
    ambos casos como None, por eso se mira la celda del XML. En una fórmula matricial solo la
    primera celda lleva la fórmula: las demás de su rango también necesitan un resultado, aunque
    su fila falte en el XML. Solo se anotan las columnas de la plantilla.
    """

    def __init__(self, origen, textos):
        super().__init__(origen, textos, data_only=True)
        self.sin_resultado = {}  # número de fila -> columnas (índice 0)
        self._fin_matriz = {}    # columna (índice 0) -> última fila que calcula una matriz
        self._ultima_fila = 0

    def parse_row(self, row):
        self._pendientes, self._con_resultado = set(), set()
        fin_tipo = self._fin_matriz.get(COLUMNA_TIPO, 0)  # sin las matrices que empiezan en esta fila
        numero, celdas = super().parse_row(row)
        self._pendientes.update(columna for columna, fin in self._fin_matriz.items() if numero <= fin)
        if self._pendientes - self._con_resultado:
            anotadas = self.sin_resultado.setdefault(numero, set())
            anotadas.update(self._pendientes - self._con_resultado)
        self._anotar_fila_ausente(min(fin_tipo, numero - 1))
        self._ultima_fila = max(numero, self._ultima_fila)
        return numero, celdas

    def parse_cell(self, element):
        celda = super().parse_cell(element)
        columna = celda['column'] - 1
        con_resultado = celda['value'] is not None or (
            element.get('t') == 'str' and element.find(VALUE_TAG) is not None)
        if con_resultado:
            self._con_resultado.add(columna)
        formula = element.find(FORMULA_TAG)
        if formula is not None:
            if columna < len(ENCABEZADOS_REGISTRO):
                self._pendientes.add(columna)
            if formula.get('t') in ('array', 'dataTable') and formula.get('ref'):
                self._anotar_matriz(formula.get('ref'))
        return celda

    def terminar(self):
        self._anotar_fila_ausente(self._fin_matriz.get(COLUMNA_TIPO, 0))

    def _anotar_fila_ausente(self, hasta):
        """Anota la primera fila de datos que falta en el XML y cuyo tipo calcula una matriz."""
        fila = max(2, self._ultima_fila + 1)
        if fila <= hasta:
            self.sin_resultado.setdefault(fila, set()).add(COLUMNA_TIPO)

    def _anotar_matriz(self, rango):
        primera, _, ultima, fin = range_boundaries(rango)
        fin = fin or MAX_FILAS_RECORRIDAS
        for columna in range((primera or 1) - 1, min(ultima or MAX_COLUMNAS, len(ENCABEZADOS_REGISTRO))):
            self._fin_matriz[columna] = max(fin, self._fin_matriz.get(columna, 0))


def _formulas_sin_resultado(hoja):
    with hoja._get_source() as origen:
        lector = _LectorDeFormulas(origen, hoja._shared_strings)
        for _ in lector.parse():
            pass
    lector.terminar()
    return lector.sin_resultado


def _importar_hoja_registro(request, wb):
    # Utilidades compartidas con la Consola PIF; se importan aquí para no crear un ciclo
    # con views.py, que a su vez importa este servicio dentro de sus funciones.
    from apps.capacitaciones.views import (
        _obtener_o_crear_docente, inscribir_persona, resolver_area_pif, resolver_proyecto_pif,
    )

    sheet_name = "Registro" if "Registro" in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sheet_name]
    validar_dimensiones_hoja(ws)

    importadas = 0
    notas_omitidas = 0
    anios = set()
    filas_sin_desglose = set()
    filas_por_clave = {}
    eventos_sin_columna = _eventos_con_gastos_sin_columna(wb)
    # Mismo orden que la consola: primero el turno de proyectos y después el contador de códigos.
    esperar_turno_de_alta()
    formulas = _formulas_sin_resultado(ws)
    # Sin el tipo no se distingue un evento de una nota, y la fila puede no existir en el archivo.
    for numero_fila in sorted(numero for numero, columnas in formulas.items()
                              if numero > 1 and COLUMNA_TIPO in columnas)[:1]:
        _Fila(numero_fila, ()).comprobar_formulas({COLUMNA_TIPO})
    for numero_fila, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        sin_resultado = formulas.get(numero_fila, set())
        if not any(row) and not sin_resultado:
            continue
        row = tuple(desanitizar_celda(valor) for valor in completar_fila(row, len(ENCABEZADOS_REGISTRO)))
        tipo = _texto(row[0])
        nombre_evento = _texto(row[5])
        fila = _Fila(numero_fila, row)

        if not tipo:
            if nombre_evento or COLUMNA_NOMBRE in sin_resultado:
                notas_omitidas += 1
            continue

        fecha_val = row[7]
        if isinstance(fecha_val, datetime):
            fecha_str = fecha_val.strftime('%Y-%m-%d')
        elif fecha_val:
            fecha_str = str(fecha_val)[:10]
        else:
            fecha_str = timezone.now().strftime('%Y-%m-%d')

        # Todo se valida antes de escribir la fila; un error rechaza el archivo completo.
        fila.comprobar_formulas(sin_resultado - {COLUMNA_TOTAL})  # el TOTAL solo produce un aviso
        fila.texto(0, TipoModalidad, 'tipo', 'el tipo')
        fila.texto(5, Capacitacion, 'nombre', 'el nombre del evento')
        modalidad = fila.texto(4, TipoModalidad, 'modalidad', 'la modalidad', 'Virtual')
        area_nombre = fila.texto(14, AreaFormacion, 'nombre', 'el área', 'Especialidad')
        cod_proy = fila.texto(13, Proyecto, 'codigo', 'el código de proyecto')
        proveedor = fila.texto(1, Proveedor, 'nombre', 'el proveedor', 'No especificado')
        contacto = fila.texto(2, Proveedor, 'contacto_nombre', 'el contacto')
        localidad = fila.texto(3, Proveedor, 'pais', 'la localidad', 'Nacional')
        lugar = fila.texto(6, Capacitacion, 'lugar_o_enlace', 'el lugar', 'Campus Central')
        horas = fila.horas(COLUMNA_HORAS)
        unidades, nombres, puestos = fila.lista(12), fila.lista(10), fila.lista(11)
        for unidad in unidades:
            fila.comprobar_largo(12, unidad, Facultad, 'nombre', 'el nombre de una unidad')
        for puesto in puestos:
            fila.comprobar_largo(11, puesto, Persona, 'cargo_actual', 'el puesto')
        for nombre_completo in nombres:
            partes = nombre_completo.split(' ', 1)
            fila.comprobar_largo(10, partes[0], Persona, 'nombres', 'el nombre de un participante')
            fila.comprobar_largo(10, partes[1] if len(partes) > 1 else '', Persona, 'apellidos',
                                 'el apellido de un participante')

        tm, _ = catalog_get_or_create(request, TipoModalidad, tipo=tipo or "Taller", modalidad=modalidad or "Virtual")

        area = resolver_area_pif(request, area_nombre)

        # Celda vacía = sin proyecto; un código desconocido se da de alta con permiso de catálogo
        # y presupuesto no registrado (D13-A, D13-B). Sin permiso se revierte la importación.
        proy = resolver_proyecto_pif(request, cod_proy)

        prov, _ = catalog_get_or_create(
            request, Proveedor, nombre=proveedor,
            defaults={'contacto_nombre': contacto, 'pais': localidad},
        )

        cap = Capacitacion(
            codigo=siguiente_codigo_capacitacion(anio_desde_fecha(fecha_str)),
            nombre=nombre_evento,
            tipo_modalidad=tm,
            area_formacion=area,
            proyecto=proy,
            proveedor=prov,
            horas_duracion=horas,
            fecha_inicio=fecha_str,
            fecha_fin=fecha_str,
            estado='Finalizada',
            lugar_o_enlace=lugar,
            observaciones=f"{str(row[22] or '')} | Horario: {str(row[8] or '')}".strip(" |"),
        )
        # «Diaria, de 8:00 a 16:00, 8 horas por sesión» llena el horario y calcula la fecha de fin.
        # Otro texto, como «08:00-10:00», se guarda como antes en las observaciones.
        try:
            cap.fecha_inicio = date.fromisoformat(fecha_str)
        except ValueError:
            pass
        else:
            if cap.aplicar_horario_pif(row[8]):
                cap.observaciones = str(row[22] or '').strip()
        cap.save(force_insert=True)
        if isinstance(cap.fecha_inicio, date):
            anios.add(cap.fecha_inicio.year)

        for unidad in unidades:
            fac, _ = catalog_get_or_create(request, Facultad, codigo=unidad[:4].upper(), defaults={'nombre': unidad})
            cap.facultades.add(fac)

        for idx, nombre_completo in enumerate(nombres):
            puesto = puestos[idx] if idx < len(puestos) else (puestos[0] if puestos else "Docente")
            partes = nombre_completo.split(' ', 1)
            persona, _ = _obtener_o_crear_docente(
                request,
                partes[0],
                partes[1] if len(partes) > 1 else '',
                cargo_actual=puesto,
            )
            # Alta de inscripción: exige add_participacion; la denegación revierte la importación.
            inscribir_persona(request, cap, persona)

        # D1-D3: celda vacía = sin rubro; cualquier otro valor se valida (sin redondeos ni ceros
        # silenciosos). Un error rechaza la importación completa con un mensaje claro.
        montos = {}
        for columna, _, _ in RUBROS_IMPORTACION:
            valor = '' if row[columna] is None else row[columna]
            montos[columna] = validar_monto(valor, etiqueta=f'Fila {numero_fila}, columna {columna + 1}: el monto')
        # Registrar gastos exige permiso de costos; la denegación revierte toda la importación.
        if any(monto > 0 for monto in montos.values()) \
                and not request.user.has_perm('costos.add_gastocapacitacion'):
            raise PermissionDenied

        # Sin el resultado de la fórmula del TOTAL no se sabe si falta algún gasto: también se avisa.
        if COLUMNA_TOTAL in sin_resultado or _total_sin_desglosar(row[COLUMNA_TOTAL], montos):
            filas_sin_desglose.add(numero_fila)
        clave = _clave_evento(nombre_evento, row[7])
        if clave in eventos_sin_columna:
            filas_por_clave.setdefault(clave, []).append((numero_fila, _importe_celda(row[COLUMNA_TOTAL])))

        for columna, rubro, estado in RUBROS_IMPORTACION:
            monto = montos[columna]
            if monto > 0:
                GastoCapacitacion.objects.create(
                    capacitacion=cap, rubro=rubro,
                    monto_planificado=monto, monto_ejecutado=monto, estado=estado,
                    descripcion=DESCRIPCION_COSTO_PUBLICADO if rubro == 'Otro' else None,
                )

        importadas += 1

    filas_sin_desglose |= _filas_de_eventos(filas_por_clave, eventos_sin_columna)
    return ResultadoImportacion(importadas=importadas, notas_omitidas=notas_omitidas,
                                filas_sin_desglose=tuple(sorted(filas_sin_desglose)),
                                anios=tuple(sorted(anios)))


def sanitizar_celda(valor):
    """Neutraliza la inyección de fórmulas en un valor que se escribe en una celda.

    Antepone un apóstrofo a los textos que empiezan por = + - @ tabulador o retorno de
    carro, para que la hoja los muestre como texto y openpyxl no los guarde como fórmula.
    Números, fechas, None y el resto de textos se devuelven sin cambios.
    """
    if isinstance(valor, str) and valor.startswith(PREFIJOS_FORMULA):
        return "'" + valor
    return valor


def desanitizar_celda(valor):
    """Inversa de sanitizar_celda() para la importación de un Excel exportado.

    Quita SOLO el primer apóstrofo y solo si va seguido de = + - @ tabulador o retorno de
    carro, de modo que '=HYPERLINK(...) vuelve a ser =HYPERLINK(...) en la base de datos
    (la exportación lo volverá a proteger). Cualquier otro texto que empiece por apóstrofo,
    como 'Taller', se conserva tal cual.
    """
    if isinstance(valor, str) and valor.startswith("'") and valor[1:].startswith(PREFIJOS_FORMULA):
        return valor[1:]
    return valor


def _fila_segura(valores):
    return [sanitizar_celda(valor) for valor in valores]


def _sin_columna(gasto):
    """Gasto que «Registro» no puede representar y la importación no reconstruye."""
    if gasto.rubro == 'Otro':
        return bool(gasto.monto_ejecutado) and not es_copia_del_costo_publicado(gasto)
    return all(gasto.rubro != rubro for _, rubro, _ in RUBROS_IMPORTACION)


def construir_libro_pif(user, *, anio=None):
    """Libro con las hojas «Registro» (24 columnas) y «Participantes Normalizados».

    Si hay gastos que no caben en las columnas de «Registro», añade una hoja con su detalle.

    Con `anio`, solo las capacitaciones que empiezan ese año; con None, todas. El filtro
    no cambia columnas, orden ni saneamiento: la importación depende de ellos.

    Sin permiso de montos, las 7 columnas de costos quedan vacías: se conserva el formato
    de la plantilla (posiciones fijas que usa la importación) sin calcular ni enviar cifras.
    Toda fila pasa por sanitizar_celda(): ningún dato del usuario llega como fórmula.
    """
    from apps.capacitaciones.views import (
        CAMPOS_MONTOS_PIF, consulta_capacitaciones_pif, serialize_capacitacion_pif,
    )

    wb = openpyxl.Workbook()
    ws_reg = wb.active
    ws_reg.title = "Registro"
    ws_reg.append(_fila_segura(ENCABEZADOS_REGISTRO))

    ver_montos = puede_ver_montos(user)
    caps = consulta_capacitaciones_pif(incluir_montos=ver_montos)
    if anio is not None:
        caps = caps.filter(fecha_inicio__year=anio)

    sin_columna = []
    for c in caps:
        data = serialize_capacitacion_pif(c, incluir_montos=ver_montos)
        if ver_montos:
            sin_columna += [
                [data['nombre_evento'], data['fecha_inicio'], g.rubro, g.monto_planificado, g.monto_ejecutado,
                 g.estado, g.numero_comprobante, g.descripcion, data['total_invertido']]
                for g in c.gastos.all() if _sin_columna(g)]
        ws_reg.append(_fila_segura([
            data['tipo'],
            data['proveedor'],
            data['contacto'],
            data['localidad'],
            data['modalidad'],
            data['nombre_evento'],
            data['lugar'],
            data['fecha_inicio'],
            data['horario'],
            data['horas_totales'],
            "\n".join(a['nombre'] for a in data['asistentes']),
            "\n".join(a['puesto'] for a in data['asistentes']),
            "\n".join(data['unidades']),
            data['codigo_proyecto'],
            data['area_pif'],
            *(data.get(campo) for campo in CAMPOS_MONTOS_PIF),
            data['comentarios'],
            data['estado'],
        ]))

    for row in ws_reg.iter_rows(min_row=2, min_col=PRIMERA_COLUMNA_MONTOS, max_col=ULTIMA_COLUMNA_MONTOS):
        for cell in row:
            cell.number_format = USD_EXCEL_FORMAT

    ws_asist = wb.create_sheet(title="Participantes Normalizados")
    ws_asist.append(_fila_segura(ENCABEZADOS_PARTICIPANTES))
    for c in caps:
        data = serialize_capacitacion_pif(c, incluir_montos=False)  # esta hoja no lleva montos
        for a in data['asistentes']:
            ws_asist.append(_fila_segura([
                data['id'],
                data['codigo'],
                data['nombre_evento'],
                data['fecha_inicio'],
                a['nombre'],
                a['puesto'],
                data['horas_totales'],
                data['codigo_proyecto'],
                data['area_pif'],
                data['estado'],
                a['horas_completadas'],
                a['horas_acreditadas'],
                a['estado_horas'],
            ]))

    hojas = [ws_reg, ws_asist]
    if sin_columna:
        ws_gastos = wb.create_sheet(title=HOJA_GASTOS_SIN_COLUMNA)
        ws_gastos.append(_fila_segura(ENCABEZADOS_GASTOS_SIN_COLUMNA))
        for fila in sin_columna:
            ws_gastos.append(_fila_segura(fila))
        for fila in ws_gastos.iter_rows(min_row=2):
            for cell in (fila[3], fila[4], fila[-1]):
                cell.number_format = USD_EXCEL_FORMAT
        hojas.append(ws_gastos)

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    for ws in hojas:
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    return wb
