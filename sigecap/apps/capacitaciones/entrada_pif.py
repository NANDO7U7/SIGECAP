"""Validación de la entrada de la Consola PIF (guardar_capacitacion_pif_api).

Todo el payload se valida antes de escribir: un error lanza ValidationError con un mensaje
para el usuario y la vista responde 400 sin modificar nada. Sin dependencias nuevas.

Se conservan los formatos válidos que envía la interfaz (sistema_gestion.html): JSON con
números o texto, o un cuerpo de formulario; `asistentes` como lista o como texto JSON;
`unidades` como lista o texto con saltos de línea.
"""
import json
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.core.montos import validar_monto
from apps.personas.models import Persona

from .models import Capacitacion

# Campos de montos que puede enviar el formulario PIF (total_invertido es derivado).
CAMPOS_MONTOS_ENTRADA_PIF = (
    'costo_publicado', 'inv_honorarios', 'inv_materiales',
    'viaticos_alimentacion', 'gastos_transporte', 'gastos_alojamiento',
)
ESTADOS = {clave.casefold(): clave for clave, _ in Capacitacion.ESTADOS}


def _max(model, campo):
    return model._meta.get_field(campo).max_length


def leer_cuerpo(request):
    """JSON (los decimales como Decimal, sin pasar por float) o cuerpo de formulario.

    None si el JSON trae un número que Decimal no puede representar: la vista responde 400.
    """
    try:
        return json.loads(request.body, parse_float=Decimal)
    except InvalidOperation:
        return None
    except ValueError:  # JSONDecodeError y UnicodeDecodeError: cuerpo de formulario.
        return request.POST.dict()


def texto(data, campo, defecto='', *, max_length=None, etiqueta=None):
    valor = data.get(campo, defecto)
    etiqueta = etiqueta or f'El campo «{campo}»'
    if not isinstance(valor, str):
        raise ValidationError(f'{etiqueta} debe ser texto.')
    if '\x00' in valor:  # PostgreSQL no lo admite
        raise ValidationError(f'{etiqueta} contiene caracteres no válidos.')
    valor = valor.strip()
    if max_length is not None and len(valor) > max_length:
        raise ValidationError(f'{etiqueta} admite como máximo {max_length} caracteres.')
    return valor


def uuid_texto(valor, etiqueta):
    if not isinstance(valor, str):
        raise ValidationError(f'{etiqueta} no es válido.')
    try:
        return str(uuid.UUID(valor))
    except ValueError:
        raise ValidationError(f'{etiqueta} no es válido.') from None


def fecha(data, campo):
    valor = data.get(campo)
    if valor in (None, ''):
        return timezone.localdate()
    if not isinstance(valor, str):
        raise ValidationError('La fecha debe tener el formato AAAA-MM-DD.')
    try:
        return date.fromisoformat(valor.strip()[:10])
    except ValueError:
        raise ValidationError('La fecha no es válida (formato AAAA-MM-DD).') from None


def horas(data, defecto):
    """Sin valor, `defecto`. Un número se acota a 1-1000; cualquier otro tipo se rechaza."""
    valor = data.get('horas_totales')
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return defecto
    try:
        if isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal, str)):
            raise InvalidOperation
        numero = Decimal(str(valor).strip())
    except InvalidOperation:
        raise ValidationError('Las horas totales deben ser un número.') from None
    if not numero.is_finite():
        raise ValidationError('Las horas totales deben ser un número.')
    return int(max(1, min(1000, numero)))


def estado(data, defecto):
    valor = data.get('estado', defecto)
    if not isinstance(valor, str) or valor.strip().casefold() not in ESTADOS:
        raise ValidationError('El estado de la capacitación no es válido.')
    return ESTADOS[valor.strip().casefold()]


def unidades(data):
    valor = data.get('unidades', [])
    if isinstance(valor, str):
        valor = valor.split('\n')
    if not isinstance(valor, list) or not all(isinstance(u, str) for u in valor):
        raise ValidationError('Las unidades deben ser una lista de textos.')
    if any('\x00' in u for u in valor):
        raise ValidationError('Las unidades contienen caracteres no válidos.')
    limpias = [u.strip() for u in valor if u.strip()]
    largo = _max(Facultad, 'nombre')
    if any(len(u) > largo for u in limpias):
        raise ValidationError(f'El nombre de una unidad admite como máximo {largo} caracteres.')
    return limpias


@dataclass
class Asistente:
    nombre: str
    puesto: str
    nombres: str
    apellidos: str
    persona_id: str | None = None


def asistentes(data):
    valor = data.get('asistentes')
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return []
    if isinstance(valor, str):
        try:
            valor = json.loads(valor)
        except ValueError:
            raise ValidationError('Los asistentes no son una lista válida.') from None
    if not isinstance(valor, list):
        raise ValidationError('Los asistentes deben ser una lista.')
    resultado = []
    for item in valor:
        if not isinstance(item, dict):
            raise ValidationError('Cada asistente debe ser un objeto con nombre y puesto.')
        nombre = texto(item, 'nombre', etiqueta='El nombre del asistente')
        if not nombre:
            continue
        puesto = texto(item, 'puesto', 'Docente', max_length=_max(Persona, 'cargo_actual'),
                       etiqueta='El puesto del asistente')
        partes = nombre.split(' ', 1)
        nombres, apellidos = partes[0], partes[1] if len(partes) > 1 else ''
        if len(nombres) > _max(Persona, 'nombres') or len(apellidos) > _max(Persona, 'apellidos'):
            raise ValidationError('El nombre del asistente es demasiado largo.')
        persona_id = item.get('persona_id')
        if persona_id in (None, ''):
            persona_id = None
        else:
            persona_id = uuid_texto(persona_id, 'El identificador del asistente')
        resultado.append(Asistente(nombre, puesto, nombres, apellidos, persona_id))
    return resultado


class ConflictoEdicion(ValidationError):
    """Otra edición cambió el mismo importe después de abrir el formulario (409)."""


def montos_originales(data):
    """Importes que mostraba el formulario al abrirse; None si el cliente no los envía.

    Solo sirven para saber qué cambió el usuario: nunca autorizan un importe ni se guardan.
    """
    if 'montos_originales' not in data:
        return None
    valores = data['montos_originales']
    if not isinstance(valores, dict):
        raise ValidationError('Los importes originales no son válidos.')
    originales = {}
    for campo in CAMPOS_MONTOS_ENTRADA_PIF:
        valor = valores.get(campo)
        try:
            if isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal, str)):
                raise InvalidOperation
            originales[campo] = Decimal(str(valor))
        except InvalidOperation:
            raise ValidationError('Los importes originales no son válidos.') from None
        if not originales[campo].is_finite():
            raise ValidationError('Los importes originales no son válidos.')
    return originales


def montos(data, actuales=None):
    """None si el payload no trae montos; si trae alguno, exige los seis y los valida (D1-D4).

    `actuales` son los importes guardados que muestra la consola por campo: un histórico
    (o la suma de varios gastos) superior al límite que se reenvía exactamente igual no impide
    guardar la capacitación (excepción aprobada por Fernando para D4).

    Con `montos_originales`, solo cuentan los importes que el usuario cambió: los demás quedan
    como están en la base, y cambiar uno que otra persona también cambió es un conflicto.
    """
    presentes = [campo for campo in CAMPOS_MONTOS_ENTRADA_PIF if campo in data]
    if not presentes:
        return None
    faltan = [campo for campo in CAMPOS_MONTOS_ENTRADA_PIF if campo not in data]
    if faltan:
        raise ValidationError('Para modificar los gastos se deben enviar los seis rubros: falta '
                              + ', '.join(faltan) + '.')
    originales = montos_originales(data) if actuales is not None else None
    resultado = {}
    for campo in CAMPOS_MONTOS_ENTRADA_PIF:
        actual = (actuales or {}).get(campo)
        # Un histórico que el formulario ya mostraba puede volver igual aunque supere el límite.
        conocidos = actual if originales is None or originales[campo] == actual else originales[campo]
        monto = validar_monto(data[campo], etiqueta=f'El monto «{campo}»', actual=conocidos)
        if originales is not None and monto == originales[campo]:
            monto = actual  # el usuario no lo tocó: rige lo guardado
        elif originales is not None and originales[campo] != actual and monto != actual:
            raise ConflictoEdicion('Otra persona cambió los gastos de esta capacitación mientras la editaba. '
                                   'Recargue la página y vuelva a aplicar su cambio. No se guardó nada.')
        resultado[campo] = monto
    return resultado


@dataclass
class EntradaPif:
    nombre: str
    tipo: str
    modalidad: str
    area: str
    codigo_proyecto: str
    proveedor: str
    contacto: str
    localidad: str
    fecha_inicio: date
    horario: str
    comentarios: str
    lugar: str | None
    estado: str | None
    unidades: list = field(default_factory=list)
    asistentes: list = field(default_factory=list)
    montos: dict | None = None


def validar_entrada_pif(data, montos_actuales=None):
    """Valida el payload completo; los valores por defecto replican el contrato anterior."""
    nombre = texto(data, 'nombre_evento', max_length=_max(Capacitacion, 'nombre'),
                   etiqueta='El nombre del evento')
    if not nombre:
        raise ValidationError('El nombre del evento es obligatorio.')
    lugar = texto(data, 'lugar', max_length=_max(Capacitacion, 'lugar_o_enlace'), etiqueta='El lugar') \
        if 'lugar' in data else None
    horas(data, 1)  # solo valida; el valor por defecto depende de la capacitación guardada
    return EntradaPif(
        nombre=nombre,
        tipo=texto(data, 'tipo', 'Taller', max_length=_max(TipoModalidad, 'tipo'), etiqueta='El tipo'),
        modalidad=texto(data, 'modalidad', 'Virtual', max_length=_max(TipoModalidad, 'modalidad'),
                        etiqueta='La modalidad'),
        area=texto(data, 'area_pif', 'Especialidad', max_length=_max(AreaFormacion, 'nombre'),
                   etiqueta='El área PIF'),
        # Vacío = sin proyecto: no se asigna IGA004 ni otro proyecto por defecto (D13-A).
        codigo_proyecto=texto(data, 'codigo_proyecto', max_length=_max(Proyecto, 'codigo'),
                              etiqueta='El código de proyecto'),
        proveedor=texto(data, 'proveedor', 'No especificado', max_length=_max(Proveedor, 'nombre'),
                        etiqueta='El proveedor'),
        contacto=texto(data, 'contacto', max_length=_max(Proveedor, 'contacto_nombre'), etiqueta='El contacto'),
        localidad=texto(data, 'localidad', 'Nacional', max_length=_max(Proveedor, 'pais'), etiqueta='La localidad'),
        fecha_inicio=fecha(data, 'fecha_inicio'),
        horario=texto(data, 'horario', etiqueta='El horario'),
        comentarios=texto(data, 'comentarios', etiqueta='Los comentarios'),
        lugar=lugar,
        estado=estado(data, 'Finalizada') if 'estado' in data else None,
        unidades=unidades(data),
        asistentes=asistentes(data),
        montos=montos(data, montos_actuales),
    )
