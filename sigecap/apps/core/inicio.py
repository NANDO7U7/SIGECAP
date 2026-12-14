"""Inicio por tareas y página «Más»: cada opción aparece solo si su vista la autorizaría."""
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import render
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion, Participacion
from apps.capacitaciones.reglas import evidencias_pendientes

from .permissions import admin_panel_tabs, can_view_catalogs

MAX_PENDIENTES = 8


def _tarea(url, icono, titulo, color, detalle='', consulta=''):
    return {'url': reverse(url) + consulta, 'icono': icono, 'titulo': titulo, 'color': color, 'detalle': detalle}


def tareas_de_inicio(user):
    ve_cap, ve_per = (user.has_perm(p) for p in ('capacitaciones.view_capacitacion', 'personas.view_persona'))
    lista = 'capacitaciones:lista_clasica'
    tareas = []
    if user.has_perm('capacitaciones.add_capacitacion'):
        tareas.append(_tarea('capacitaciones:crear', 'add', 'Registrar capacitación', 'azul'))
    if ve_cap and user.has_perm('capacitaciones.add_participacion'):
        # Sin acceso a los docentes solo se registra la asistencia, con el código QR de la ficha.
        titulo = 'Inscribir docentes' if ve_per else 'Registrar asistencia'
        tareas.append(_tarea(lista, 'group_add', titulo, 'morado', consulta='?tarea=inscribir'))
    if ve_cap and user.has_perm('capacitaciones.add_evidencia'):
        tareas.append(_tarea(lista, 'upload', 'Subir evidencias', 'naranja', consulta='?tarea=evidencias'))
    edita = bool(tareas)
    if ve_cap and not edita:
        tareas.append(_tarea(lista, 'list', 'Ver capacitaciones', 'azul'))
    if ve_per and not edita:
        tareas.append(_tarea('personas:lista', 'group', 'Ver docentes', 'morado'))
    if ve_cap and not edita:
        tareas.append(_tarea('capacitaciones:calendario', 'calendar_month', 'Ver calendario', 'naranja'))
    if ve_cap:
        tareas.append(_tarea('capacitaciones:sistema_gestion', 'bar_chart', 'Sacar reporte', 'verde', 'Excel y PDF del PIF'))
    if user.has_perm('costos.view_gastocapacitacion') and not edita:
        tareas.append(_tarea('costos:dashboard', 'payments', 'Ver costos', 'rosa'))
    return tareas, edita


def pendientes(user):
    """Capacitaciones a las que les falta algo, con `falta` en palabras. Total y las más recientes."""
    inscritos = Participacion.objects.filter(capacitacion=OuterRef('pk')).exclude(estado_asistencia='Cancelado')
    sin_participantes = ~Q(estado='Cancelada') & ~Exists(inscritos)
    condicion = sin_participantes
    anotadas = Capacitacion.objects.annotate(sin_participantes=sin_participantes)
    if user.has_perm('capacitaciones.view_evidencia'):
        condicion |= evidencias_pendientes()
        anotadas = anotadas.annotate(sin_evidencias=evidencias_pendientes())
    consulta = anotadas.filter(condicion).order_by('-fecha_inicio', 'id')
    filas = list(consulta[:MAX_PENDIENTES])
    for fila in filas:
        partes = ['participantes'] * fila.sin_participantes + ['evidencias'] * getattr(fila, 'sin_evidencias', False)
        fila.falta = ' y '.join(partes)
    return filas, Capacitacion.objects.filter(condicion).count()


def inicio_view(request):
    tareas, edita = tareas_de_inicio(request.user)
    filas, total = pendientes(request.user) if request.user.has_perm('capacitaciones.view_capacitacion') else ([], None)
    return render(request, 'inicio.html', {
        'tareas': tareas, 'edita': edita, 'pendientes': filas, 'total_pendientes': total,
    })


def mas_view(request):
    user = request.user
    ver = user.has_perm
    ve_cap = ver('capacitaciones.view_capacitacion')
    opciones = [
        (ve_cap, _tarea('core:dashboard', 'dashboard', 'Dashboard', 'azul', 'Cifras y gráficos')),
        (ve_cap, _tarea('capacitaciones:lista', 'table_chart', 'PIF', 'morado', 'Plan Integral de Formación, Excel y PDF')),
        (ver('personas.view_matriculamatrizdocente'),
         _tarea('personas:matriz_docente', 'grid_view', 'Registrar docente', 'turquesa', 'Avance por competencia')),
        (ve_cap, _tarea('capacitaciones:calendario', 'calendar_month', 'Calendario', 'naranja', 'Qué hay cada día')),
        (ver('personas.view_persona'),
         _tarea('personas:portal_docente', 'person', 'Portal del docente', 'verde', 'Horas y constancias de cada uno')),
    ]
    pestanas = admin_panel_tabs(user)
    administracion = [
        (ver('costos.view_gastocapacitacion'),
         _tarea('costos:dashboard', 'payments', 'Costos', 'rosa', 'Presupuesto y gastos')),
        (can_view_catalogs(user),
         _tarea('catalogos:administracion', 'dataset', 'Listas del sistema', 'turquesa', 'Facultades, áreas, proyectos')),
        (pestanas['usuarios'], _tarea('core:panel_administracion', 'manage_accounts', 'Usuarios', 'morado',
                                      'Quién entra y qué puede hacer', '?tab=usuarios')),
        (pestanas['auditoria'], _tarea('core:panel_administracion', 'history', 'Historial', 'azul',
                                       'Quién cambió qué', '?tab=auditoria')),
        (any(pestanas.values()), _tarea('core:panel_administracion', 'settings', 'Panel de administración', 'naranja',
                                        'Editar listas y estados')),
    ]
    return render(request, 'mas.html', {
        'opciones': [t for permitida, t in opciones if permitida],
        'administracion': [t for permitida, t in administracion if permitida],
    })
