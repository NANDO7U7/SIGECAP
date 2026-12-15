import io
import json
import base64
import logging
from pathlib import Path
import qrcode
from datetime import MAXYEAR, MINYEAR, datetime, timedelta
from decimal import Decimal
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.forms import DecimalField
from django.db.models import Q, Avg, Count, Exists, F, OuterRef, Prefetch, Sum, ProtectedError
from django.db import IntegrityError, transaction
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from apps.catalogos.carga import nombre_normalizado
from apps.catalogos.codigos_proyecto import buscar_proyecto, crear_proyecto
from apps.core.consultas import contar
from apps.core.filtros import filtros_por_id
from apps.core.paginacion import paginar
from apps.core.permissions import (
    CAMPOS_MONTO_PROYECTO, catalog_get_or_create, pif_user_profile, proyectos_sin_montos, puede_editar_montos,
    puede_ver_montos, record_get_or_create, require_administrative_permission,
)
from django.http import Http404, JsonResponse, HttpResponse
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from apps.core.codigos import (
    previsualizar_codigo_capacitacion,
    siguiente_codigo_capacitacion,
    siguiente_codigo_persona,
)
from .forms import (
    CapacitacionForm,
    DuplicarCapacitacionForm,
    EvidenciaForm,
    primer_mensaje_error,
)
from . import horario
from .models import Capacitacion, Participacion, Evidencia, EncuestaSatisfaccion, bloquear_capacitacion
from .entrada_pif import (
    CAMPOS_MONTOS_ENTRADA_PIF, ConflictoEdicion, horas as horas_pif, leer_cuerpo, validar_entrada_pif,
)
from .reglas import (
    MENSAJE_DEPENDIENTES, MENSAJE_HISTORIAL, ConHistorial, DependientesSinPermiso, anotar_eliminable,
    comprobar_eliminacion, evidencias_pendientes, inscripciones_vigentes, validar_cambio_proyecto,
)
from .revision_horas import puede_revisar, puede_ver_historial
from apps.catalogos.models import Facultad, AreaFormacion, TipoModalidad, Proveedor, Proyecto
from apps.personas.formacion import comprobar_inscripcion
from apps.personas.models import Persona
from apps.costos.models import GastoCapacitacion
from apps.costos.totales import (
    DESCRIPCION_COSTO_PUBLICADO, editable_como_costo_publicado, es_copia_del_costo_publicado, total_invertido,
)

logger = logging.getLogger(__name__)

MENSAJE_ERROR_DATOS = 'Revise los datos ingresados: hay valores no válidos o duplicados.'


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
    modalidad_filtro = request.GET.get('modalidad', '')
    # Un id mal formado se ignora (lista sin ese filtro) en lugar de provocar un 500.
    ids, parametros = filtros_por_id(request, area=AreaFormacion, facultad=Facultad)
    area_filtro, facultad_filtro = ids['area'], ids['facultad']
    ver_evidencias = request.user.has_perm('capacitaciones.view_evidencia')
    solo_evidencias_pendientes = request.GET.get('evidencias_pendientes', '') if ver_evidencias else ''

    # Inscritos y evidencias van en la misma consulta (antes: un COUNT por fila en la plantilla),
    # como subconsultas que PostgreSQL evalúa solo para las filas de la página (apps/core/consultas.py).
    capacitaciones = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor'
    ).annotate(
        num_inscritos=contar(Participacion, 'capacitacion', ~Q(estado_asistencia='Cancelado')),
        num_evidencias=contar(Evidencia, 'capacitacion'),
    ).order_by('-fecha_inicio', 'id')
    # Desde el inicio se llega con una tarea: la misma lista, con las capacitaciones que le sirven.
    tarea = request.GET.get('tarea', '')
    if tarea == 'inscribir' and request.user.has_perm('capacitaciones.add_participacion'):
        capacitaciones = capacitaciones.exclude(estado='Cancelada')
    elif tarea == 'evidencias' and request.user.has_perm('capacitaciones.add_evidencia'):
        capacitaciones = capacitaciones.exclude(estado='Cancelada').filter(fecha_inicio__lte=timezone.localdate())
    else:
        tarea = ''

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
        # Sin distinct(): (capacitación, facultad) es única, así que el filtro no duplica filas,
        # y DISTINCT obligaría a calcular las subconsultas de todas las filas.
        capacitaciones = capacitaciones.filter(facultades__id=facultad_filtro)
    if solo_evidencias_pendientes == '1':
        capacitaciones = capacitaciones.filter(evidencias_pendientes())

    areas = AreaFormacion.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)

    # Conteo de capacitaciones con evidencias pendientes
    total_evidencias_pendientes = (
        Capacitacion.objects.filter(evidencias_pendientes()).count() if ver_evidencias else 0)

    pagina = paginar(request, capacitaciones, parametros=parametros)

    context = {
        'capacitaciones': pagina.object_list,
        'page_obj': pagina,
        'areas': areas,
        'facultades': facultades,
        'query': query,
        'estado_filtro': estado_filtro,
        'area_filtro': area_filtro,
        'modalidad_filtro': modalidad_filtro,
        'facultad_filtro': facultad_filtro,
        'solo_evidencias_pendientes': solo_evidencias_pendientes,
        'total_evidencias_pendientes': total_evidencias_pendientes,
        'tarea': tarea,
        'ancla': {'inscribir': '#participantes-panel', 'evidencias': '#evidencias'}.get(tarea, ''),
        'ver_evidencias': ver_evidencias,
        'columnas': 10 if ver_evidencias else 9,
    }
    return render(request, 'capacitaciones/lista.html', context)


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def calendario_view(request):
    """
    Calendario interactivo de capacitaciones con vista mensual y filtros por facultad y área.
    """
    ids, _ = filtros_por_id(request, area=AreaFormacion, facultad=Facultad)
    facultad_filtro, area_filtro = ids['facultad'], ids['area']
    estado_filtro = request.GET.get('estado', '')

    # Inscritos como subconsulta por fila (antes, cap.total_inscritos: una consulta por evento).
    # Las facultades no se leen en el bucle: no se precargan.
    capacitaciones = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad'
    ).annotate(
        inscritos=contar(Participacion, 'capacitacion', ~Q(estado_asistencia='Cancelado')),
    )

    if facultad_filtro:
        capacitaciones = capacitaciones.filter(facultades__id=facultad_filtro).distinct()
    if area_filtro:
        capacitaciones = capacitaciones.filter(area_formacion_id=area_filtro)
    if estado_filtro:
        capacitaciones = capacitaciones.filter(estado=estado_filtro)

    # Construir eventos JSON para FullCalendar
    eventos = []
    # Los mismos colores que las etiquetas del diseño sencillo.
    color_map = {
        'En Curso': '#0051d5',
        'Finalizada': '#0a6b45',
        'Planificada': '#6b2fb3',
        'Cancelada': '#ad1f5b',
    }

    total_capacitaciones = 0
    for cap in capacitaciones:
        total_capacitaciones += 1
        base = {
            'id': str(cap.id),
            'title': f"{cap.codigo}: {cap.nombre}",
            'url': f"/capacitaciones/{cap.id}/",
            'backgroundColor': color_map.get(cap.estado, '#00236f'),
            'borderColor': color_map.get(cap.estado, '#00236f'),
            'extendedProps': {
                'area': cap.area_formacion.nombre,
                'modalidad': f"{cap.tipo_modalidad.tipo} ({cap.tipo_modalidad.modalidad})",
                'estado': cap.estado,
                'horas': cap.horas_duracion,
                'lugar': cap.lugar_o_enlace or 'Campus Central',
                'inscritos': cap.inscritos,
                'codigo': cap.codigo,
                'nombre': cap.nombre,
                'inicio': cap.fecha_inicio.isoformat(),
                'fin': cap.fecha_fin.isoformat(),
                'horario': cap.horario_texto,
            }
        }
        fechas = cap.sesiones
        if not fechas:
            # Sin horario: un solo bloque de día completo. FullCalendar trata el fin como exclusivo.
            eventos.append({
                **base,
                'start': cap.fecha_inicio.strftime('%Y-%m-%d'),
                'end': (cap.fecha_fin + timedelta(days=1)).strftime('%Y-%m-%d'),
            })
            continue
        # Con horario: un evento por sesión, todos con el id de la capacitación.
        por_sesion = horario.horas_sesion(cap.horas_duracion, cap.horas_por_sesion)
        restantes = cap.horas_duracion
        for dia in fechas:
            horas_hoy = min(por_sesion, restantes)
            restantes -= horas_hoy
            inicio = datetime.combine(dia, cap.hora_inicio)
            eventos.append({
                **base,
                'groupId': str(cap.id),
                'start': inicio.strftime('%Y-%m-%dT%H:%M:%S'),
                'end': (inicio + timedelta(hours=horas_hoy)).strftime('%Y-%m-%dT%H:%M:%S'),
            })

    facultades = Facultad.objects.filter(activo=True)
    areas = AreaFormacion.objects.filter(activo=True)

    context = {
        'eventos_json': json.dumps(eventos),
        'eventos': eventos,  # para json_script, que escapa el texto dentro de <script>
        'facultades': facultades,
        'areas': areas,
        'facultad_filtro': facultad_filtro,
        'area_filtro': area_filtro,
        'estado_filtro': estado_filtro,
        'total_eventos': total_capacitaciones,
    }
    return render(request, 'capacitaciones/calendario.html', context)


def resumen_encuestas(encuestas):
    """Conteo, medias por criterio y promedio global en una sola consulta.

    `promedio` equivale a Capacitacion.promedio_satisfaccion (media de los puntaje_general,
    redondeada a un decimal; None sin encuestas): la suma entera de los cuatro criterios
    entre 4·n da el mismo valor sin cargar cada encuesta.
    """
    resumen = encuestas.aggregate(
        total=Count('pk'),
        claridad=Avg('claridad_facilitador'), dominio=Avg('dominio_tema'),
        utilidad=Avg('utilidad_practica'), materiales=Avg('materiales_recursos'),
        suma=Sum(F('claridad_facilitador') + F('dominio_tema') + F('utilidad_practica') + F('materiales_recursos')),
    )
    total = resumen['total']
    resumen['promedio'] = round(resumen['suma'] / (4 * total), 1) if total else None
    return resumen


MIN_LETRAS_BUSQUEDA_DOCENTE = 2
MAX_RESULTADOS_DOCENTE = 20


def buscar_personas_para_inscribir(capacitacion, texto):
    """Personas activas, aún no inscritas, que coinciden con cada palabra del texto.

    Cada palabra debe aparecer en nombres, apellidos, código o documento. Devuelve como mucho
    MAX_RESULTADOS_DOCENTE y si hay más, para pedir que se escriba más.
    """
    palabras = texto.split()
    if len(texto) < MIN_LETRAS_BUSQUEDA_DOCENTE or not palabras:
        return [], False
    consulta = (Persona.objects.filter(activo=True)
                .exclude(participaciones__capacitacion=capacitacion)
                .select_related('facultad'))
    for palabra in palabras[:6]:
        consulta = consulta.filter(
            Q(nombres__icontains=palabra) | Q(apellidos__icontains=palabra)
            | Q(codigo_empleado__icontains=palabra) | Q(documento_identidad__icontains=palabra)
        )
    encontradas = list(consulta.order_by('apellidos', 'nombres')[:MAX_RESULTADOS_DOCENTE + 1])
    return encontradas[:MAX_RESULTADOS_DOCENTE], len(encontradas) > MAX_RESULTADOS_DOCENTE


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
@permission_required('capacitaciones.add_participacion', raise_exception=True)
@permission_required('personas.view_persona', raise_exception=True)
def buscar_docentes(request, pk):
    """Solo la lista de resultados del buscador de docentes del panel de participantes."""
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    busqueda = request.GET.get('docente', '').strip()[:100]
    resultados, hay_mas = buscar_personas_para_inscribir(capacitacion, busqueda)
    return render(request, 'capacitaciones/_resultados_docentes.html', {
        'busqueda_docente': busqueda,
        'resultados_docentes': resultados,
        'hay_mas_docentes': hay_mas,
    })


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def detalle_capacitacion(request, pk):
    """
    Ficha de detalle integral de una capacitación: participantes, evidencias, finanzas, QR y encuestas.
    """
    capacitacion = get_object_or_404(
        anotar_eliminable(proyectos_sin_montos(
            Capacitacion.objects.select_related('area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'),
            request.user, 'proyecto__',
        ), request.user),
        pk=pk
    )
    participaciones = list(capacitacion.participaciones.select_related('persona', 'persona__facultad', 'revision_por'))
    facultades_participantes = sorted({
        part.persona.facultad.nombre if part.persona.facultad else 'Sin asignar'
        for part in participaciones
    })
    # Sin view_evidencia no se envían ni los nombres de los archivos.
    evidencias = (capacitacion.evidencias.all() if request.user.has_perm('capacitaciones.view_evidencia')
                  else capacitacion.evidencias.none())
    # Sin permiso de montos no se consultan los gastos.
    ver_montos = puede_ver_montos(request.user)
    gastos = capacitacion.gastos.all() if ver_montos else capacitacion.gastos.none()
    # El selector lleva el padrón: solo para quien puede inscribir y consultarlo. Registro de
    # asistencia inscribe escribiendo el código en el registro QR.
    puede_inscribir = request.user.has_perms(['capacitaciones.add_participacion', 'personas.view_persona'])
    # El padrón no se manda entero (puede tener cientos de personas): se busca por texto.
    # ?docente= sirve sin JavaScript; con JavaScript, buscar_docentes devuelve solo la lista.
    busqueda_docente = request.GET.get('docente', '').strip()[:100] if puede_inscribir else ''
    resultados_docentes, hay_mas_docentes = buscar_personas_para_inscribir(capacitacion, busqueda_docente)
    
    # Encuestas de Satisfacción
    # Los promedios son para todos; los comentarios individuales, solo con view_encuestasatisfaccion.
    encuestas = capacitacion.encuestas.select_related('participante')
    if not request.user.has_perm('capacitaciones.view_encuestasatisfaccion'):
        encuestas = encuestas.none()
    resumen = resumen_encuestas(capacitacion.encuestas.all())
    total_encuestas = resumen['total']

    avg_claridad = resumen['claridad'] or 0
    avg_dominio = resumen['dominio'] or 0
    avg_utilidad = resumen['utilidad'] or 0
    avg_materiales = resumen['materiales'] or 0

    promedio_global = resumen['promedio'] or 0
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
        'ya_empezo': capacitacion.fecha_inicio <= timezone.localdate(),
        'pendientes_horas': sum(part.estado_revision == 'pendiente' for part in participaciones),
        'participantes_acreditados': sum(bool(part.horas_reconocidas) for part in participaciones),
        'horas_acreditadas_curso': sum(part.horas_reconocidas for part in participaciones),
        'puede_revisar_horas': puede_revisar(request.user),
        'puede_ver_historial_horas': puede_ver_historial(request.user),
        'evidencias': evidencias,
        'gastos': gastos,
        'puede_ver_montos': ver_montos,
        'busqueda_docente': busqueda_docente,
        'resultados_docentes': resultados_docentes,
        'hay_mas_docentes': hay_mas_docentes,
        'puede_inscribir': puede_inscribir,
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


def _formulario_sin_montos(form, user):
    """Sin permiso de montos, el selector de proyecto no consulta su presupuesto."""
    if 'proyecto' in form.fields:
        form.fields['proyecto'].queryset = proyectos_sin_montos(form.fields['proyecto'].queryset, user)
    return form


def _contexto_formulario_capacitacion(form, accion, next_code, capacitacion=None):
    """Construye el contexto compartido de crear y editar capacitaciones."""
    facultades_raw = form['facultades'].value() or []
    context = {
        'form': form,
        'areas': form.fields['area_formacion'].queryset,
        'tipos_modalidad': form.fields['tipo_modalidad'].queryset,
        'proveedores': form.fields['proveedor'].queryset,
        'proyectos': form.fields['proyecto'].queryset,
        'facultades': form.fields['facultades'].queryset,
        'facultades_seleccionadas': list(facultades_raw),
        'next_code': next_code,
        'accion': accion,
    }
    if capacitacion is not None:
        context['capacitacion'] = capacitacion
    return context


def _procesar_formulario_capacitacion(request, form, mensaje_exito, contexto_log, al_guardar=None,
                                      antes_de_guardar=None):
    """Valida, guarda y reporta errores uniformemente en formularios de Capacitacion."""
    if not form.is_valid():
        messages.error(request, primer_mensaje_error(form))
        return None
    try:
        with transaction.atomic():
            if antes_de_guardar is not None:
                antes_de_guardar()
            cap = form.save()
            if al_guardar is not None:
                al_guardar(cap)
        messages.success(request, mensaje_exito.format(nombre=cap.nombre))
        return redirect('capacitaciones:detalle', pk=cap.id)
    except ValidationError as error:
        mensaje = mensaje_validacion(error)
        form.add_error(None, mensaje)
        messages.error(request, mensaje)
    except IntegrityError:
        logger.warning('Conflicto de integridad al %s.', contexto_log, exc_info=True)
        form.add_error(None, MENSAJE_ERROR_DATOS)
        messages.error(request, MENSAJE_ERROR_DATOS)
    return None


@permission_required('capacitaciones.add_capacitacion', raise_exception=True)
def crear_capacitacion(request):
    """
    Formulario de registro de una nueva capacitación.
    """
    form = _formulario_sin_montos(CapacitacionForm(
        initial={'horas_duracion': 20, 'cupo_maximo': 35, 'estado': 'Planificada'}
    ), request.user)
    if request.method == 'POST':
        form = _formulario_sin_montos(CapacitacionForm(request.POST), request.user)
        respuesta = _procesar_formulario_capacitacion(
            request,
            form,
            "Capacitación '{nombre}' registrada exitosamente.",
            f"crear capacitación (nombre={form.data.get('nombre')!r})",
        )
        if respuesta is not None:
            return respuesta

    # Sugerir siguiente código sin consumir el contador
    next_code = previsualizar_codigo_capacitacion()
    context = _contexto_formulario_capacitacion(form, 'Crear', next_code=next_code)
    return render(request, 'capacitaciones/crear_editar.html', context)


@permission_required('capacitaciones.change_capacitacion', raise_exception=True)
def editar_capacitacion(request, pk):
    """
    Formulario de edición de una capacitación existente.
    Permite modificar todos los campos generales, fechas, horas, cupo y facultades asociadas.
    """
    cap = get_object_or_404(
        proyectos_sin_montos(
            Capacitacion.objects.select_related('area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'),
            request.user, 'proyecto__',
        ),
        pk=pk,
    )
    form = _formulario_sin_montos(CapacitacionForm(instance=cap), request.user)
    if request.method == 'POST':
        form = _formulario_sin_montos(CapacitacionForm(request.POST, instance=cap), request.user)
        respuesta = _procesar_formulario_capacitacion(
            request,
            form,
            "Capacitación '{nombre}' actualizada exitosamente.",
            f'editar capacitación {cap.pk}',
            # Se compara con la fila bloqueada: `cap` ya lleva los cambios del formulario.
            antes_de_guardar=lambda: validar_cambio_proyecto(
                bloquear_capacitacion(cap.pk), cap.proyecto_id, request.user),
        )
        if respuesta is not None:
            return respuesta

    context = _contexto_formulario_capacitacion(
        form,
        'Editar',
        next_code=cap.codigo,
        capacitacion=cap,
    )
    return render(request, 'capacitaciones/crear_editar.html', context)


@permission_required('capacitaciones.add_capacitacion', raise_exception=True)
def duplicar_capacitacion(request, pk):
    """
    Duplica/Clona una capacitación existente para crear rápidamente una nueva edición en segundos.
    """
    original = get_object_or_404(Capacitacion, pk=pk)
    inicial = {'nombre': f'{original.nombre} (Edición {timezone.now().year})', 'horas_duracion': original.horas_duracion}
    if original.tiene_horario:
        # El horario de la original llega ya puesto; solo falta elegir la nueva fecha de inicio.
        inicial.update(hora_inicio=original.hora_inicio, frecuencia=original.frecuencia,
                       horas_por_sesion=original.horas_por_sesion)
    form = DuplicarCapacitacionForm(initial=inicial)

    if request.method == 'POST':
        replica = Capacitacion(
            descripcion=original.descripcion,
            area_formacion=original.area_formacion,
            tipo_modalidad=original.tipo_modalidad,
            proveedor=original.proveedor,
            proyecto_id=original.proyecto_id,  # sin cargar el proyecto (y su presupuesto)
            horas_duracion=original.horas_duracion,
            estado='Planificada',
            lugar_o_enlace=original.lugar_o_enlace,
            cupo_maximo=original.cupo_maximo,
            hora_inicio=original.hora_inicio,
            frecuencia=original.frecuencia,
            horas_por_sesion=original.horas_por_sesion,
        )
        form = DuplicarCapacitacionForm(request.POST, instance=replica)
        respuesta = _procesar_formulario_capacitacion(
            request,
            form,
            "¡Capacitación duplicada exitosamente! Se ha creado '{nombre}'.",
            f'duplicar capacitación {original.pk}',
            al_guardar=lambda nueva_cap: nueva_cap.facultades.set(original.facultades.all()),
        )
        if respuesta is not None:
            return respuesta

    # Sugerir nuevo código para la réplica sin consumir el contador
    nuevo_codigo = previsualizar_codigo_capacitacion()
    context = {
        'form': form,
        'original': original,
        'nuevo_codigo': nuevo_codigo,
        'facultades_original': original.facultades.order_by('nombre'),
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
            if not capacitacion.participaciones.filter(persona=persona).exists():
                try:
                    comprobar_inscripcion(persona, capacitacion)
                except ValidationError as error:
                    messages.error(request, mensaje_validacion(error))
                    return redirect('capacitaciones:asistencia_qr', pk=pk)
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
                persona = Persona.objects.filter(pk=persona_id).first()
                if persona is None:
                    raise ValidationError('No se pudo inscribir: la persona no existe.')
                if not capacitacion.participaciones.filter(persona=persona).exists():
                    comprobar_inscripcion(persona, capacitacion)
                _, created = Participacion.objects.get_or_create(
                    capacitacion=capacitacion,
                    persona=persona,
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


PUNTAJES_ENCUESTA = {valor for valor, _ in EncuestaSatisfaccion.PUNTAJES}


def puntaje_encuesta(datos, campo):
    """Puntaje entero entre las opciones del modelo (1 a 5); 5 si no viene (contrato existente)."""
    valor = int(datos.get(campo, 5))  # ValueError si no es entero
    if valor not in PUNTAJES_ENCUESTA:
        raise ValidationError('Las calificaciones deben estar entre 1 y 5.')
    return valor


@permission_required('capacitaciones.add_encuestasatisfaccion', raise_exception=True)
def responder_encuesta(request, pk):
    """
    Formulario de evaluación y encuesta de satisfacción institucional post-capacitación.
    """
    capacitacion = get_object_or_404(Capacitacion, pk=pk)
    docente_id = request.GET.get('docente') or request.POST.get('participante_id')
    # D14: encuesta anónima o de una inscripción vigente de esta capacitación; nada más.
    docente = None
    if docente_id:
        try:
            docente = Persona.objects.filter(
                pk=docente_id, participaciones__in=inscripciones_vigentes(capacitacion),
            ).first()
        except ValidationError:  # identificador mal formado
            docente = None
        if docente is None:
            messages.error(request, 'El participante indicado no pertenece a esta capacitación o su inscripción está cancelada.')
            return redirect('capacitaciones:detalle', pk=capacitacion.id)

    if request.method == 'POST':
        aspectos_pos = request.POST.get('aspectos_positivos', '')
        aspectos_mej = request.POST.get('aspectos_mejora', '')

        try:
            claridad = puntaje_encuesta(request.POST, 'claridad_facilitador')
            dominio = puntaje_encuesta(request.POST, 'dominio_tema')
            utilidad = puntaje_encuesta(request.POST, 'utilidad_practica')
            materiales = puntaje_encuesta(request.POST, 'materiales_recursos')
            with transaction.atomic():
                # La retirada bloquea la misma fila: no puede cancelarse entre comprobar y guardar.
                bloquear_capacitacion(capacitacion.pk)
                if docente and not inscripciones_vigentes(capacitacion).filter(persona=docente).exists():
                    raise ValidationError('La inscripción del participante está cancelada.')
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
            
            if docente and request.user.has_perm('personas.view_persona'):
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


# Rubro, estado y descripción de cada campo de monto del PIF (contrato existente).
RUBROS_PIF = (
    ('inv_honorarios', 'Inscripción / Honorarios', 'Ejecutado', None),
    ('inv_materiales', 'Materiales y Didácticos', 'Ejecutado', None),
    ('viaticos_alimentacion', 'Alimentación / Coffee Break', 'Ejecutado', None),
    ('gastos_transporte', 'Transporte / Pasajes', 'Ejecutado', None),
    ('gastos_alojamiento', 'Viáticos y Hospedaje', 'Ejecutado', None),
    ('costo_publicado', 'Otro', 'Planificado', DESCRIPCION_COSTO_PUBLICADO),
)


def campo_visible_pif(rubro):
    """Columna que la consola muestra para un rubro: el ejecutado; en «Otro», el planificado,
    que es el costo publicado."""
    return 'monto_planificado' if rubro == 'Otro' else 'monto_ejecutado'


def importes_visibles_pif(gastos):
    """Importe que muestra la consola por campo, en Decimal; los rubros repetidos se suman."""
    visibles = {}
    for campo, rubro, _, _ in RUBROS_PIF:
        columna = campo_visible_pif(rubro)
        visibles[campo] = sum((getattr(g, columna) for g in gastos if g.rubro == rubro), Decimal('0.00'))
    return visibles


def montos_capacitacion_pif(c):
    """Montos de una capacitación por rubro. Usa los gastos precargados (prefetch) si los hay.

    El total sigue la regla común de apps/costos/totales.py. `ejecutado_sin_campo`
    es la parte que no tiene campo en el formulario, para que el modal calcule el mismo total:
    certificación, alquiler y los «Otro» que son gastos reales.
    """
    gastos = list(c.gastos.all())
    visibles = importes_visibles_pif(gastos)
    rubros_con_campo = {rubro for _, rubro, _, _ in RUBROS_PIF}
    sin_campo = sum((g.monto_ejecutado for g in gastos if g.rubro not in rubros_con_campo
                     or (g.rubro == 'Otro' and not es_copia_del_costo_publicado(g))), Decimal('0.00'))
    return {
        **{campo: float(visibles[campo]) for campo in CAMPOS_MONTOS_ENTRADA_PIF},
        'ejecutado_sin_campo': float(sin_campo),
        'total_invertido': float(total_invertido(gastos)),
    }


def consulta_capacitaciones_pif(*, incluir_montos):
    """Consulta de la Consola PIF y del Excel, preparada para serialize_capacitacion_pif.

    Precarga todo lo que lee el serializador, así el número de consultas no depende del
    número de capacitaciones. Los gastos solo se cargan si se van a mostrar montos.
    """
    caps = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor', 'proyecto'
    ).prefetch_related(
        'facultades',
        Prefetch('participaciones', queryset=Participacion.objects.select_related('persona')),
    ).order_by('-fecha_inicio', 'id')
    if incluir_montos:
        caps = caps.prefetch_related('gastos')
    else:
        # El serializador solo lee el código del proyecto: su presupuesto no se consulta.
        caps = caps.defer(*(f'proyecto__{campo}' for campo in CAMPOS_MONTO_PROYECTO))
    return caps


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
    if c.tiene_horario:
        horario = c.horario_pif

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
        # Sin proyecto, cadena vacía: nunca un código de respaldo como IGA004 (D13-A).
        'codigo_proyecto': c.proyecto.codigo if c.proyecto else '',
        'area_pif': c.area_formacion.nombre if c.area_formacion else 'Especialidad',
        'estado': c.estado,
        'comentarios': comentarios
    }
    if incluir_montos:
        datos.update(montos_capacitacion_pif(c))
    return datos


ANIO_TODOS = 'todos'


def anio_consola_pif(request):
    """Año pedido en ?anio=: un entero, None para «Todos» o, si falta o no es válido, el actual."""
    valor = request.GET.get('anio', '').strip()
    if valor == ANIO_TODOS:
        return None
    try:
        anio = int(valor)
    except ValueError:
        return timezone.localdate().year
    return anio if MINYEAR <= anio <= MAXYEAR else timezone.localdate().year


def anio_exportacion_pif(request):
    """Año de ?anio= para exportar, o None (todo) si falta, es «todos» o no es válido.

    A diferencia de la consola (que por defecto muestra el año actual), la exportación sin
    anio conserva el comportamiento anterior: todo el histórico.
    """
    try:
        anio = int(request.GET.get('anio', '').strip())
    except ValueError:
        return None
    return anio if MINYEAR <= anio <= MAXYEAR else None


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def sistema_gestion_view(request):
    """
    Consola Integral UGB · PIF para la Gestión del Plan Integral de Formación Docente.
    Conectada a la base de datos PostgreSQL, calcula KPIs, y provee vistas de Registro,
    Directorio Docente y Control Presupuestario.
    """
    ver_montos = puede_ver_montos(request.user)
    anio = anio_consola_pif(request)
    caps = anotar_eliminable(consulta_capacitaciones_pif(incluir_montos=ver_montos), request.user)
    if anio is not None:
        # El filtro va en el servidor, antes de serializar: el navegador solo recibe ese año.
        # Django traduce __year a un rango de fechas, que aprovecha cap_fecha_inicio_idx.
        caps = caps.filter(fecha_inicio__year=anio)
    anios_disponibles = sorted(
        {fecha.year for fecha in Capacitacion.objects.dates('fecha_inicio', 'year')}
        | {timezone.localdate().year} | ({anio} if anio is not None else set()),
        reverse=True,
    )

    serialized_caps = [
        {**serialize_capacitacion_pif(c, incluir_montos=ver_montos), 'eliminable': c.eliminable} for c in caps]

    # Presupuesto aprobado por proyecto: también es un monto. Van los activos y los inactivos
    # que usan los eventos mostrados, con su presupuesto real (D13). Un presupuesto no
    # registrado (NULL) viaja como null: la consola lo distingue de un cero real.
    proyectos_dict = {}
    if ver_montos:
        codigos_eventos = {c['codigo_proyecto'] for c in serialized_caps}
        for p in Proyecto.objects.filter(Q(activo=True) | Q(codigo__in=codigos_eventos)):
            proyectos_dict[p.codigo] = {
                'nombre': p.nombre,
                'aprobado': None if p.presupuesto_asignado is None else float(p.presupuesto_asignado),
                'activo': p.activo,
            }

    areas = AreaFormacion.objects.filter(activo=True)
    facultades = Facultad.objects.filter(activo=True)
    tipos_modalidad = TipoModalidad.objects.filter(activo=True)
    proyectos = proyectos_sin_montos(Proyecto.objects.filter(activo=True), request.user)
    proveedores = Proveedor.objects.filter(activo=True)

    safe_caps_json = json.dumps(serialized_caps).replace('<', '\\u003c').replace('>', '\\u003e')
    safe_proy_json = json.dumps(proyectos_dict).replace('<', '\\u003c').replace('>', '\\u003e')

    context = {
        'capacitaciones_json': safe_caps_json,
        'current_user_profile': pif_user_profile(request.user),
        'proyectos_json': safe_proy_json,
        'total_eventos': len(serialized_caps),
        'anio_seleccionado': anio,
        'anios_disponibles': anios_disponibles,
        'anio_todos': ANIO_TODOS,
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
    username = data.get('username') or ''
    password = data.get('password') or ''
    if not isinstance(username, str) or not isinstance(password, str):
        return JsonResponse({'status': 'error', 'message': 'Solicitud no válida.'}, status=400)
    username = username.strip()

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


def resolver_area_pif(request, nombre):
    area = AreaFormacion.objects.filter(nombre__iexact=nombre).first()
    if area:
        return area
    code = f'PIF-{nombre[:3].upper()}'
    area, _ = catalog_get_or_create(request, AreaFormacion, codigo=code, defaults={'nombre': nombre})
    if nombre_normalizado(area.nombre) != nombre_normalizado(nombre):
        raise ValidationError(f'El código {code} ya corresponde a «{area.nombre}». Seleccione el nombre exacto del catálogo.')
    return area


def resolver_proyecto_pif(request, codigo, actual_id=None):
    """Proyecto de un código del PIF o del Excel; vacío = sin proyecto (D13-A).

    Un código desconocido se da de alta con el permiso de catálogo (403 sin él) y con el
    presupuesto «no registrado» (NULL): nunca con una cifra inventada ni con cero (D13-B).
    El presupuesto existente no se consulta ni se modifica. Los códigos se comparan sin
    distinguir mayúsculas y los nuevos se guardan en mayúsculas; `actual_id` es el proyecto
    que ya tiene el evento.
    """
    if not codigo:
        return None
    proyecto = buscar_proyecto(codigo, actual_id)
    if proyecto is None:
        require_administrative_permission(request.user, 'catalogos.add_proyecto')
        proyecto = crear_proyecto(codigo)
    return proyecto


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


def inscribir_persona(request, capacitacion, persona):
    """Inscripción desde la consola o el Excel; la que ya existe se deja igual."""
    if not persona.activo and not capacitacion.participaciones.filter(persona=persona).exists():
        comprobar_inscripcion(persona, capacitacion)
    return record_get_or_create(request, Participacion, capacitacion=capacitacion, persona=persona)


def _respuesta_invalida(error):
    transaction.set_rollback(True)
    estado = 409 if isinstance(error, ConflictoEdicion) else 400
    return JsonResponse({'status': 'error', 'message': mensaje_validacion(error)}, status=estado)


@require_http_methods(["POST"])
@transaction.atomic
def guardar_capacitacion_pif_api(request):
    """API para registrar o actualizar capacitaciones directamente en PostgreSQL con validación estricta de permisos.

    Orden: permisos (403), validación completa del payload (400) y solo después escrituras.
    Un error posterior revierte la transacción entera: nunca quedan escrituras parciales.
    """
    data = leer_cuerpo(request)
    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Solicitud no valida.'}, status=400)
    cap_id = data.get('id')
    if cap_id and not isinstance(cap_id, str):
        return JsonResponse({'status': 'error', 'message': 'Capacitación no válida.'}, status=400)
    permission = 'capacitaciones.change_capacitacion' if cap_id else 'capacitaciones.add_capacitacion'
    if not request.user.has_perm(permission):
        raise PermissionDenied
    # Los gastos solo se reescriben si el payload trae montos; hacerlo exige permisos de costos.
    if any(campo in data for campo in CAMPOS_MONTOS_ENTRADA_PIF) and not puede_editar_montos(request.user):
        raise PermissionDenied
    actuales = _montos_guardados_pif(cap_id) if cap_id and any(campo in data for campo in CAMPOS_MONTOS_ENTRADA_PIF) else None
    try:
        entrada = validar_entrada_pif(data, actuales)
    except ValidationError as error:
        return _respuesta_invalida(error)

    # An update must refer to an existing event; never fall back to creation.
    cap = None
    if cap_id:
        try:
            cap = bloquear_capacitacion(cap_id)
        except Capacitacion.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Capacitación no encontrada.'}, status=404)
        except (ValidationError, TypeError, ValueError):
            return JsonResponse({'status': 'error', 'message': 'Capacitación no válida.'}, status=400)

    try:
        cap = _guardar_capacitacion_pif(request, data, entrada, cap)
    except ValidationError as error:
        return _respuesta_invalida(error)
    datos = serialize_capacitacion_pif(cap, incluir_montos=puede_ver_montos(request.user))
    datos['eliminable'] = anotar_eliminable(
        Capacitacion.objects.filter(pk=cap.pk), request.user).values_list('eliminable', flat=True).get()
    return JsonResponse({'status': 'success', 'data': datos, 'message': f'Capacitación "{cap.nombre}" guardada exitosamente.'})


def _montos_guardados_pif(cap_id):
    """Importes que muestra la consola para la capacitación, leídos de la base (excepción de D4).

    La capacitación y sus gastos quedan bloqueados hasta el final de la transacción: los
    importes no pueden cambiar entre la comparación y la escritura. None si el ID no es válido
    o no existe: ese error se notifica después, al bloquear la capacitación para editarla.
    """
    try:
        cap = bloquear_capacitacion(cap_id)
    except (Capacitacion.DoesNotExist, ValidationError, TypeError, ValueError):
        return None
    return importes_visibles_pif(list(cap.gastos.select_for_update()))


def _guardar_gastos_pif(cap, montos):
    """Aplica los seis importes ya validados cambiando solo los rubros que difieren de lo guardado.

    - Importe igual al que muestra la consola: sus filas no se tocan, aunque haya varias.
    - Un único gasto: se actualiza el ejecutado en su fila; conserva planificado, comprobante y
      descripción.
    - Varios gastos, o uno cancelado: se rechaza y se corrige en Django Admin.
    - Estado: al registrar un ejecutado donde no había pasa a Ejecutado.
    - Los rubros sin campo en la consola nunca se tocan.
    - Cero solo quita el costo publicado: ningún otro gasto se borra ni se pone en cero
      desde la consola.
    - «Otro»: solo se cambia o se quita el registro del costo publicado
      (editable_como_costo_publicado). Si es un gasto real se rechaza.
    """
    gastos = list(cap.gastos.select_for_update())
    visibles = importes_visibles_pif(gastos)
    for campo, rubro, estado_gasto, descripcion in RUBROS_PIF:
        monto = montos[campo]
        if monto == visibles[campo]:
            continue
        filas = [g for g in gastos if g.rubro == rubro and (rubro != 'Otro' or g.monto_planificado)]
        if len(filas) > 1:
            raise ValidationError(f'El rubro «{rubro}» tiene varios gastos registrados: modifíquelos uno por uno '
                                  'en la administración de gastos. No se guardó ningún cambio.')
        if not filas:
            GastoCapacitacion.objects.create(
                capacitacion=cap, rubro=rubro, monto_planificado=monto, monto_ejecutado=monto,
                estado=estado_gasto, **({'descripcion': descripcion} if descripcion else {}),
            )
            continue
        gasto = filas[0]
        if gasto.estado == 'Cancelado':
            raise ValidationError(f'El gasto de «{rubro}» está cancelado: modifíquelo o reactívelo en la '
                                  'administración de gastos. No se guardó ningún cambio.')
        if rubro != 'Otro':
            if not monto:
                raise _gasto_no_removible(rubro)
            if not gasto.monto_ejecutado:
                gasto.estado = estado_gasto
            gasto.monto_ejecutado = monto
            gasto.save(update_fields=['monto_ejecutado', 'estado'])
            continue
        if not editable_como_costo_publicado(gasto):
            raise ValidationError('El costo publicado está registrado como un gasto real: modifíquelo en la '
                                  'administración de gastos. No se guardó ningún cambio.')
        if not monto:
            gasto.delete()  # cero = sin costo publicado
            continue
        if gasto.monto_ejecutado:
            gasto.monto_ejecutado = monto  # copia del costo publicado
        gasto.monto_planificado = monto
        gasto.save(update_fields=['monto_planificado', 'monto_ejecutado'])


def _gasto_no_removible(rubro):
    return ValidationError(f'El gasto de «{rubro}» está ejecutado o documentado: no se puede quitar desde la '
                           'consola. Elimínelo en la administración de gastos. No se guardó ningún cambio.')


def _guardar_capacitacion_pif(request, data, entrada, cap):
    """Escrituras de guardar_capacitacion_pif_api sobre una entrada ya validada."""
    proy = resolver_proyecto_pif(request, entrada.codigo_proyecto, cap.proyecto_id if cap else None)
    if cap is not None:
        validar_cambio_proyecto(cap, proy.pk if proy else None, request.user)

    tipo_mod = TipoModalidad.objects.filter(tipo__iexact=entrada.tipo, modalidad__iexact=entrada.modalidad).first()
    if not tipo_mod:
        tipo_mod, _ = catalog_get_or_create(request, TipoModalidad, tipo=entrada.tipo, modalidad=entrada.modalidad)

    area = resolver_area_pif(request, entrada.area)

    prov_nombre, contacto, localidad = entrada.proveedor, entrada.contacto, entrada.localidad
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

    horas = horas_pif(data, cap.horas_duracion if cap else 8)
    observaciones = f"{entrada.comentarios} | Horario: {entrada.horario}".strip(" |")

    if not cap:
        cap = Capacitacion(
            codigo=siguiente_codigo_capacitacion(entrada.fecha_inicio.year),
            nombre=entrada.nombre,
            tipo_modalidad=tipo_mod,
            area_formacion=area,
            proyecto=proy,
            proveedor=proveedor,
            fecha_inicio=entrada.fecha_inicio,
            fecha_fin=entrada.fecha_inicio,
            horas_duracion=horas,
            estado=entrada.estado or 'Finalizada',
            lugar_o_enlace=entrada.lugar if entrada.lugar is not None else 'Campus Central',
            observaciones=observaciones,
        )
        if cap.aplicar_horario_pif(entrada.horario):
            cap.observaciones = entrada.comentarios
        cap.save(force_insert=True)
    else:
        cap.nombre = entrada.nombre
        cap.tipo_modalidad = tipo_mod
        cap.area_formacion = area
        cap.proyecto = proy
        cap.proveedor = proveedor
        cap.fecha_inicio = entrada.fecha_inicio
        cap.fecha_fin = entrada.fecha_inicio
        cap.horas_duracion = horas
        cap.estado = entrada.estado or cap.estado
        if entrada.lugar is not None:
            cap.lugar_o_enlace = entrada.lugar
        cap.observaciones = observaciones
        if cap.aplicar_horario_pif(entrada.horario):
            cap.observaciones = entrada.comentarios
        cap.save()

    # Facultades
    fac_objs = []
    for u_nom in entrada.unidades:
        fac = Facultad.objects.filter(nombre__iexact=u_nom).first()
        if not fac:
            fac, _ = catalog_get_or_create(request, Facultad, codigo=u_nom[:4].upper(), defaults={'nombre': u_nom})
        fac_objs.append(fac)
    cap.facultades.set(fac_objs)

    # Asistentes
    for a in entrada.asistentes:
        if a.persona_id:
            persona = get_object_or_404(Persona, pk=a.persona_id)
            creada = False
        else:
            persona, creada = _obtener_o_crear_docente(
                request,
                a.nombres,
                a.apellidos,
                cargo_actual=a.puesto,
                facultad=fac_objs[0] if fac_objs else None,
                match_nombre_completo=a.nombre,
            )
        if not creada and a.puesto and persona.cargo_actual != a.puesto:
            if not request.user.has_perm('personas.change_persona'):
                raise PermissionDenied
            persona.cargo_actual = a.puesto
            persona.save(update_fields=['cargo_actual', 'updated_at'])

        # Inscribir a alguien nuevo exige add_participacion; una inscripción existente se deja igual.
        inscribir_persona(request, cap, persona)

    if entrada.montos is not None:
        _guardar_gastos_pif(cap, entrada.montos)
    # Sin montos en el payload, los gastos registrados se conservan intactos.
    return cap


def eliminar_capacitacion(request, pk):
    """Elimina una capacitación y lo que depende de ella, todo o nada.

    Bloquea la capacitación, exige el permiso de borrado de cada tipo de registro que caería
    en cascada y registra la bitácora solo tras borrar, en la misma transacción. Los archivos
    de evidencia se borran después del commit (apps/capacitaciones/archivos.py).
    Lanza Capacitacion.DoesNotExist, ConHistorial o DependientesSinPermiso.
    """
    from apps.core.views import registrar_log
    with transaction.atomic():
        cap = bloquear_capacitacion(pk)
        comprobar_eliminacion(request.user, cap)
        codigo, nombre = cap.codigo, cap.nombre
        try:
            cap.delete()
        except ProtectedError as error:  # una inscripción concurrente
            raise ConHistorial from error
        registrar_log(request, 'DELETE', 'capacitaciones', pk, {'codigo': codigo, 'nombre': nombre})
    return codigo, nombre


@require_http_methods(["POST", "DELETE"])
@permission_required('capacitaciones.delete_capacitacion', raise_exception=True)
def eliminar_capacitacion_pif_api(request, pk):
    """API para eliminar una capacitación de PostgreSQL."""
    try:
        _, nombre = eliminar_capacitacion(request, pk)
    except Capacitacion.DoesNotExist as error:
        raise Http404 from error
    except ConHistorial:
        return JsonResponse({'status': 'error', 'message': MENSAJE_HISTORIAL}, status=409)
    except DependientesSinPermiso:
        return JsonResponse({'status': 'error', 'message': MENSAJE_DEPENDIENTES}, status=403)
    return JsonResponse({'status': 'success', 'message': f'Capacitación "{nombre}" eliminada correctamente.'})


@require_http_methods(["POST"])
@permission_required('capacitaciones.add_capacitacion', raise_exception=True)
@transaction.atomic
def importar_excel_pif_api(request):
    """API para importar la plantilla Excel institucional del PIF (lógica en services/excel_pif.py)."""
    from .services.excel_pif import ArchivoExcelNoValido, importar_registro_pif

    archivo = request.FILES.get('excel_file')
    nombre_archivo = getattr(archivo, 'name', '')
    try:
        resultado = importar_registro_pif(request, archivo)
    except (PermissionDenied, Http404):
        raise
    except ArchivoExcelNoValido as error:
        # Mensaje neutro al cliente; la causa técnica (si la hay) solo queda en el log.
        transaction.set_rollback(True)
        logger.warning('Excel PIF rechazado (%r): %s', nombre_archivo, error.mensaje,
                       exc_info=error.__cause__ is not None)
        return JsonResponse({'status': 'error', 'message': error.mensaje}, status=400)
    except ValidationError as error:
        transaction.set_rollback(True)
        return JsonResponse({'status': 'error', 'message': mensaje_validacion(error)}, status=400)
    except Exception:
        # Frontera de la API JSON: el cliente espera JSON, nunca la página HTML de error 500.
        transaction.set_rollback(True)
        logger.exception('Error inesperado al importar Excel PIF (%r).', nombre_archivo)
        return JsonResponse({
            'status': 'error',
            'message': 'No se pudo importar el archivo. El error quedó registrado; contacte al administrador.',
        }, status=500)

    if resultado.importadas == 0:
        # Sin esto el usuario solo ve «Se importaron 0» y la pantalla vacía, sin saber por qué.
        transaction.set_rollback(True)
        return JsonResponse({
            'status': 'error',
            'message': 'El archivo no tiene ninguna capacitación que se pueda importar. '
                       'Revisa que la hoja se llame «Registro» y que cada fila tenga el tipo '
                       '(columna A) y el nombre del evento (columna F).',
        }, status=400)

    return JsonResponse({
        'status': 'success',
        'imported_count': resultado.importadas,
        'skipped_notes': resultado.notas_omitidas,
        'anios': list(resultado.anios),
        'advertencia': resultado.advertencia,
        'message': f'Se importaron {resultado.importadas} capacitaciones '
                   f'({resultado.notas_omitidas} notas administrativas omitidas).'
                   f'{" " if resultado.advertencia else ""}{resultado.advertencia}'
    })


@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def exportar_excel_pif(request):
    """Descarga el Excel oficial del PIF: hojas Registro (24 columnas) y Participantes Normalizados.

    ?anio=<año> exporta solo ese año (el que muestra la Consola PIF). Sin anio, con anio=todos
    o con un valor no válido exporta todo, como antes: nunca responde 500 por el parámetro.
    """
    from .services.excel_pif import construir_libro_pif

    anio = anio_exportacion_pif(request)
    libro = construir_libro_pif(request.user, anio=anio)
    sufijo = f'_{anio}' if anio is not None else ''
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="Reporte_Registro_Capacitaciones_UGB{sufijo}.xlsx"'
    libro.save(response)
    return response


@permission_required('capacitaciones.delete_capacitacion', raise_exception=True)
def eliminar_capacitacion_view(request, pk):
    """
    Eliminación de una capacitación desde la interfaz web (sin pasar por Django Admin).
    """

    get_object_or_404(Capacitacion, pk=pk)

    if request.method == 'POST':
        try:
            codigo, nombre = eliminar_capacitacion(request, pk)
        except Capacitacion.DoesNotExist as error:
            raise Http404 from error
        except ConHistorial:
            messages.error(request, MENSAJE_HISTORIAL)
            return redirect('capacitaciones:detalle', pk=pk)
        except DependientesSinPermiso:
            messages.error(request, MENSAJE_DEPENDIENTES)
            return redirect('capacitaciones:detalle', pk=pk)
        messages.success(request, f"La capacitación '{codigo} — {nombre}' fue eliminada exitosamente del sistema.")
        return redirect('capacitaciones:lista')

    return redirect('capacitaciones:detalle', pk=pk)


@permission_required('capacitaciones.change_capacitacion', raise_exception=True)
def eliminar_participante_view(request, pk, part_id):
    """
    Retira a un participante de una capacitación (estado Cancelado; la inscripción se conserva).

    Excepción institucional deliberada (decisión D7 de Fernando, Tarea 8b): basta con
    change_capacitacion; no se exige change_participacion.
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


@permission_required(
    ['capacitaciones.change_capacitacion', 'capacitaciones.delete_evidencia'], raise_exception=True,
)
def eliminar_evidencia_view(request, pk, evidencia_id):
    """
    Elimina una evidencia documental de la capacitación desde la web (decisión D6).

    El registro y la bitácora van en una transacción; el archivo se borra después del
    commit (apps/capacitaciones/archivos.py), así un fallo no lo pierde.
    """

    evidencia = get_object_or_404(Evidencia, pk=evidencia_id, capacitacion_id=pk)
    nombre = evidencia.nombre_original

    if request.method == 'POST':
        from apps.core.views import registrar_log
        with transaction.atomic():
            evidencia_id = evidencia.pk
            evidencia.delete()
            registrar_log(request, 'DELETE', 'evidencias', evidencia_id, {
                'capacitacion': str(pk), 'nombre_original': nombre, 'archivo': evidencia.archivo.name,
            })
        messages.success(request, f"Evidencia digital '{nombre}' eliminada exitosamente.")
    return redirect('capacitaciones:detalle', pk=pk)
