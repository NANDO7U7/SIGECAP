"""Importación y exportación del Excel institucional del PIF.

Las vistas de apps/capacitaciones/views.py solo traducen a HTTP y registran en el log;
la lógica de lectura y escritura del libro vive aquí.

Posiciones fijas de la hoja «Registro» (índice 0): la importación lee los montos de las
columnas 15-20 y la exportación escribe los 7 montos en las columnas 16-22 (1-based).
No cambie el orden de ENCABEZADOS_REGISTRO sin cambiar también la importación.
"""
import zipfile
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

import openpyxl
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException

from apps.catalogos.models import Facultad, Proveedor, Proyecto, TipoModalidad
from apps.core.codigos import anio_desde_fecha, siguiente_codigo_capacitacion
from apps.core.money import USD_EXCEL_FORMAT
from apps.core.permissions import catalog_get_or_create, puede_ver_montos
from apps.costos.models import GastoCapacitacion

from ..models import Capacitacion, Participacion

EXTENSIONES_PERMITIDAS = ('.xlsx', '.xlsm')
MAX_TAMANO_ARCHIVO = 15 * 1024 * 1024  # bytes del archivo subido (comprimido)

MENSAJE_SIN_ARCHIVO = 'No se adjuntó ningún archivo Excel.'
MENSAJE_EXTENSION = 'Formato no permitido. Solo se aceptan archivos Excel (.xlsx o .xlsm).'
MENSAJE_TAMANO = 'El archivo excede el tamaño máximo permitido (15 MB).'
MENSAJE_PLANTILLA_NO_VALIDA = 'El archivo no corresponde a la plantilla PIF o contiene valores no válidos.'

# Archivo dañado, columnas faltantes o celdas con valores no numéricos.
ERRORES_DE_FORMATO = (
    InvalidFileException, zipfile.BadZipFile, InvalidOperation,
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

# Rubro de GastoCapacitacion por columna de monto de la plantilla (índice 0).
RUBROS_IMPORTACION = (
    (16, 'Inscripción / Honorarios', 'Ejecutado'),
    (17, 'Materiales y Didácticos', 'Ejecutado'),
    (18, 'Alimentación / Coffee Break', 'Ejecutado'),
    (19, 'Transporte / Pasajes', 'Ejecutado'),
    (20, 'Viáticos y Hospedaje', 'Ejecutado'),
    (15, 'Otro', 'Planificado'),  # costo publicado
)


class ArchivoExcelNoValido(Exception):
    """Rechazo del archivo. `mensaje` es apto para el usuario: nunca lleva detalles internos."""

    def __init__(self, mensaje):
        super().__init__(mensaje)
        self.mensaje = mensaje


@dataclass(frozen=True)
class ResultadoImportacion:
    importadas: int
    notas_omitidas: int


def validar_archivo_excel(archivo):
    """Comprobaciones previas a abrir el libro. Lanza ArchivoExcelNoValido."""
    if archivo is None:
        raise ArchivoExcelNoValido(MENSAJE_SIN_ARCHIVO)
    if not (archivo.name or '').lower().endswith(EXTENSIONES_PERMITIDAS):
        raise ArchivoExcelNoValido(MENSAJE_EXTENSION)
    if archivo.size > MAX_TAMANO_ARCHIVO:
        raise ArchivoExcelNoValido(MENSAJE_TAMANO)


def _texto(valor, por_defecto=''):
    return str(valor or por_defecto).strip()


def importar_registro_pif(request, archivo):
    """Importa la hoja «Registro» (o la primera) creando capacitaciones, participantes y gastos.

    Debe llamarse dentro de una transacción: PermissionDenied y ArchivoExcelNoValido se
    propagan para que la vista revierta todo lo importado.
    """
    # Utilidades compartidas con la Consola PIF; se importan aquí para no crear un ciclo
    # con views.py, que a su vez importa este servicio dentro de sus funciones.
    from apps.capacitaciones.views import _obtener_o_crear_docente, resolver_area_pif

    validar_archivo_excel(archivo)
    try:
        wb = openpyxl.load_workbook(archivo, data_only=True)
        sheet_name = "Registro" if "Registro" in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]

        importadas = 0
        notas_omitidas = 0

        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not any(row):
                continue
            tipo = _texto(row[0])
            nombre_evento = _texto(row[5])

            if not tipo and not nombre_evento:
                continue
            if not tipo and nombre_evento:
                notas_omitidas += 1
                continue

            fecha_val = row[7]
            if isinstance(fecha_val, datetime):
                fecha_str = fecha_val.strftime('%Y-%m-%d')
            elif fecha_val:
                fecha_str = str(fecha_val)[:10]
            else:
                fecha_str = timezone.now().strftime('%Y-%m-%d')

            modalidad = _texto(row[4], 'Virtual')
            tm, _ = catalog_get_or_create(request, TipoModalidad, tipo=tipo or "Taller", modalidad=modalidad or "Virtual")

            area = resolver_area_pif(request, _texto(row[14], 'Especialidad'))

            cod_proy = _texto(row[13], 'IGA004')
            proy, _ = catalog_get_or_create(
                request, Proyecto, codigo=cod_proy,
                defaults={'nombre': f'Proyecto {cod_proy}', 'presupuesto_asignado': Decimal('2000.00')},
            )

            prov, _ = catalog_get_or_create(
                request, Proveedor, nombre=_texto(row[1], 'No especificado'),
                defaults={'contacto_nombre': _texto(row[2]), 'pais': str(row[3] or 'Nacional')},
            )

            try:
                horas = int(float(row[9] or 8))
            except (TypeError, ValueError, OverflowError):
                horas = 8

            cap = Capacitacion.objects.create(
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
                lugar_o_enlace=_texto(row[6], 'Campus Central'),
                observaciones=f"{str(row[22] or '')} | Horario: {str(row[8] or '')}".strip(" |"),
            )

            for unidad in str(row[12] or "").split('\n'):
                unidad = unidad.strip()
                if unidad:
                    fac, _ = catalog_get_or_create(request, Facultad, codigo=unidad[:4].upper(), defaults={'nombre': unidad})
                    cap.facultades.add(fac)

            nombres = [p.strip() for p in str(row[10] or "").split('\n') if p.strip()]
            puestos = [p.strip() for p in str(row[11] or "").split('\n') if p.strip()]
            for idx, nombre_completo in enumerate(nombres):
                puesto = puestos[idx] if idx < len(puestos) else (puestos[0] if puestos else "Docente")
                partes = nombre_completo.split(' ', 1)
                persona, _ = _obtener_o_crear_docente(
                    request,
                    partes[0],
                    partes[1] if len(partes) > 1 else '',
                    cargo_actual=puesto,
                )
                Participacion.objects.get_or_create(capacitacion=cap, persona=persona)

            montos = {columna: Decimal(str(row[columna] or 0)) for columna, _, _ in RUBROS_IMPORTACION}
            # Registrar gastos exige permiso de costos; la denegación revierte toda la importación.
            if any(monto > 0 for monto in montos.values()) \
                    and not request.user.has_perm('costos.add_gastocapacitacion'):
                raise PermissionDenied

            for columna, rubro, estado in RUBROS_IMPORTACION:
                monto = montos[columna]
                if monto > 0:
                    GastoCapacitacion.objects.create(
                        capacitacion=cap, rubro=rubro,
                        monto_planificado=monto, monto_ejecutado=monto, estado=estado,
                    )

            importadas += 1
    except ERRORES_DE_FORMATO as error:
        raise ArchivoExcelNoValido(MENSAJE_PLANTILLA_NO_VALIDA) from error

    return ResultadoImportacion(importadas=importadas, notas_omitidas=notas_omitidas)


def construir_libro_pif(user):
    """Libro con las hojas «Registro» (24 columnas) y «Participantes Normalizados».

    Sin permiso de montos, las 7 columnas de costos quedan vacías: se conserva el formato
    de la plantilla (posiciones fijas que usa la importación) sin calcular ni enviar cifras.
    """
    from apps.capacitaciones.views import CAMPOS_MONTOS_PIF, serialize_capacitacion_pif

    wb = openpyxl.Workbook()
    ws_reg = wb.active
    ws_reg.title = "Registro"
    ws_reg.append(ENCABEZADOS_REGISTRO)

    ver_montos = puede_ver_montos(user)
    caps = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'
    ).prefetch_related('facultades', 'participaciones__persona').all().order_by('-fecha_inicio')
    if ver_montos:
        caps = caps.prefetch_related('gastos')

    for c in caps:
        data = serialize_capacitacion_pif(c, incluir_montos=ver_montos)
        ws_reg.append([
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
        ])

    for row in ws_reg.iter_rows(min_row=2, min_col=PRIMERA_COLUMNA_MONTOS, max_col=ULTIMA_COLUMNA_MONTOS):
        for cell in row:
            cell.number_format = USD_EXCEL_FORMAT

    ws_asist = wb.create_sheet(title="Participantes Normalizados")
    ws_asist.append(ENCABEZADOS_PARTICIPANTES)
    for c in caps:
        data = serialize_capacitacion_pif(c, incluir_montos=False)  # esta hoja no lleva montos
        for a in data['asistentes']:
            ws_asist.append([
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
            ])

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    for ws in (ws_reg, ws_asist):
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    return wb
