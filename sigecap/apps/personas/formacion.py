"""«Terminó la formación»: suspender a un docente y permitir que regrese, sin perder su historial.

`Persona.activo` dice si hoy puede inscribirse; `CambioFormacion` guarda cada salida y regreso.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import CambioFormacion, Persona


def cambiar_formacion(persona_id, tipo, usuario):
    """Registra la salida o el regreso. None si la persona ya estaba en ese estado (doble clic)."""
    regresa = tipo == CambioFormacion.REGRESO
    with transaction.atomic():
        # La condición en el UPDATE evita dos cambios iguales simultáneos.
        if not Persona.objects.filter(pk=persona_id, activo=not regresa).update(
                activo=regresa, updated_at=timezone.now()):
            return None
        return CambioFormacion.objects.create(persona_id=persona_id, tipo=tipo, usuario=usuario)


def fin_de_formacion(persona):
    """Fecha en que terminó la formación, o None si está activa o no quedó registrada."""
    if persona.activo:
        return None
    cambio = persona.cambios_formacion.first()
    return cambio.fecha if cambio and cambio.tipo == CambioFormacion.FIN else None


def comprobar_avance(persona):
    """ValidationError si la persona terminó la formación: su avance en la Matriz no se cambia.

    Lo usan la Matriz web y Django Admin, para que ninguna de las dos lo permita.
    """
    if persona is not None and not persona.activo:
        raise ValidationError(f'{persona.nombre_completo} terminó la formación: reactívalo en su ficha '
                              'para cambiar su avance.')


def comprobar_inscripcion(persona, capacitacion):
    """ValidationError si la persona está suspendida y la capacitación es posterior a su salida.

    Las anteriores sí se admiten: registrar o importar un curso que ya llevó completa su historial.
    """
    if persona.activo:
        return
    fin = fin_de_formacion(persona)
    if fin is None or capacitacion.fecha_inicio > fin:
        raise ValidationError(f'{persona.nombre_completo} terminó la formación y está suspendido: '
                              'para inscribirlo, primero reactívalo en su ficha.')
