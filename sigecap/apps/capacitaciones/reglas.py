"""Reglas de capacitaciones comunes a la web, la Consola PIF y Django Admin."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import BooleanField, Exists, OuterRef, Q, Value

from apps.core.montos import MAX_MONTO_INSTITUCIONAL
from apps.core.permissions import puede_ver_montos

from .models import Evidencia, Participacion

MENSAJE_HISTORIAL = 'La capacitación conserva inscripciones y su historial.'
MENSAJE_DEPENDIENTES = ('No tiene permiso para eliminar los gastos, encuestas o evidencias asociados '
                        'a esta capacitación.')

# Registros que se borran en cascada con una capacitación y el permiso que exige cada uno (D9).
DEPENDIENTES_CAPACITACION = (
    ('gastos', 'costos.delete_gastocapacitacion'),
    ('encuestas', 'capacitaciones.delete_encuestasatisfaccion'),
    ('evidencias', 'capacitaciones.delete_evidencia'),
)


def evidencias_pendientes():
    """Condición: finalizada y sin ninguna evidencia. NOT EXISTS (anti join), sin contar evidencias."""
    return Q(estado='Finalizada') & ~Exists(Evidencia.objects.filter(capacitacion=OuterRef('pk')))


class ConHistorial(Exception):
    """La capacitación tiene inscripciones: se conserva."""


class DependientesSinPermiso(PermissionDenied):
    """El usuario no puede borrar algún registro que caería en cascada."""


def comprobar_eliminacion(user, cap):
    """D9 sobre una capacitación ya bloqueada: lanza ConHistorial o DependientesSinPermiso."""
    if cap.participaciones.exists():
        raise ConHistorial
    if any(getattr(cap, relacion).exists() and not user.has_perm(permiso)
           for relacion, permiso in DEPENDIENTES_CAPACITACION):
        raise DependientesSinPermiso(MENSAJE_DEPENDIENTES)


def anotar_eliminable(capacitaciones, user):
    """Anota `eliminable`: si se ofrece «Eliminar». Exige todos los permisos de borrado y que no haya
    inscripciones. No depende de si hay gastos, encuestas o evidencias: lo revelaría a quien no puede
    verlos. El servidor decide al borrar con `comprobar_eliminacion`, que no cambia."""
    permisos = ['capacitaciones.delete_capacitacion', *(permiso for _, permiso in DEPENDIENTES_CAPACITACION)]
    if not user.has_perms(permisos):
        return capacitaciones.annotate(eliminable=Value(False, output_field=BooleanField()))
    return capacitaciones.annotate(eliminable=~Exists(Participacion.objects.filter(capacitacion=OuterRef('pk'))))


def validar_cambio_proyecto(guardada, proyecto_id, user):
    """D4: un gasto histórico sobre el límite no se traslada a otro proyecto.

    `guardada` es la capacitación leída de la base con bloqueo, sin los cambios del formulario.
    Sin permiso de montos no se consultan los importes ni se revela si superan el límite: basta
    con que haya gastos.
    """
    if guardada.proyecto_id == proyecto_id:
        return
    if not puede_ver_montos(user):
        if guardada.gastos.exists():
            raise ValidationError('La capacitación tiene gastos registrados: cambiar su proyecto '
                                  'requiere permiso para consultar montos.')
    elif guardada.gastos.filter(Q(monto_planificado__gt=MAX_MONTO_INSTITUCIONAL)
                                | Q(monto_ejecutado__gt=MAX_MONTO_INSTITUCIONAL)).exists():
        raise ValidationError('La capacitación tiene importes históricos superiores al límite '
                              'institucional: no se puede cambiar su proyecto.')


def inscripciones_vigentes(capacitacion):
    """Inscripciones que pueden responder la encuesta (D14): las canceladas no."""
    return Participacion.objects.filter(capacitacion=capacitacion).exclude(estado_asistencia='Cancelado')
