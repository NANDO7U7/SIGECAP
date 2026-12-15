from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from apps.core.models import AuditLog
from apps.core.permissions import is_administrator, require_administrative_permission

from .models import Capacitacion, Participacion, bloquear_capacitacion


PERMISO = 'capacitaciones.aprobar_horas'
TABLA_AUDITORIA = 'revision_horas_participacion'
Revision = Participacion.Revision


def puede_revisar(user):
    return is_administrator(user) and user.has_perm(PERMISO)


def puede_ver_historial(user):
    return puede_revisar(user) or user.has_perm('capacitaciones.view_participacion')


def snapshot(part):
    return {
        'estado': part.estado_horas,
        'horas_programadas': part.capacitacion.horas_duracion,
        'horas_completadas': part.horas_completadas,
        'horas_acreditadas': part.horas_reconocidas,
        'horas_almacenadas': part.horas_acreditadas,
        'calificacion': None if part.calificacion is None else str(part.calificacion),
        'responsable': str(part.revision_por_id) if part.revision_por_id else None,
        'fecha_revision': part.version_revision or None,
    }


def horas_enteras(data, field, limit):
    try:
        hours = int(data.get(field, ''))
    except (TypeError, ValueError):
        raise ValidationError('Ingresa horas enteras.') from None
    if not 0 <= hours <= limit:
        raise ValidationError(f'Las horas deben estar entre 0 y {limit}.')
    return hours


def nota_opcional(data):
    text = (data.get('calificacion') or '').strip().replace(',', '.')
    if not text:
        return None
    try:
        grade = Decimal(text).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise ValidationError('La nota debe ser un número entre 0 y 100.') from None
    if not Decimal(0) <= grade <= Decimal(100):
        raise ValidationError('La nota debe ser un número entre 0 y 100.')
    return grade


def resultado_unico(part, data, reason, limit):
    """Un solo formulario: aprobó, no aprobó o queda pendiente, con la nota y las horas en el mismo lugar."""
    result = data.get('resultado', '')
    if result not in ('aprobo', 'no_aprobo', 'pendiente'):
        raise ValidationError('Marca si aprobó, no aprobó o queda pendiente.')
    grade = nota_opcional(data)
    if result == 'aprobo':
        completed = horas_enteras(data, 'horas_completadas', limit)
        if (data.get('horas_acreditadas') or '').strip():
            accredited = horas_enteras(data, 'horas_acreditadas', completed)
        else:
            accredited = completed
        if not accredited:
            raise ValidationError('Para marcar que aprobó, las horas acreditadas deben ser mayores que 0.')
        state = Revision.APROBADO
    elif result == 'pendiente':
        # Todavía no termina las horas: se guarda lo que lleva y no se acredita nada.
        completed = horas_enteras(data, 'horas_completadas', limit) if (data.get('horas_completadas') or '').strip() else (
            part.horas_completadas or 0
        )
        state, accredited = Revision.PENDIENTE, 0
    else:
        if not reason:
            raise ValidationError('Indica el motivo por el que no aprobó.')
        completed = horas_enteras(data, 'horas_completadas', limit) if (data.get('horas_completadas') or '').strip() else (
            part.horas_completadas or 0
        )
        state, accredited = Revision.RECHAZADO, 0
    ya_decidido = part.acreditacion_historica or part.estado_revision in (Revision.APROBADO, Revision.RECHAZADO)
    if ya_decidido and not reason and (state, completed, accredited, grade) != (
        part.estado_revision, part.horas_completadas, part.horas_reconocidas, part.calificacion
    ):
        raise ValidationError('Indica el motivo al cambiar un resultado ya guardado.')
    return state, completed, accredited, grade


def guardar_revision(part, accion, data, user):
    before = snapshot(part)
    grade = part.calificacion
    reason = data.get('motivo', '').strip()
    limit = part.capacitacion.horas_duracion
    if part.estado_asistencia == 'Cancelado':
        raise ValidationError('La inscripción está retirada.')
    if len(reason) > 1000:
        raise ValidationError('El motivo admite hasta 1000 caracteres.')
    if accion == 'resultado':
        state, completed, accredited, grade = resultado_unico(part, data, reason, limit)
    elif accion == 'registrar':
        if part.acreditacion_historica or part.estado_revision not in (None, Revision.INSCRITO, Revision.PENDIENTE):
            raise ValidationError('Usa la corrección para cambiar una decisión anterior.')
        completed = horas_enteras(data, 'horas_completadas', limit)
        if part.estado_revision == Revision.PENDIENTE and not reason:
            raise ValidationError('Indica el motivo al cambiar horas completadas ya registradas.')
        state, accredited = Revision.PENDIENTE, 0
    elif accion in ('aprobar', 'aprobar_lote', 'rechazar'):
        if part.estado_revision != Revision.PENDIENTE:
            raise ValidationError('Solo se pueden decidir horas pendientes de aprobación.')
        completed = part.horas_completadas
        if accion == 'rechazar':
            if not reason:
                raise ValidationError('Indica el motivo del rechazo.')
            state, accredited = Revision.RECHAZADO, 0
        else:
            accredited = completed if accion == 'aprobar_lote' else horas_enteras(
                data, 'horas_acreditadas', min(completed, limit)
            )
            if not 0 < accredited <= min(completed, limit):
                raise ValidationError('Para aprobar, las horas deben ser positivas y respetar las horas completadas y programadas.')
            state = Revision.APROBADO
    elif accion == 'corregir':
        if not part.acreditacion_historica and part.estado_revision not in (Revision.APROBADO, Revision.RECHAZADO):
            raise ValidationError('Solo se corrigen decisiones previas o acreditaciones históricas.')
        if not reason:
            raise ValidationError('Indica el motivo de la corrección.')
        completed = horas_enteras(data, 'horas_completadas', limit)
        accredited = horas_enteras(data, 'horas_acreditadas', completed)
        state = Revision.APROBADO if accredited else Revision.RECHAZADO
    else:
        raise ValidationError('Acción de revisión desconocida.')

    if (state, completed, accredited, grade) == (
        part.estado_revision, part.horas_completadas, part.horas_acreditadas, part.calificacion
    ):
        raise ValidationError('La revisión no cambia los valores registrados.')
    part.calificacion = grade
    part.estado_revision = state
    part.horas_completadas = completed
    part.horas_acreditadas = accredited
    part.revision_por = user
    part.revision_en = timezone.now()
    part.save(update_fields=[
        'estado_revision', 'horas_completadas', 'horas_acreditadas', 'calificacion', 'revision_por', 'revision_en',
    ])
    AuditLog.objects.create(
        usuario=user, tabla_afectada=TABLA_AUDITORIA, registro_id=str(part.pk), accion='UPDATE',
        detalles={'operacion': accion, 'administrador': user.get_username(), 'motivo': reason,
                  'anterior': before, 'nuevo': snapshot(part)},
    )


@require_POST
def revisar_horas(request, pk):
    require_administrative_permission(request.user, PERMISO)
    action = request.POST.get('accion', '')
    try:
        if action == 'aprobar_lote':
            if request.POST.get('confirmar_lote') != 'si':
                raise ValidationError('Confirma la aprobación por lote.')
            ids = {UUID(value) for value in request.POST.getlist('participantes')}
        else:
            ids = {UUID(request.POST.get('participante', ''))}
        if not ids:
            raise ValidationError('Selecciona al menos un participante.')
        with transaction.atomic():
            course = bloquear_capacitacion(pk)
            parts = list(course.participaciones.filter(pk__in=ids).order_by('pk'))
            if len(parts) != len(ids):
                raise ValidationError('Algún participante seleccionado no pertenece a esta capacitación.')
            for part in parts:
                if request.POST.get(f'version_{part.pk}') != part.version_revision:
                    raise ValidationError('La revisión cambió desde que abriste la ficha. Actualiza la página y vuelve a intentarlo.')
                guardar_revision(part, action, request.POST, request.user)
        messages.success(request, f'Revisión registrada para {len(parts)} participante(s).')
    except Capacitacion.DoesNotExist as error:
        raise Http404 from error
    except ValueError:
        messages.error(request, 'Identificador de participante inválido.')
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    except OperationalError:
        messages.error(request, 'No se pudo guardar la revisión. Actualiza la ficha y vuelve a intentarlo.')
    return redirect('capacitaciones:detalle', pk=pk)


@require_safe
def historial_horas(request, pk, part_id):
    if not puede_ver_historial(request.user):
        raise PermissionDenied
    part = get_object_or_404(
        Participacion.objects.select_related('capacitacion', 'persona'), pk=part_id, capacitacion_id=pk,
    )
    history = AuditLog.objects.filter(tabla_afectada=TABLA_AUDITORIA, registro_id=str(part.pk))
    return render(request, 'capacitaciones/historial_horas.html', {'part': part, 'historial': history})
