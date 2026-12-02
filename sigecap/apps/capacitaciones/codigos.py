import re
import time

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone


def anio_desde_fecha(valor):
    """Extrae el año de 4 dígitos de una fecha o devuelve el año actual."""
    texto = str(valor or '')[:4]
    return int(texto) if texto.isdigit() else timezone.now().year


def siguiente_codigo_prefijo(model, field, prefix, width, min_numero=1):
    """Calcula el siguiente código consecutivo usando el máximo sufijo numérico existente."""
    mayor = max(0, min_numero - 1)
    pattern = re.compile(rf'^{re.escape(prefix)}([0-9]+)$')
    values = model.objects.filter(**{f'{field}__startswith': prefix}).values_list(field, flat=True)
    for codigo in values.iterator():
        match = pattern.fullmatch(codigo)
        if match:
            mayor = max(mayor, int(match.group(1)))
    return f'{prefix}{mayor + 1:0{width}d}'


def siguiente_codigo_capacitacion(year=None, min_numero=1):
    from .models import Capacitacion

    anio = year or timezone.now().year
    return siguiente_codigo_prefijo(Capacitacion, 'codigo', f'CAP-{anio}-', 3, min_numero=min_numero)


def siguiente_codigo_docente(min_numero=1):
    from apps.personas.models import Persona

    return siguiente_codigo_prefijo(Persona, 'codigo_empleado', 'DOC-', 4, min_numero=min_numero)


def _es_conflicto_de_codigo(model, field, codigo, error):
    mensaje = str(error).lower()
    if field in mensaje or 'unique' in mensaje or 'duplicate' in mensaje:
        return True
    return model.objects.filter(**{field: codigo}).exists()


def crear_con_codigo_unico(model, field, next_code_fn, create_fn, max_attempts=10):
    """
    Reintenta la creación dentro de un savepoint ante colisiones de código o bloqueos transitorios.
    Mantiene sana la transacción externa cuando se invoca dentro de @transaction.atomic.
    """
    siguiente_min = 1
    for intento in range(max_attempts):
        codigo = next_code_fn(min_numero=siguiente_min)
        try:
            with transaction.atomic():
                return create_fn(codigo)
        except IntegrityError as error:
            if not _es_conflicto_de_codigo(model, field, codigo, error):
                raise
            sufijo = codigo.rsplit('-', 1)[-1]
            if sufijo.isdigit():
                siguiente_min = max(siguiente_min, int(sufijo) + 1)
        except OperationalError as error:
            if 'locked' not in str(error).lower() and 'busy' not in str(error).lower():
                raise
        time.sleep(0.02 * (intento + 1))
    raise IntegrityError(f'No se pudo asignar un valor único para {field} tras varios intentos simultáneos.')


def crear_capacitacion_con_codigo(year=None, **fields):
    from .models import Capacitacion

    return crear_con_codigo_unico(
        Capacitacion,
        'codigo',
        lambda min_numero=1: siguiente_codigo_capacitacion(year=year, min_numero=min_numero),
        lambda codigo: Capacitacion.objects.create(codigo=codigo, **fields),
    )


def crear_docente_con_codigo(**fields):
    from apps.personas.models import Persona

    return crear_con_codigo_unico(
        Persona,
        'codigo_empleado',
        lambda min_numero=1: siguiente_codigo_docente(min_numero=min_numero),
        lambda codigo: Persona.objects.create(codigo_empleado=codigo, **fields),
    )


def obtener_o_crear_docente(
    request,
    nombres,
    apellidos,
    cargo_actual='Docente',
    facultad=None,
    match_nombre_completo=None,
):
    """Busca un docente existente o lo crea con código único verificando permisos."""
    from apps.personas.models import Persona

    persona = Persona.objects.filter(nombres=nombres, apellidos=apellidos).first()
    if not persona and match_nombre_completo:
        persona = Persona.objects.filter(nombres__iexact=match_nombre_completo).first()
    if persona:
        return persona, False

    if not request.user.has_perm('personas.add_persona'):
        raise PermissionDenied

    kwargs = {
        'nombres': nombres,
        'apellidos': apellidos,
        'cargo_actual': cargo_actual,
        'tipo_personal': 'Docente',
    }
    if facultad is not None:
        kwargs['facultad'] = facultad
    return crear_docente_con_codigo(**kwargs), True
