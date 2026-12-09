import io
import json
import base64
import logging
import zipfile
from pathlib import Path
import qrcode
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from openpyxl.utils.exceptions import InvalidFileException
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.forms import DecimalField
from django.db.models import Q, Avg, Count, Sum, ProtectedError
from django.db import IntegrityError, connection, transaction
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from apps.catalogos.carga import nombre_normalizado
from apps.core.money import USD_EXCEL_FORMAT
from apps.core.permissions import (
    catalog_get_or_create, pif_user_profile, puede_editar_montos, puede_ver_montos,
    require_administrative_permission,
)
from django.http import Http404, JsonResponse, HttpResponse
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from apps.core.codigos import (
    anio_desde_fecha,
    previsualizar_codigo_capacitacion,
    siguiente_codigo_capacitacion,
    siguiente_codigo_persona,
)
from .forms import EvidenciaForm
from .models import Capacitacion, Participacion, Evidencia, EncuestaSatisfaccion, bloquear_capacitacion
from .revision_horas import puede_revisar, puede_ver_historial
from apps.catalogos.models import Facultad, AreaFormacion, TipoModalidad, Proveedor, Proyecto
from apps.personas.models import Persona
from apps.costos.models import GastoCapacitacion

logger = logging.getLogger(__name__)

MENSAJE_ERROR_DATOS = 'Revise los datos ingresados: hay valores no válidos o duplicados.'
MENSAJE_ERROR_NUMERICO = 'Las horas y el cupo deben ser números enteros.'


def mensaje_validacion(error):
    """Mensajes de ValidationError: son textos de validación pensados para el usuario."""
    return ' '.join(error.messages)


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def lista_capacitaciones(request):
    """
    Vista de listado maestro de capacitaciones con filtros avanzados, búsqueda y estado de evidencias.
    """
    query = request.GET.get('q', '')
    estado_filtro = request.GET.get('estado', '')
    area_filtro = request.GET.get('area', '')
    modalidad_filtro = request.GET.get('modalidad', '')
    facultad_filtro = request.GET.get('facultad', '')
    solo_evidencias_pendientes = request.GET.get('evidencias_pendientes', '')

    capacitaciones = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor'
    ).prefetch_related('facultades', 'evidencias').all()

    if query:
        capacitaciones = capacitaciones.filter(
            Q(codigo__icontains=query) |
            Q(nombre__icontains=query) |
            Q(descripcion__icontains=query)
        )
    if estado_filtro:
        capacitaciones = capacitaciones.filter(estado=estado_filtro)
    if area_filtro:
        capacitaciones = capacitaciones.filter(area_formacion_id=area_filtro)
    if modalidad_filtro:
        capacitaciones = capacitaciones.filter(tipo_modalidad__modalidad=modalidad_filtro)
    if facultad_filtro:
        capacitaciones = capacitaciones.filter(facultades__id=facultad_filtro).distinct()
    if solo_evidencias_pendientes == '1':
        capacitaciones = capacitaciones.filter(estado='Finalizada').annotate(num_ev=Count('evidencias')).filter(num_ev=0)

    areas = AreaFormacion.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)

    # Conteo de capacitaciones con evidencias pendientes
    total_evidencias_pendientes = Capacitacion.objects.filter(estado='Finalizada').annotate(num_ev=Count('evidencias')).filter(num_ev=0).count()

    context = {
        'capacitaciones': capacitaciones,
        'areas': areas,
        'facultades': facultades,
        'query': query,
        'estado_filtro': estado_filtro,
        'area_filtro': area_filtro,
        'modalidad_filtro': modalidad_filtro,
        'facultad_filtro': facultad_filtro,
        'solo_evidencias_pendientes': solo_evidencias_pendientes,
        'total_evidencias_pendientes': total_evidencias_pendientes,
    }
    return render(request, 'capacitaciones/lista.html', context)


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def calendario_view(request):
    """
    Calendario interactivo de capacitaciones con vista mensual y filtros por facultad y área.
    """
    facultad_filtro = request.GET.get('facultad', '')
    area_filtro = request.GET.get('area', '')
    estado_filtro = request.GET.get('estado', '')

    capacitaciones = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad'
    ).prefetch_related('facultades').all()

    if facultad_filtro:
        capacitaciones = capacitaciones.filter(facultades__id=facultad_filtro).distinct()
    if area_filtro:
        capacitaciones = capacitaciones.filter(area_formacion_id=area_filtro)
    if estado_filtro:
        capacitaciones = capacitaciones.filter(estado=estado_filtro)

    # Construir eventos JSON para FullCalendar
    eventos = []
    color_map = {
        'En Curso': '#0051d5',
        'Finalizada': '#059669',
        'Planificada': '#1e3a8a',
        'Cancelada': '#dc2626',
    }

    for cap in capacitaciones:
        eventos.append({
            'id': str(cap.id),
            'title': f"{cap.codigo}: {cap.nombre}",
            'start': cap.fecha_inicio.strftime('%Y-%m-%d'),
            # FullCalendar end date is exclusive for all-day events, add 1 day
            'end': (cap.fecha_fin + timedelta(days=1)).strftime('%Y-%m-%d'),
            'url': f"/capacitaciones/{cap.id}/",
            'backgroundColor': color_map.get(cap.estado, '#00236f'),
            'borderColor': color_map.get(cap.estado, '#00236f'),
            'extendedProps': {
                'area': cap.area_formacion.nombre,
                'modalidad': f"{cap.tipo_modalidad.tipo} ({cap.tipo_modalidad.modalidad})",
                'estado': cap.estado,
                'horas': cap.horas_duracion,
                'lugar': cap.lugar_o_enlace or 'Campus Central',
                'inscritos': cap.total_inscritos,
            }
        })

    facultades = Facultad.objects.filter(activo=True)
    areas = AreaFormacion.objects.filter(activo=True)

    context = {
        'eventos_json': json.dumps(eventos),
        'facultades': facultades,
        'areas': areas,
        'facultad_filtro': facultad_filtro,
        'area_filtro': area_filtro,
        'estado_filtro': estado_filtro,
        'total_eventos': len(eventos),
    }
    return render(request, 'capacitaciones/calendario.html', context)


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def detalle_capacitacion(request, pk):
    """
    Ficha de detalle integral de una capacitación: participantes, evidencias, finanzas, QR y encuestas.
    """
    capacitacion = get_object_or_404(
        Capacitacion.objects.select_related('area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'),
        pk=pk
    )
    participaciones = list(capacitacion.participaciones.select_related('persona', 'persona__facultad', 'revision_por'))
    facultades_participantes = sorted({
        part.persona.facultad.nombre if part.persona.facultad else 'Sin asignar'
        for part in participaciones
    })
    evidencias = capacitacion.evidencias.all()
    # Sin permiso de montos no se consultan los gastos.
    ver_montos = puede_ver_montos(request.user)
    gastos = capacitacion.gastos.all() if ver_montos else capacitacion.gastos.none()
    personas_disponibles = Persona.objects.filter(activo=True).exclude(participaciones__capacitacion=capacitacion)
    
    # Encuestas de Satisfacción
    encuestas = capacitacion.encuestas.select_related('participante').all()
    total_encuestas = encuestas.count()
    
    avg_claridad = encuestas.aggregate(avg=Avg('claridad_facilitador'))['avg'] or 0
    avg_dominio = encuestas.aggregate(avg=Avg('dominio_tema'))['avg'] or 0
    avg_utilidad = encuestas.aggregate(avg=Avg('utilidad_practica'))['avg'] or 0
    avg_materiales = encuestas.aggregate(avg=Avg('materiales_recursos'))['avg'] or 0
    
    promedio_global = capacitacion.promedio_satisfaccion or 0
    pct_satisfaccion = int((promedio_global / 5.0) * 100) if promedio_global else 0

    # Generar QR para asistencia en formato base64
    qr_url = request.build_absolute_uri(f"/capacitaciones/{capacitacion.id}/asistencia-qr/")
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(qr_url)
    qr.make(fit=True)
    img_qr = qr.make_image(fill_color="#00236f", back_color="white")
    
    qr_buffer = io.BytesIO()
    img_qr.save(qr_buffer, format="PNG")
    qr_base64 = base64.b64encode(qr_buffer.getvalue()).decode('utf-8')

    context = {
        'capacitacion': capacitacion,
        'participaciones': participaciones,
        'facultades_participantes': facultades_participantes,
        'estados_participantes': sorted({part.estado_horas for part in participaciones}),
        'inscritos': sum(part.estado_asistencia != 'Cancelado' for part in participaciones),
        'pendientes_horas': sum(part.estado_revision == 'pendiente' for part in participaciones),
        'participantes_acreditados': sum(bool(part.horas_reconocidas) for part in participaciones),
        'horas_acreditadas_curso': sum(part.horas_reconocidas for part in participaciones),
        'puede_revisar_horas': puede_revisar(request.user),
        'puede_ver_historial_horas': puede_ver_historial(request.user),
        'evidencias': evidencias,
        'gastos': gastos,
        'puede_ver_montos': ver_montos,
        'personas_disponibles': personas_disponibles,
        'encuestas': encuestas,
        'total_encuestas': total_encuestas,
        'avg_claridad': round(avg_claridad, 1),
        'avg_dominio': round(avg_dominio, 1),
        'avg_utilidad': round(avg_utilidad, 1),
        'avg_materiales': round(avg_materiales, 1),
        'promedio_global': promedio_global,
        'pct_satisfaccion': pct_satisfaccion,
        'qr_base64': qr_base64,
        'qr_url': qr_url,
    }
    return render(request, 'capacitaciones/detalle.html', context)


@permission_required('capacitaciones.add_capacitacion', raise_exception=True)
def crear_capacitacion(request):
    """
    Formulario de registro de una nueva capacitación.
    """

    if request.method == 'POST':
        codigo = (request.POST.get('codigo') or '').strip()
        nombre = request.POST.get('nombre')
        descripcion = request.POST.get('descripcion')
        area_id = request.POST.get('area_formacion')
        tipo_mod_id = request.POST.get('tipo_modalidad')
        proveedor_id = request.POST.get('proveedor')
        proyecto_id = request.POST.get('proyecto')
        horas = request.POST.get('horas_duracion') or 1
        fecha_inicio = request.POST.get('fecha_inicio')
        fecha_fin = request.POST.get('fecha_fin')
        estado = request.POST.get('estado', 'Planificada')
        lugar = request.POST.get('lugar_o_enlace')
        cupo = request.POST.get('cupo_maximo') or 30
        facultades_ids = request.POST.getlist('facultades')

        try:
            with transaction.atomic():
                datos_cap = {
                    'nombre': nombre,
                    'descripcion': descripcion,
                    'area_formacion_id': area_id,
                    'tipo_modalidad_id': tipo_mod_id,
                    'proveedor_id': proveedor_id if proveedor_id else None,
                    'proyecto_id': proyecto_id if proyecto_id else None,
                    'horas_duracion': int(horas),
                    'fecha_inicio': fecha_inicio,
                    'fecha_fin': fecha_fin,
                    'estado': estado,
                    'lugar_o_enlace': lugar,
                    'cupo_maximo': int(cupo),
                }
                codigo_final = codigo or siguiente_codigo_capacitacion(anio_desde_fecha(fecha_inicio))
                cap = Capacitacion.objects.create(codigo=codigo_final, **datos_cap)
                if facultades_ids:
                    cap.facultades.set(facultades_ids)

            messages.success(request, f"Capacitación '{nombre}' registrada exitosamente.")
            return redirect('capacitaciones:detalle', pk=cap.id)
        except ValueError:
            messages.error(request, MENSAJE_ERROR_NUMERICO)
        except ValidationError as error:
            messages.error(request, mensaje_validacion(error))
        except IntegrityError:
            logger.warning('Conflicto de integridad al crear capacitación (código=%r).', codigo, exc_info=True)
            messages.error(request, MENSAJE_ERROR_DATOS)

    areas = AreaFormacion.objects.filter(activo=True)
    tipos_modalidad = TipoModalidad.objects.filter(activo=True)
    proveedores = Proveedor.objects.filter(activo=True)
    proyectos = Proyecto.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)

    # Sugerir siguiente código sin consumir el contador
    next_code = previsualizar_codigo_capacitacion()

    context = {
        'areas': areas,
        'tipos_modalidad': tipos_modalidad,
        'proveedores': proveedores,
        'proyectos': proyectos,
        'facultades': facultades,
        'next_code': next_code,
        'accion': 'Crear',
    }
    return render(request, 'capacitaciones/crear_editar.html', context)


@permission_required('capacitaciones.change_capacitacion', raise_exception=True)
def editar_capacitacion(request, pk):
    """
    Formulario de edición de una capacitación existente.
    Permite modificar todos los campos generales, fechas, horas, cupo y facultades asociadas.
    """
    cap = get_object_or_404(
        Capacitacion.objects.select_related('area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'),
        pk=pk
    )


    if request.method == 'POST':
        codigo = request.POST.get('codigo')
        nombre = request.POST.get('nombre')
        descripcion = request.POST.get('descripcion')
        area_id = request.POST.get('area_formacion')
        tipo_mod_id = request.POST.get('tipo_modalidad')
        proveedor_id = request.POST.get('proveedor')
        proyecto_id = request.POST.get('proyecto')
        horas = request.POST.get('horas_duracion') or 1
        fecha_inicio = request.POST.get('fecha_inicio')
        fecha_fin = request.POST.get('fecha_fin')
        estado = request.POST.get('estado', cap.estado)
        lugar = request.POST.get('lugar_o_enlace')
        cupo = request.POST.get('cupo_maximo') or 30
        facultades_ids = request.POST.getlist('facultades')

        try:
            # Atómico: los datos generales y las facultades se guardan juntos o nada.
            with transaction.atomic():
                cap.codigo = codigo
                cap.nombre = nombre
                cap.descripcion = descripcion
                cap.area_formacion_id = area_id
                cap.tipo_modalidad_id = tipo_mod_id
                cap.proveedor_id = proveedor_id if proveedor_id else None
                cap.proyecto_id = proyecto_id if proyecto_id else None
                cap.horas_duracion = int(horas)
                cap.fecha_inicio = fecha_inicio
                cap.fecha_fin = fecha_fin
                cap.estado = estado
                cap.lugar_o_enlace = lugar
                cap.cupo_maximo = int(cupo)
                cap.save()

                if facultades_ids:
                    cap.facultades.set(facultades_ids)

            messages.success(request, f"Capacitación '{nombre}' actualizada exitosamente.")
            return redirect('capacitaciones:detalle', pk=cap.id)
        except ValueError:
            messages.error(request, MENSAJE_ERROR_NUMERICO)
        except ValidationError as error:
            messages.error(request, mensaje_validacion(error))
        except IntegrityError:
            logger.warning('Conflicto de integridad al editar capacitación %s.', cap.pk, exc_info=True)
            messages.error(request, MENSAJE_ERROR_DATOS)

    areas = AreaFormacion.objects.filter(activo=True)
    tipos_modalidad = TipoModalidad.objects.filter(activo=True)
    proveedores = Proveedor.objects.filter(activo=True)
    proyectos = Proyecto.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)
    facultades_seleccionadas = list(cap.facultades.values_list('id', flat=True))

    context = {
        'capacitacion': cap,
        'areas': areas,
        'tipos_modalidad': tipos_modalidad,
        'proveedores': proveedores,
        'proyectos': proyectos,
        'facultades': facultades,
        'facultades_seleccionadas': facultades_seleccionadas,
        'next_code': cap.codigo,
        'accion': 'Editar',
    }
    return render(request, 'capacitaciones/crear_editar.html', context)


@permission_required('capacitaciones.add_capacitacion', raise_exception=True)
def duplicar_capacitacion(request, pk):
    """
    Duplica/Clona una capacitación existente para crear rápidamente una nueva edición en segundos.
    """

    original = get_object_or_404(Capacitacion, pk=pk)
    
    # Sugerir nuevo código para la réplica sin consumir el contador
    nuevo_codigo = previsualizar_codigo_capacitacion()

    if request.method == 'POST':
        nuevo_nombre = request.POST.get('nombre', f"{original.nombre} (Nueva Edición)")
        codigo_enviado = (request.POST.get('codigo') or '').strip()
        fecha_inicio = request.POST.get('fecha_inicio', original.fecha_inicio)
        fecha_fin = request.POST.get('fecha_fin', original.fecha_fin)
        
        try:
            with transaction.atomic():
                datos_replica = {
                    'nombre': nuevo_nombre,
                    'descripcion': original.descripcion,
                    'area_formacion': original.area_formacion,
                    'tipo_modalidad': original.tipo_modalidad,
                    'proveedor': original.proveedor,
                    'proyecto': original.proyecto,
                    'horas_duracion': original.horas_duracion,
                    'fecha_inicio': fecha_inicio,
                    'fecha_fin': fecha_fin,
                    'estado': 'Planificada',
                    'lugar_o_enlace': original.lugar_o_enlace,
                    'cupo_maximo': original.cupo_maximo,
                }
                codigo_final = codigo_enviado or siguiente_codigo_capacitacion(anio_desde_fecha(fecha_inicio))
                nueva_cap = Capacitacion.objects.create(codigo=codigo_final, **datos_replica)
                # Copiar facultades destinatarias
                nueva_cap.facultades.set(original.facultades.all())

            messages.success(request, f"¡Capacitación duplicada exitosamente! Se ha creado '{nueva_cap.nombre}'.")
            return redirect('capacitaciones:detalle', pk=nueva_cap.id)
        except ValidationError as error:
            messages.error(request, mensaje_validacion(error))
        except IntegrityError:
            logger.warning('Conflicto de integridad al duplicar capacitación %s.', original.pk, exc_info=True)
            messages.error(request, MENSAJE_ERROR_DATOS)

    areas = AreaFormacion.objects.filter(activo=True)
    tipos_modalidad = TipoModalidad.objects.filter(activo=True)
    proveedores = Proveedor.objects.filter(activo=True)
    proyectos = Proyecto.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)

    context = {
        'original': original,
        'nuevo_codigo': nuevo_codigo,
        'areas': areas,
        'tipos_modalidad': tipos_modalidad,
        'proveedores': proveedores,
        'proyectos': proyectos,
        'facultades': facultades,
    }
    return render(request, 'capacitaciones/duplicar.html', context)


@permission_required('capacitaciones.add_participacion', raise_exception=True)
def qr_asistencia_view(request, pk):
    """
    Póster / Proyector de Pantalla con Código QR para registro de asistencia sin listas en papel.
    """
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    qr_url = request.build_absolute_uri(f"/capacitaciones/{capacitacion.id}/asistencia-qr/")
    
    qr = qrcode.QRCode(box_size=10, border=3)
    qr.add_data(qr_url)
    qr.make(fit=True)
    img_qr = qr.make_image(fill_color="#00236f", back_color="white")
    
    qr_buffer = io.BytesIO()
    img_qr.save(qr_buffer, format="PNG")
    qr_base64 = base64.b64encode(qr_buffer.getvalue()).decode('utf-8')

    context = {
        'capacitacion': capacitacion,
        'qr_base64': qr_base64,
        'qr_url': qr_url,
    }
    return render(request, 'capacitaciones/qr_poster.html', context)


@permission_required('capacitaciones.add_participacion', raise_exception=True)
def registrar_asistencia_qr(request, pk):
    """
    Página de auto-registro escaneada por el participante desde su celular/tablet.
    Marca asistencia instantáneamente sin listas en papel.
    """
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    qr_habilitado = capacitacion.asistencia_qr_habilitada
    puede_ver_padron = request.user.has_perm('personas.view_persona')
    personas = (
        Persona.objects.filter(activo=True).order_by('apellidos', 'nombres')
        if qr_habilitado and puede_ver_padron
        else Persona.objects.none()
    )
    context = {
        'capacitacion': capacitacion,
        'personas': personas,
        'qr_habilitado': qr_habilitado,
        'puede_ver_padron': puede_ver_padron,
    }

    if not qr_habilitado:
        status_code = 403 if request.method == 'POST' else 200
        if request.method == 'POST':
            messages.error(
                request,
                'El registro de asistencia por código QR está deshabilitado para esta capacitación.',
            )
        return render(request, 'capacitaciones/asistencia_scan.html', context, status=status_code)

    if request.method == 'POST':
        identificador = request.POST.get('identificador', '').strip()

        persona = Persona.objects.filter(
            Q(codigo_empleado__iexact=identificador) |
            Q(documento_identidad__iexact=identificador) |
            Q(email_institucional__iexact=identificador)
        ).first()

        if persona:
            part, _ = Participacion.objects.get_or_create(
                capacitacion=capacitacion,
                persona=persona,
                defaults={'estado_asistencia': 'Asistió'},
            )
            if part.estado_asistencia == 'Cancelado':
                messages.error(request, 'La inscripción está retirada. Contacta con el responsable del curso.')
                return redirect('capacitaciones:asistencia_qr', pk=pk)
            Participacion.objects.filter(pk=part.pk, estado_asistencia='Inscrito').update(estado_asistencia='Asistió')

            return render(
                request,
                'capacitaciones/asistencia_confirmacion.html',
                {
                    'capacitacion': capacitacion,
                    'persona': persona,
                    'exito': True,
                },
            )
        messages.error(request, f"No se encontró ningún docente o empleado con el identificador '{identificador}'. Verifica tu código o DNI.")

    return render(request, 'capacitaciones/asistencia_scan.html', context)


@permission_required('capacitaciones.add_evidencia', raise_exception=True)
def cargar_evidencia_view(request, pk):
    """
    Carga de evidencias documentales (listas firmadas, fotos, informes, copias de diplomas).
    """
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    
    if request.method == 'POST':
        form = EvidenciaForm(request.POST, request.FILES)
        if form.is_valid():
            evidencia = form.save(commit=False)
            archivo = form.cleaned_data['archivo']
            evidencia.capacitacion = capacitacion
            evidencia.nombre_original = Path(archivo.name).name[:255]
            evidencia.tamano_bytes = archivo.size
            evidencia.mime_type = form.mime_verificado
            evidencia.save()
            messages.success(
                request,
                f"Evidencia digital '{evidencia.nombre_original}' cargada exitosamente para '{capacitacion.codigo}'.",
            )
        else:
            errores = ' '.join(err for errs in form.errors.values() for err in errs)
            messages.error(request, errores or 'No se pudo cargar la evidencia.')

    return redirect('capacitaciones:detalle', pk=pk)



@permission_required('capacitaciones.add_participacion', raise_exception=True)
def inscribir_participante(request, pk):
    """
    Inscribe o asigna un participante a la capacitación.
    """
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    if request.method == 'POST':
        persona_id = request.POST.get('persona_id')

        if persona_id:
            try:
                calificacion = DecimalField(
                    required=False, min_value=0, max_value=100, max_digits=5, decimal_places=2,
                ).clean(request.POST.get('calificacion'))
                _, created = Participacion.objects.get_or_create(
                    capacitacion=capacitacion,
                    persona_id=persona_id,
                    defaults={'calificacion': calificacion},
                )
                if created:
                    messages.success(request, 'Participante inscrito correctamente.')
                else:
                    messages.error(request, 'La persona ya tiene una inscripción en esta capacitación.')
            except ValidationError as error:
                messages.error(request, mensaje_validacion(error))
            except IntegrityError:
                logger.warning('Conflicto al inscribir persona %r en capacitación %s.', persona_id, pk, exc_info=True)
                messages.error(request, 'No se pudo inscribir: la persona no existe o ya está inscrita.')
                
    return redirect('capacitaciones:detalle', pk=pk)


@permission_required('capacitaciones.add_encuestasatisfaccion', raise_exception=True)
def responder_encuesta(request, pk):
    """
    Formulario de evaluación y encuesta de satisfacción institucional post-capacitación.
    """
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    docente_id = request.GET.get('docente') or request.POST.get('participante_id')
    docente = Persona.objects.filter(pk=docente_id).first() if docente_id else None

    if request.method == 'POST':
        aspectos_pos = request.POST.get('aspectos_positivos', '')
        aspectos_mej = request.POST.get('aspectos_mejora', '')

        try:
            claridad = int(request.POST.get('claridad_facilitador', 5))
            dominio = int(request.POST.get('dominio_tema', 5))
            utilidad = int(request.POST.get('utilidad_practica', 5))
            materiales = int(request.POST.get('materiales_recursos', 5))
            EncuestaSatisfaccion.objects.create(
                capacitacion=capacitacion,
                participante=docente,
                claridad_facilitador=claridad,
                dominio_tema=dominio,
                utilidad_practica=utilidad,
                materiales_recursos=materiales,
                aspectos_positivos=aspectos_pos,
                aspectos_mejora=aspectos_mej,
            )
            messages.success(request, "¡Muchas gracias! Tu evaluación y retroalimentación han sido registradas exitosamente.")
            
            if docente:
                return redirect(f'/personas/portal/?docente={docente.id}')
            return redirect('capacitaciones:detalle', pk=capacitacion.id)
        except ValueError:
            messages.error(request, 'Las calificaciones deben ser números enteros.')
        except ValidationError as error:
            messages.error(request, mensaje_validacion(error))
        except IntegrityError:
            logger.warning('Conflicto de integridad al guardar encuesta de %s.', pk, exc_info=True)
            messages.error(request, 'No se pudo registrar la encuesta: revise los datos o si ya fue enviada.')

    context = {
        'capacitacion': capacitacion,
        'docente': docente,
    }
    return render(request, 'capacitaciones/encuesta.html', context)


# ==============================================================================
# CONSOLA INTEGRAL UGB · PIF (CONECTADA A POSTGRESQL)
# ==============================================================================

# Claves de montos del PIF: solo se calculan y envían con puede_ver_montos().
CAMPOS_MONTOS_PIF = (
    'costo_publicado', 'inv_honorarios', 'inv_materiales', 'viaticos_alimentacion',
    'gastos_transporte', 'gastos_alojamiento', 'total_invertido',
)


def montos_capacitacion_pif(c):
    """Montos de una capacitación por rubro. Usa los gastos precargados (prefetch) si los hay."""
    lista_gastos = list(c.gastos.all())
    gastos = {g.rubro: float(g.monto_ejecutado) for g in lista_gastos}
    otro_gasto = next((g for g in lista_gastos if g.rubro == 'Otro'), None)
    costo_pub = float(otro_gasto.monto_planificado if otro_gasto else 0.0)
    if costo_pub == 0.0 and otro_gasto:
        costo_pub = float(otro_gasto.monto_ejecutado)

    inv_hon = gastos.get('Inscripción / Honorarios', 0.0)
    inv_mat = gastos.get('Materiales y Didácticos', 0.0)
    viat_alim = gastos.get('Alimentación / Coffee Break', 0.0)
    gast_trans = gastos.get('Transporte / Pasajes', 0.0)
    gast_aloj = gastos.get('Viáticos y Hospedaje', 0.0)
    suma_rubros = inv_hon + inv_mat + viat_alim + gast_trans + gast_aloj
    total_inv = suma_rubros if suma_rubros > 0 else (costo_pub if costo_pub > 0 else 0.0)
    return {
        'costo_publicado': costo_pub,
        'inv_honorarios': inv_hon,
        'inv_materiales': inv_mat,
        'viaticos_alimentacion': viat_alim,
        'gastos_transporte': gast_trans,
        'gastos_alojamiento': gast_aloj,
        'total_invertido': total_inv,
    }


def serialize_capacitacion_pif(c, *, incluir_montos):
    """Serializa una capacitación para la Consola PIF y el Excel.

    incluir_montos es obligatorio a propósito: cada llamada decide según puede_ver_montos().
    Sin él, la respuesta no contiene ninguna clave de CAMPOS_MONTOS_PIF.
    """
    asistentes = []
    for part in c.participaciones.all():
        if part.estado_asistencia == 'Cancelado':
            continue
        p = part.persona
        nombre = f"{p.nombres} {p.apellidos}".strip() or p.nombre_completo
        asistentes.append({
            'nombre': nombre,
            'puesto': p.cargo_actual or 'Docente',
            'persona_id': str(p.pk),
            'estado': part.estado_asistencia,
            'estado_horas': part.estado_horas,
            'horas_completadas': part.horas_completadas,
            'horas_acreditadas': part.horas_reconocidas,
        })

    horario = ""
    comentarios = ""
    if c.observaciones:
        if "Horario:" in c.observaciones:
            parts = c.observaciones.split("Horario:", 1)
            comentarios = parts[0].strip(" |")
            horario = parts[1].strip()
        else:
            comentarios = c.observaciones

    datos = {
        'id': str(c.id),
        'codigo': c.codigo,
        'tipo': c.tipo_modalidad.tipo if c.tipo_modalidad else 'Taller',
        'modalidad': c.tipo_modalidad.modalidad if c.tipo_modalidad else 'Virtual',
        'localidad': c.proveedor.pais if (c.proveedor and c.proveedor.pais) else 'Nacional',
        'proveedor': c.proveedor.nombre if c.proveedor else 'No especificado',
        'contacto': c.proveedor.contacto_nombre if (c.proveedor and c.proveedor.contacto_nombre) else '',
        'nombre_evento': c.nombre,
        'lugar': c.lugar_o_enlace or 'Campus Central',
        'fecha_inicio': c.fecha_inicio.strftime('%Y-%m-%d') if hasattr(c.fecha_inicio, 'strftime') else str(c.fecha_inicio or ''),
        'fecha_fin': c.fecha_fin.strftime('%Y-%m-%d') if hasattr(c.fecha_fin, 'strftime') else str(c.fecha_fin or ''),
        'horario': horario,
        'horas_totales': c.horas_duracion,
        'horas_completadas': sum(a['horas_completadas'] or 0 for a in asistentes),
        'horas_acreditadas': sum(a['horas_acreditadas'] for a in asistentes),
        'asistentes': asistentes,
        'unidades': [f.nombre for f in c.facultades.all()],
        'codigo_proyecto': c.proyecto.codigo if c.proyecto else 'IGA004',
        'area_pif': c.area_formacion.nombre if c.area_formacion else 'Especialidad',
        'estado': c.estado,
        'comentarios': comentarios
    }
    if incluir_montos:
        datos.update(montos_capacitacion_pif(c))
    return datos


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def sistema_gestion_view(request):
    """
    Consola Integral UGB · PIF para la Gestión del Plan Integral de Formación Docente.
    Conectada a la base de datos PostgreSQL, calcula KPIs, y provee vistas de Registro,
    Directorio Docente y Control Presupuestario.
    """
    ver_montos = puede_ver_montos(request.user)
    caps = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'
    ).prefetch_related('facultades', 'participaciones__persona').all().order_by('-fecha_inicio')
    if ver_montos:
        caps = caps.prefetch_related('gastos')

    serialized_caps = [serialize_capacitacion_pif(c, incluir_montos=ver_montos) for c in caps]

    # Presupuesto aprobado por proyecto: también es un monto.
    proyectos_dict = {}
    for p in Proyecto.objects.filter(activo=True) if ver_montos else ():
        proyectos_dict[p.codigo] = {
            'nombre': p.nombre,
            'aprobado': float(p.presupuesto_asignado)
        }

    if ver_montos and not proyectos_dict:
        proyectos_dict = {
            "IGA004": {"nombre": "Innovación y Gestión Académica - Especialidad y Pedagogía", "aprobado": 2500.00},
            "IGA005": {"nombre": "Innovación y Gestión Académica - Enfoque Socioformativo", "aprobado": 1500.00},
            "FOR002": {"nombre": "Plan Integral de Formación Docente (Hoja Presupuesto)", "aprobado": 2000.00}
        }

    areas = AreaFormacion.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)
    tipos_modalidad = TipoModalidad.objects.filter(activo=True)
    proyectos = Proyecto.objects.filter(activo=True)
    proveedores = Proveedor.objects.filter(activo=True)

    safe_caps_json = json.dumps(serialized_caps).replace('<', '\\u003c').replace('>', '\\u003e')
    safe_proy_json = json.dumps(proyectos_dict).replace('<', '\\u003c').replace('>', '\\u003e')

    context = {
        'capacitaciones_json': safe_caps_json,
        'current_user_profile': pif_user_profile(request.user),
        'proyectos_json': safe_proy_json,
        'total_eventos': len(serialized_caps),
        'motor_catalogo': {'sqlite': 'SQLite', 'postgresql': 'PostgreSQL'}.get(connection.vendor, 'SIGECAP'),
        'areas': areas,
        'facultades': facultades,
        'tipos_modalidad': tipos_modalidad,
        'proyectos': proyectos,
        'proveedores': proveedores,
    }
    return render(request, 'capacitaciones/sistema_gestion.html', context)


@require_http_methods(["POST"])
def auth_login_api(request):
    """
    Autentica usuario en el servidor de forma segura sin exponer credenciales al cliente.
    """
    try:
        data = json.loads(request.body)
    except ValueError:  # JSONDecodeError y UnicodeDecodeError: cuerpo de formulario.
        data = request.POST.dict()

    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Solicitud no válida.'}, status=400)
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''

    from django.contrib.auth import authenticate, login
    user = authenticate(request, username=username, password=password)

    if user is not None:
        login(request, user)
        from django.middleware.csrf import get_token
        return JsonResponse({'status': 'success', 'user': pif_user_profile(user),
                             'csrf_token': get_token(request)})
    else:
        return JsonResponse({
            'status': 'error',
            'message': 'Credenciales inválidas. Verifique el usuario y la contraseña.'
        }, status=401)


# Campos de montos que puede enviar el formulario PIF (total_invertido es derivado).
CAMPOS_MONTOS_ENTRADA_PIF = (
    'costo_publicado', 'inv_honorarios', 'inv_materiales',
    'viaticos_alimentacion', 'gastos_transporte', 'gastos_alojamiento',
)


def resolver_area_pif(request, nombre):
    area = AreaFormacion.objects.filter(nombre__iexact=nombre).first()
    if area:
        return area
    code = f'PIF-{nombre[:3].upper()}'
    area, _ = catalog_get_or_create(request, AreaFormacion, codigo=code, defaults={'nombre': nombre})
    if nombre_normalizado(area.nombre) != nombre_normalizado(nombre):
        raise ValidationError(f'El código {code} ya corresponde a «{area.nombre}». Seleccione el nombre exacto del catálogo.')
    return area


def _obtener_o_crear_docente(
    request,
    nombres,
    apellidos,
    cargo_actual='Docente',
    facultad=None,
    match_nombre_completo=None,
):
    persona = Persona.objects.filter(nombres=nombres, apellidos=apellidos).first()
    if not persona and match_nombre_completo:
        persona = Persona.objects.filter(nombres__iexact=match_nombre_completo).first()
    if persona:
        return persona, False
    if not request.user.has_perm('personas.add_persona'):
        raise PermissionDenied
    kwargs = {
        'codigo_empleado': siguiente_codigo_persona(),
        'nombres': nombres,
        'apellidos': apellidos,
        'cargo_actual': cargo_actual,
        'tipo_personal': 'Docente',
    }
    if facultad is not None:
        kwargs['facultad'] = facultad
    return Persona.objects.create(**kwargs), True


@require_http_methods(["POST"])
@transaction.atomic
def guardar_capacitacion_pif_api(request):
    """API para registrar o actualizar capacitaciones directamente en PostgreSQL con validación estricta de permisos."""
    try:
        data = json.loads(request.body)
    except ValueError:  # JSONDecodeError y UnicodeDecodeError: cuerpo de formulario.
        data = request.POST.dict()

    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Solicitud no valida.'}, status=400)
    cap_id = data.get('id')
    permission = 'capacitaciones.change_capacitacion' if cap_id else 'capacitaciones.add_capacitacion'
    if not request.user.has_perm(permission):
        raise PermissionDenied
    # Los gastos solo se reescriben si el payload trae montos; hacerlo exige permisos de costos.
    trae_montos = any(campo in data for campo in CAMPOS_MONTOS_ENTRADA_PIF)
    if trae_montos and not puede_editar_montos(request.user):
        raise PermissionDenied
    # An update must refer to an existing event; never fall back to creation.
    cap = None
    if cap_id:
        try:
            cap = bloquear_capacitacion(cap_id)
        except Capacitacion.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Capacitación no encontrada.'}, status=404)
        except ValidationError:
            return JsonResponse({'status': 'error', 'message': 'Capacitación no válida.'}, status=400)

    nombre = data.get('nombre_evento', '').strip()
    if not nombre:
        return JsonResponse({'status': 'error', 'message': 'El nombre del evento es obligatorio.'}, status=400)

    tipo_str = data.get('tipo', 'Taller')
    modalidad_str = data.get('modalidad', 'Virtual')
    tipo_mod = TipoModalidad.objects.filter(tipo__iexact=tipo_str, modalidad__iexact=modalidad_str).first()
    if not tipo_mod:
        tipo_mod, _ = catalog_get_or_create(request, TipoModalidad, tipo=tipo_str, modalidad=modalidad_str)

    try:
        area = resolver_area_pif(request, data.get('area_pif', 'Especialidad'))
    except ValidationError as error:
        transaction.set_rollback(True)
        return JsonResponse({'status': 'error', 'message': error.message}, status=400)

    cod_proy = data.get('codigo_proyecto', 'IGA004').strip().upper()
    proy = Proyecto.objects.filter(codigo=cod_proy).first()
    if not proy:
        proy, _ = catalog_get_or_create(request, Proyecto, codigo=cod_proy, defaults={'nombre': f'Proyecto {cod_proy}', 'presupuesto_asignado': Decimal('2000.00')})

    prov_nombre = data.get('proveedor', 'No especificado').strip()
    contacto = data.get('contacto', '').strip()
    localidad = data.get('localidad', 'Nacional').strip()
    proveedor = Proveedor.objects.filter(nombre__iexact=prov_nombre).first()
    if not proveedor and prov_nombre:
        require_administrative_permission(request.user, 'catalogos.add_proveedor')
        proveedor = Proveedor.objects.create(
            nombre=prov_nombre,
            contacto_nombre=contacto,
            pais=localidad,
            tipo='Interno' if 'UGB' in prov_nombre.upper() else 'Externo'
        )
    elif proveedor and contacto and (proveedor.contacto_nombre != contacto or proveedor.pais != localidad):
        require_administrative_permission(request.user, 'catalogos.change_proveedor')
        proveedor.contacto_nombre = contacto
        proveedor.pais = localidad
        proveedor.save()

    fecha_inicio = data.get('fecha_inicio') or timezone.now().strftime('%Y-%m-%d')
    try:
        horas = max(1, min(1000, int(float(data.get('horas_totales', cap.horas_duracion if cap else 8)))))
    except (ValueError, TypeError):
        horas = cap.horas_duracion if cap else 8
    horario = data.get('horario', '').strip()
    comentarios = data.get('comentarios', '').strip()
    observaciones = f"{comentarios} | Horario: {horario}".strip(" |")

    if not cap:
        cap = Capacitacion.objects.create(
            codigo=siguiente_codigo_capacitacion(anio_desde_fecha(fecha_inicio)),
            nombre=nombre,
            tipo_modalidad=tipo_mod,
            area_formacion=area,
            proyecto=proy,
            proveedor=proveedor,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_inicio,
            horas_duracion=horas,
            estado=data.get('estado', 'Finalizada'),
            lugar_o_enlace=data.get('lugar', 'Campus Central'),
            observaciones=observaciones,
        )
    else:
        cap.nombre = nombre
        cap.tipo_modalidad = tipo_mod
        cap.area_formacion = area
        cap.proyecto = proy
        cap.proveedor = proveedor
        cap.fecha_inicio = fecha_inicio
        cap.fecha_fin = fecha_inicio
        cap.horas_duracion = horas
        cap.estado = data.get('estado', cap.estado)
        cap.lugar_o_enlace = data.get('lugar', cap.lugar_o_enlace)
        cap.observaciones = observaciones
        try:
            cap.save()
        except ValidationError as error:
            transaction.set_rollback(True)
            return JsonResponse({'status': 'error', 'message': ' '.join(error.messages)}, status=400)

    # Facultades
    unidades = data.get('unidades', [])
    if isinstance(unidades, str):
        unidades = [u.strip() for u in unidades.split('\n') if u.strip()]
    fac_objs = []
    for u_nom in unidades:
        fac = Facultad.objects.filter(nombre__iexact=u_nom).first()
        if not fac:
            fac, _ = catalog_get_or_create(request, Facultad, codigo=u_nom[:4].upper(), defaults={'nombre': u_nom})
        fac_objs.append(fac)
    cap.facultades.set(fac_objs)

    # Asistentes
    asistentes = data.get('asistentes', [])
    if isinstance(asistentes, str):
        try:
            asistentes = json.loads(asistentes)
        except ValueError:
            asistentes = []
    if not isinstance(asistentes, list):
        asistentes = []

    for a in asistentes:
        nom_part = a.get('nombre', '').strip()
        puesto = a.get('puesto', 'Docente').strip()
        if not nom_part:
            continue
        part_split = nom_part.split(' ', 1)
        p_nombres = part_split[0]
        p_apellidos = part_split[1] if len(part_split) > 1 else ''
        if a.get('persona_id'):
            persona = get_object_or_404(Persona, pk=a['persona_id'])
            creada = False
        else:
            persona, creada = _obtener_o_crear_docente(
                request,
                p_nombres,
                p_apellidos,
                cargo_actual=puesto,
                facultad=fac_objs[0] if fac_objs else None,
                match_nombre_completo=nom_part,
            )
        if not creada and puesto and persona.cargo_actual != puesto:
            if not request.user.has_perm('personas.change_persona'):
                raise PermissionDenied
            persona.cargo_actual = puesto
            persona.save()

        Participacion.objects.get_or_create(capacitacion=cap, persona=persona)

    if not trae_montos:
        # Sin montos en el payload, los gastos registrados se conservan intactos.
        return JsonResponse({'status': 'success', 'data': serialize_capacitacion_pif(cap, incluir_montos=puede_ver_montos(request.user)), 'message': f'Capacitación "{cap.nombre}" guardada exitosamente.'})

    # Rubros de Gasto con validación de no-negatividad
    cap.gastos.all().delete()
    def parse_decimal(val):
        try:
            valor = Decimal(str(val or 0))
        except InvalidOperation:
            return Decimal('0')
        # NaN/Infinity no son montos válidos (y NaN no admite comparación).
        return max(Decimal('0'), valor) if valor.is_finite() else Decimal('0')

    costo_pub = parse_decimal(data.get('costo_publicado'))
    inv_hon = parse_decimal(data.get('inv_honorarios'))
    inv_mat = parse_decimal(data.get('inv_materiales'))
    viat_alim = parse_decimal(data.get('viaticos_alimentacion'))
    gast_trans = parse_decimal(data.get('gastos_transporte'))
    gast_aloj = parse_decimal(data.get('gastos_alojamiento'))

    if inv_hon > 0:
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Inscripción / Honorarios', monto_planificado=inv_hon, monto_ejecutado=inv_hon, estado='Ejecutado')
    if inv_mat > 0:
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Materiales y Didácticos', monto_planificado=inv_mat, monto_ejecutado=inv_mat, estado='Ejecutado')
    if viat_alim > 0:
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Alimentación / Coffee Break', monto_planificado=viat_alim, monto_ejecutado=viat_alim, estado='Ejecutado')
    if gast_trans > 0:
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Transporte / Pasajes', monto_planificado=gast_trans, monto_ejecutado=gast_trans, estado='Ejecutado')
    if gast_aloj > 0:
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Viáticos y Hospedaje', monto_planificado=gast_aloj, monto_ejecutado=gast_aloj, estado='Ejecutado')
    if costo_pub > 0:
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Otro', monto_planificado=costo_pub, monto_ejecutado=costo_pub, estado='Planificado', descripcion='Costo Publicado Institucional')

    return JsonResponse({'status': 'success', 'data': serialize_capacitacion_pif(cap, incluir_montos=puede_ver_montos(request.user)), 'message': f'Capacitación "{cap.nombre}" guardada exitosamente.'})


@require_http_methods(["POST", "DELETE"])
@permission_required('capacitaciones.delete_capacitacion', raise_exception=True)
def eliminar_capacitacion_pif_api(request, pk):
    """API para eliminar una capacitación de PostgreSQL."""
    cap = get_object_or_404(Capacitacion, pk=pk)
    nombre = cap.nombre
    try:
        cap.delete()
    except ProtectedError:
        return JsonResponse({'status': 'error', 'message': 'La capacitación conserva inscripciones y su historial.'}, status=409)
    return JsonResponse({'status': 'success', 'message': f'Capacitación "{nombre}" eliminada correctamente.'})


@require_http_methods(["POST"])
@permission_required('capacitaciones.add_capacitacion', raise_exception=True)
@transaction.atomic
def importar_excel_pif_api(request):
    """API para procesar e importar la plantilla Excel institucional directamente a PostgreSQL."""
    if 'excel_file' not in request.FILES:
        return JsonResponse({'status': 'error', 'message': 'No se adjuntó ningún archivo Excel.'}, status=400)

    file = request.FILES['excel_file']
    if not file.name.lower().endswith(('.xlsx', '.xlsm')):
        return JsonResponse({'status': 'error', 'message': 'Formato no permitido. Solo se aceptan archivos Excel (.xlsx o .xlsm).'}, status=400)
    if file.size > 15 * 1024 * 1024:
        return JsonResponse({'status': 'error', 'message': 'El archivo excede el tamaño máximo permitido (15 MB).'}, status=400)

    try:
        import openpyxl
        wb = openpyxl.load_workbook(file, data_only=True)
        sheet_name = "Registro" if "Registro" in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]

        imported_count = 0
        skipped_notes = 0

        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not any(row):
                continue
            tipo = str(row[0] or "").strip()
            nombre_evento = str(row[5] or "").strip()

            if not tipo and not nombre_evento:
                continue
            if not tipo and nombre_evento:
                skipped_notes += 1
                continue

            # Fecha
            fecha_val = row[7]
            if isinstance(fecha_val, datetime):
                fecha_str = fecha_val.strftime('%Y-%m-%d')
            elif fecha_val:
                fecha_str = str(fecha_val)[:10]
            else:
                fecha_str = timezone.now().strftime('%Y-%m-%d')

            modalidad = str(row[4] or "Virtual").strip()
            tm, _ = catalog_get_or_create(request, TipoModalidad, tipo=tipo or "Taller", modalidad=modalidad or "Virtual")

            area_str = str(row[14] or "Especialidad").strip()
            area = resolver_area_pif(request, area_str)

            cod_proy = str(row[13] or "IGA004").strip()
            proy, _ = catalog_get_or_create(request, Proyecto, codigo=cod_proy, defaults={'nombre': f'Proyecto {cod_proy}', 'presupuesto_asignado': Decimal('2000.00')})

            prov_str = str(row[1] or "No especificado").strip()
            contacto_str = str(row[2] or "").strip()
            prov, _ = catalog_get_or_create(request, Proveedor, nombre=prov_str, defaults={'contacto_nombre': contacto_str, 'pais': str(row[3] or 'Nacional')})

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
                lugar_o_enlace=str(row[6] or 'Campus Central').strip(),
                observaciones=f"{str(row[22] or '')} | Horario: {str(row[8] or '')}".strip(" |"),
            )

            # Unidades
            unidades_raw = str(row[12] or "").split('\n')
            for u in unidades_raw:
                u = u.strip()
                if u:
                    fac, _ = catalog_get_or_create(request, Facultad, codigo=u[:4].upper(), defaults={'nombre': u})
                    cap.facultades.add(fac)

            # Participantes
            part_names = [p.strip() for p in str(row[10] or "").split('\n') if p.strip()]
            part_puestos = [p.strip() for p in str(row[11] or "").split('\n') if p.strip()]
            for idx, p_name in enumerate(part_names):
                puesto = part_puestos[idx] if idx < len(part_puestos) else (part_puestos[0] if part_puestos else "Docente")
                part_split = p_name.split(' ', 1)
                persona, _ = _obtener_o_crear_docente(
                    request,
                    part_split[0],
                    part_split[1] if len(part_split) > 1 else '',
                    cargo_actual=puesto,
                )
                Participacion.objects.get_or_create(capacitacion=cap, persona=persona)

            # Costos
            costo_pub = Decimal(str(row[15] or 0))
            inv_hon = Decimal(str(row[16] or 0))
            inv_mat = Decimal(str(row[17] or 0))
            viat_alim = Decimal(str(row[18] or 0))
            gast_trans = Decimal(str(row[19] or 0))
            gast_aloj = Decimal(str(row[20] or 0))
            # Registrar gastos exige permiso de costos; la denegación revierte toda la importación.
            if any(monto > 0 for monto in (costo_pub, inv_hon, inv_mat, viat_alim, gast_trans, gast_aloj)) \
                    and not request.user.has_perm('costos.add_gastocapacitacion'):
                raise PermissionDenied

            if inv_hon > 0:
                GastoCapacitacion.objects.create(capacitacion=cap, rubro='Inscripción / Honorarios', monto_planificado=inv_hon, monto_ejecutado=inv_hon, estado='Ejecutado')
            if inv_mat > 0:
                GastoCapacitacion.objects.create(capacitacion=cap, rubro='Materiales y Didácticos', monto_planificado=inv_mat, monto_ejecutado=inv_mat, estado='Ejecutado')
            if viat_alim > 0:
                GastoCapacitacion.objects.create(capacitacion=cap, rubro='Alimentación / Coffee Break', monto_planificado=viat_alim, monto_ejecutado=viat_alim, estado='Ejecutado')
            if gast_trans > 0:
                GastoCapacitacion.objects.create(capacitacion=cap, rubro='Transporte / Pasajes', monto_planificado=gast_trans, monto_ejecutado=gast_trans, estado='Ejecutado')
            if gast_aloj > 0:
                GastoCapacitacion.objects.create(capacitacion=cap, rubro='Viáticos y Hospedaje', monto_planificado=gast_aloj, monto_ejecutado=gast_aloj, estado='Ejecutado')
            if costo_pub > 0:
                GastoCapacitacion.objects.create(capacitacion=cap, rubro='Otro', monto_planificado=costo_pub, monto_ejecutado=costo_pub, estado='Planificado')

            imported_count += 1

        return JsonResponse({
            'status': 'success',
            'imported_count': imported_count,
            'skipped_notes': skipped_notes,
            'message': f'Se importaron {imported_count} capacitaciones a PostgreSQL exitosamente ({skipped_notes} notas administrativas omitidas).'
        })
    except (PermissionDenied, Http404):
        raise
    except ValidationError as error:
        transaction.set_rollback(True)
        return JsonResponse({'status': 'error', 'message': mensaje_validacion(error)}, status=400)
    except (InvalidFileException, zipfile.BadZipFile, InvalidOperation, IndexError, KeyError, TypeError, ValueError):
        # Archivo dañado, columnas faltantes o celdas con valores no numéricos.
        transaction.set_rollback(True)
        logger.warning('Plantilla Excel PIF no válida (%s).', file.name, exc_info=True)
        return JsonResponse({
            'status': 'error',
            'message': 'El archivo no corresponde a la plantilla PIF o contiene valores no válidos.',
        }, status=400)
    except Exception:
        # Frontera de la API JSON: el cliente espera JSON, nunca la página HTML de error 500.
        transaction.set_rollback(True)
        logger.exception('Error inesperado al importar Excel PIF (%s).', file.name)
        return JsonResponse({
            'status': 'error',
            'message': 'No se pudo importar el archivo. El error quedó registrado; contacte al administrador.',
        }, status=500)


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def exportar_excel_pif(request):
    """Genera y descarga el archivo oficial Excel con 2 hojas: Registro (23 columnas) y Participantes Normalizados."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = openpyxl.Workbook()
    ws_reg = wb.active
    ws_reg.title = "Registro"

    headers_reg = [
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
        "Estado"
    ]
    ws_reg.append(headers_reg)

    # Sin permiso de montos, las 7 columnas de costos quedan vacías: se conserva el formato
    # de la plantilla (posiciones fijas que usa la importación) sin calcular ni enviar cifras.
    ver_montos = puede_ver_montos(request.user)
    caps = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'
    ).prefetch_related('facultades', 'participaciones__persona').all().order_by('-fecha_inicio')
    if ver_montos:
        caps = caps.prefetch_related('gastos')

    for c in caps:
        data = serialize_capacitacion_pif(c, incluir_montos=ver_montos)
        asist_nombres = "\n".join([a['nombre'] for a in data['asistentes']])
        asist_puestos = "\n".join([a['puesto'] for a in data['asistentes']])
        unidades_str = "\n".join(data['unidades'])

        row = [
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
            asist_nombres,
            asist_puestos,
            unidades_str,
            data['codigo_proyecto'],
            data['area_pif'],
            *(data.get(campo) for campo in CAMPOS_MONTOS_PIF),
            data['comentarios'],
            data['estado']
        ]
        ws_reg.append(row)

    for row in ws_reg.iter_rows(min_row=2, min_col=16, max_col=22):
        for cell in row:
            cell.number_format = USD_EXCEL_FORMAT

    # Segunda hoja: Participantes Normalizados
    ws_asist = wb.create_sheet(title="Participantes Normalizados")
    asist_headers = ["ID Capacitación", "Código Evento", "Evento", "Fecha", "Participante", "Puesto",
                     "Horas programadas", "Proyecto", "Área PIF", "Estado del curso",
                     "Horas completadas", "Horas acreditadas", "Estado de aprobación"]
    ws_asist.append(asist_headers)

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

    # Estilos del encabezado
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    for ws in [ws_reg, ws_asist]:
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")

    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="Reporte_Registro_Capacitaciones_UGB.xlsx"'
    wb.save(response)
    return response


@permission_required('capacitaciones.delete_capacitacion', raise_exception=True)
def eliminar_capacitacion_view(request, pk):
    """
    Eliminación de una capacitación desde la interfaz web (sin pasar por Django Admin).
    """

    cap = get_object_or_404(Capacitacion, pk=pk)
    codigo = cap.codigo
    nombre = cap.nombre

    if request.method == 'POST':
        if cap.participaciones.exists():
            messages.error(request, 'La capacitación conserva inscripciones y su historial.')
            return redirect('capacitaciones:detalle', pk=pk)
        from apps.core.views import registrar_log
        registrar_log(request, 'DELETE', 'capacitaciones', pk, {'codigo': codigo, 'nombre': nombre})

        try:
            cap.delete()
        except ProtectedError:
            messages.error(request, 'La capacitación conserva inscripciones y su historial.')
            return redirect('capacitaciones:detalle', pk=pk)
        messages.success(request, f"La capacitación '{codigo} — {nombre}' fue eliminada exitosamente del sistema.")
        return redirect('capacitaciones:lista')

    return redirect('capacitaciones:detalle', pk=pk)


@permission_required('capacitaciones.change_capacitacion', raise_exception=True)
def eliminar_participante_view(request, pk, part_id):
    """
    Elimina a un participante de una capacitación directamente desde la web.
    """

    if request.method == 'POST':
        with transaction.atomic():
            try:
                course = bloquear_capacitacion(pk)
            except Capacitacion.DoesNotExist as error:
                raise Http404 from error
            participacion = get_object_or_404(course.participaciones, pk=part_id)
            if participacion.puede_retirarse:
                participacion.estado_asistencia = 'Cancelado'
                participacion.save(update_fields=['estado_asistencia'])
                messages.success(request, 'Participante retirado. Su inscripción se conserva.')
            else:
                messages.error(request, 'La inscripción está retirada, es histórica o tiene una revisión de horas que debe conservarse.')
    return redirect('capacitaciones:detalle', pk=pk)


@permission_required('capacitaciones.change_capacitacion', raise_exception=True)
def eliminar_evidencia_view(request, pk, evidencia_id):
    """
    Elimina una evidencia documental de la capacitación desde la web.
    """

    evidencia = get_object_or_404(Evidencia, pk=evidencia_id, capacitacion_id=pk)
    nombre = evidencia.nombre_original

    if request.method == 'POST':
        if evidencia.archivo:
            try:
                evidencia.archivo.delete(save=False)
            except OSError:
                # Se elimina el registro igualmente; el archivo huérfano queda trazado en el log.
                logger.exception('No se pudo borrar el archivo de la evidencia %s.', evidencia.pk)
        evidencia.delete()
        messages.success(request, f"Evidencia digital '{nombre}' eliminada exitosamente.")
    return redirect('capacitaciones:detalle', pk=pk)
