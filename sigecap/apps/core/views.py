import logging

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import permission_required, user_passes_test
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.db import DatabaseError, DataError, IntegrityError, transaction
from django.db.models import Count, Sum, Avg, ProtectedError, Case, When, Value, IntegerField, Q
from django.db.models.functions import ExtractMonth
from django.utils import timezone
from django.http import JsonResponse
from apps.capacitaciones.models import Capacitacion, Participacion, EncuestaSatisfaccion
from apps.capacitaciones.reglas import anotar_eliminable
from apps.personas.models import Persona
from apps.catalogos.codigos_proyecto import esperar_turno_de_alta, validar_codigo_nuevo
from apps.catalogos.facultades import validar_nombre_nuevo
from apps.catalogos.models import Facultad, AreaFormacion, TipoModalidad, Proyecto, Proveedor
from apps.costos.totales import total_invertido_institucional
from apps.core.models import AuditLog
from django.core.exceptions import PermissionDenied, ValidationError
from .montos import validar_monto
from . import roles_usuario
from .permissions import (
    CATALOG_MODELS, CATALOG_ACTIONS, admin_panel_tabs, proyectos_sin_montos, puede_editar_montos,
    puede_ver_montos, visible_catalog, require_administrative_permission,
    administrative_permission_required,
)

logger = logging.getLogger(__name__)

@permission_required('capacitaciones.view_capacitacion', raise_exception=True)
def dashboard_view(request):
    """Historical indicators and current-calendar-year trends from stored records."""
    ver_montos = puede_ver_montos(request.user)
    formaciones = Capacitacion.objects.filter(estado__in=['En Curso', 'Finalizada'])
    aprobaciones = Participacion.objects.filter(Participacion.acreditadas())
    encuestas = EncuestaSatisfaccion.objects.aggregate(
        total=Count('pk'), claridad=Avg('claridad_facilitador'),
        dominio=Avg('dominio_tema'), utilidad=Avg('utilidad_practica'),
        materiales=Avg('materiales_recursos'),
    )
    promedio = (
        sum(encuestas[key] for key in ('claridad', 'dominio', 'utilidad', 'materiales')) / 4
        if encuestas['total'] else None
    )

    # No joins to expenses/surveys: each event and participation is counted once.
    anio = timezone.localdate().year
    meses_formaciones = dict(
        formaciones.filter(fecha_inicio__year=anio).order_by()
        .annotate(mes=ExtractMonth('fecha_inicio')).values('mes')
        .annotate(total=Count('pk')).values_list('mes', 'total')
    )
    meses_participaciones = dict(
        Participacion.objects.filter(
            Q(estado_asistencia__in=['Asistió', 'Aprobó']) | Participacion.acreditadas(),
            capacitacion__estado__in=['En Curso', 'Finalizada'],
            capacitacion__fecha_inicio__year=anio,
        ).order_by().annotate(mes=ExtractMonth('capacitacion__fecha_inicio'))
        .values('mes').annotate(total=Count('pk')).values_list('mes', 'total')
    )
    trend_formaciones = [meses_formaciones.get(mes, 0) for mes in range(1, 13)]
    trend_participaciones = [meses_participaciones.get(mes, 0) for mes in range(1, 13)]
    areas = list(
        AreaFormacion.objects.annotate(num_capacitaciones=Count('capacitaciones'))
        .filter(num_capacitaciones__gt=0).order_by('nombre', 'pk')
        .values('nombre', 'num_capacitaciones')
    )
    # Barras del diseño sencillo: el alto o ancho de cada una es su parte del valor mayor.
    nombres_meses = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
                     'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
    tope_f, tope_p = max(trend_formaciones + [1]), max(trend_participaciones + [1])
    meses = [
        {'nombre': nombre, 'corto': nombre[:3], 'formaciones': f, 'participaciones': p,
         'alto_f': round(f * 100 / tope_f), 'alto_p': round(p * 100 / tope_p)}
        for nombre, f, p in zip(nombres_meses, trend_formaciones, trend_participaciones)
    ]
    tope_area = max([area['num_capacitaciones'] for area in areas] + [1])
    areas_barras = sorted(
        ({'nombre': area['nombre'], 'total': area['num_capacitaciones'],
          'ancho': round(area['num_capacitaciones'] * 100 / tope_area)} for area in areas),
        key=lambda area: (-area['total'], area['nombre']),
    )
    context = {
        'meses': meses,
        'areas_barras': areas_barras,
        'total_personal': Persona.objects.filter(tipo_personal__in=['Docente', 'Ambos']).count(),
        'total_capacitaciones': Capacitacion.objects.count(),
        'total_participantes': Participacion.objects.count(),
        'total_aprobados': aprobaciones.count(),
        'total_docentes': Persona.objects.filter(
            Participacion.acreditadas('participaciones__'),
            tipo_personal__in=['Docente', 'Ambos'],
        ).distinct().count(),
        'total_horas': formaciones.aggregate(total=Sum('horas_duracion'))['total'] or 0,
        'total_horas_completadas': Participacion.objects.aggregate(total=Sum('horas_completadas'))['total'] or 0,
        'total_horas_acreditadas': aprobaciones.aggregate(total=Sum('horas_acreditadas'))['total'] or 0,
        # Sin permiso de montos la cifra no se calcula ni llega a la plantilla.
        'puede_ver_montos': ver_montos,
        # Misma regla que la Consola PIF (apps/costos/totales.py).
        'presupuesto_ejecutado': total_invertido_institucional() if ver_montos else None,
        'satisfaccion_promedio': round(promedio, 1) if promedio is not None else None,
        'pct_satisfaccion': round(promedio / 5 * 100, 1) if promedio is not None else None,
        'total_encuestas': encuestas['total'],
        'capacitaciones_recientes': Capacitacion.objects.select_related(
            'area_formacion', 'tipo_modalidad', 'proveedor',
        ).annotate(prioridad=Case(
            When(estado='En Curso', then=Value(0)), default=Value(1),
            output_field=IntegerField(),
        )).order_by('prioridad', '-fecha_inicio', '-created_at', 'pk')[:6],
        'area_labels': [area['nombre'] for area in areas],
        'area_values': [area['num_capacitaciones'] for area in areas],
        'trend_year': anio,
        'trend_labels': ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
                         'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic'],
        'trend_formaciones': trend_formaciones,
        'trend_participaciones': trend_participaciones,
        'has_trend_data': any(trend_formaciones) or any(trend_participaciones),
    }
    return render(request, 'dashboard.html', context)

def registrar_log(request, accion, tabla, registro_id, detalles=None):
    """Registra eventos en la bitácora de auditoría inmutable.

    Un fallo de la bitácora no bloquea la operación auditada, pero se registra con su
    traza. El savepoint evita dejar abortada una transacción externa en PostgreSQL.
    """
    ip = request.META.get('HTTP_X_FORWARDED_FOR', request.META.get('REMOTE_ADDR', '127.0.0.1'))
    if ip and ',' in ip:
        ip = ip.split(',')[0].strip()
    try:
        with transaction.atomic():
            AuditLog.objects.create(
                usuario=request.user if request.user.is_authenticated else None,
                tabla_afectada=tabla,
                registro_id=str(registro_id),
                accion=accion,
                detalles=detalles or {},
                ip_origen=ip[:45] if ip else '127.0.0.1',
                user_agent=request.META.get('HTTP_USER_AGENT', '')[:250]
            )
    except DatabaseError:
        logger.exception('No se pudo registrar en bitácora %s sobre %s/%s.', accion, tabla, registro_id)


def panel_administracion_view(request):
    """
    Centro Integral de Administración Web de SIGECAP:
    Permite gestionar catálogos maestros, usuarios, roles, capacitaciones
    y bitácora de auditoría sin necesidad de acceder al panel externo de Django Admin.
    """
    allowed_tabs = admin_panel_tabs(request.user)
    tab_activa = request.GET.get('tab') or next((tab for tab, allowed in allowed_tabs.items() if allowed), None)
    if not allowed_tabs.get(tab_activa):
        raise PermissionDenied
    subtab = request.GET.get('subtab', 'facultades')

    facultades = visible_catalog(request.user, Facultad).order_by('codigo')
    areas = visible_catalog(request.user, AreaFormacion).order_by('codigo')
    tipos_modalidad = visible_catalog(request.user, TipoModalidad).order_by('tipo', 'modalidad')
    proveedores = visible_catalog(request.user, Proveedor).order_by('nombre')
    # Sin permiso de montos el presupuesto del proyecto no se consulta ni llega a la plantilla.
    proyectos = proyectos_sin_montos(visible_catalog(request.user, Proyecto), request.user).order_by('codigo')
    usuarios = list((User.objects.all() if allowed_tabs['usuarios'] else User.objects.none())
                    .prefetch_related('groups').order_by('-is_superuser', 'username'))
    for usuario in usuarios:
        usuario.rol_web = roles_usuario.rol_de(usuario)
        usuario.rol_texto, usuario.rol_color = roles_usuario.ETIQUETAS[usuario.rol_web]
    capacitaciones = Capacitacion.objects.select_related(
        'area_formacion', 'tipo_modalidad', 'proveedor'
    ).annotate(num_inscritos=Count('participaciones')).order_by('-fecha_inicio')
    capacitaciones = anotar_eliminable(capacitaciones, request.user)
    if not allowed_tabs['capacitaciones']:
        capacitaciones = capacitaciones.none()
    auditorias = (AuditLog.objects.all() if allowed_tabs['auditoria'] else AuditLog.objects.none()).select_related('usuario').order_by('-fecha_hora')[:100]

    context = {
        'tab_activa': tab_activa,
        'allowed_tabs': allowed_tabs,
        'subtab': subtab,
        'facultades': facultades,
        'areas': areas,
        'tipos_modalidad': tipos_modalidad,
        'proveedores': proveedores,
        'proyectos': proyectos,
        'usuarios': usuarios,
        'opciones_rol': roles_usuario.opciones(),
        'capacitaciones': capacitaciones,
        'auditorias': auditorias,
        'puede_ver_montos': puede_ver_montos(request.user),
        'puede_editar_montos': puede_editar_montos(request.user),
        'total_facultades': facultades.count(),
        'total_areas': areas.count(),
        'total_modalidades': tipos_modalidad.count(),
        'total_proveedores': proveedores.count(),
        'total_proyectos': proyectos.count(),
        'total_usuarios': len(usuarios),
        'total_capacitaciones': capacitaciones.count(),
    }
    return render(request, 'administracion/panel.html', context)


def eliminar_con_bitacora(request, obj, tabla, detalles):
    """Borra y registra la bitácora en la misma transacción, solo si el borrado tuvo éxito.

    Un ProtectedError u otro fallo revierte la transacción: no queda un DELETE falso.
    """
    registro_id = obj.pk
    with transaction.atomic():
        obj.delete()
        registrar_log(request, 'DELETE', tabla, registro_id, detalles)


def presupuesto_proyecto(request, proyecto=None):
    """Presupuesto enviado al crear o editar (`proyecto`) un proyecto; None si no viene o está
    vacío, que significa «no registrado» (NULL) y no cero (D13-B).

    Es un monto: modificarlo exige permiso de escritura de costos (puede_editar_montos),
    además del permiso del catálogo. Un valor no válido lanza ValidationError.
    """
    valor = request.POST.get('presupuesto_asignado', '').strip()
    if not valor:
        return None
    if not puede_editar_montos(request.user):
        raise PermissionDenied
    return validar_monto(valor, etiqueta='El presupuesto asignado',
                         actual=proyecto.presupuesto_asignado if proyecto else None)


def catalogo_crud_view(request, modelo, accion):
    """
    CRUD completo para los 5 catálogos maestros desde la interfaz web.
    """
    model_name = CATALOG_MODELS.get(modelo)
    operation = CATALOG_ACTIONS.get(accion)
    if not model_name or not operation:
        raise PermissionDenied
    require_administrative_permission(request.user, f'catalogos.{operation}_{model_name}')
    if request.method != 'POST':
        return redirect('core:panel_administracion')

    tab_redirect = f"tab=catalogos&subtab={modelo}s"

    try:
        # 1. FACULTADES
        if modelo == 'facultad':
            if accion == 'crear':
                codigo = request.POST.get('codigo', '').strip()
                nombre = request.POST.get('nombre', '').strip()
                descripcion = request.POST.get('descripcion', '').strip()
                if codigo and nombre:
                    with transaction.atomic():
                        validar_nombre_nuevo(nombre)
                        obj = Facultad.objects.create(codigo=codigo, nombre=nombre, descripcion=descripcion)
                    registrar_log(request, 'INSERT', 'facultades', obj.id, {'codigo': codigo, 'nombre': nombre})
                    messages.success(request, f"Facultad '{nombre}' creada exitosamente.")
            elif accion == 'editar':
                obj_id = request.POST.get('id')
                with transaction.atomic():
                    esperar_turno_de_alta()  # se compara con el nombre vigente, no con uno leído antes
                    obj = get_object_or_404(Facultad, pk=obj_id)
                    nombre = request.POST.get('nombre', obj.nombre).strip()
                    if nombre != obj.nombre:  # una repetida anterior se puede seguir editando
                        validar_nombre_nuevo(nombre, obj.pk)
                    obj.codigo = request.POST.get('codigo', obj.codigo).strip()
                    obj.nombre = nombre
                    obj.descripcion = request.POST.get('descripcion', '').strip()
                    obj.activo = request.POST.get('activo') == 'on'
                    obj.save()
                registrar_log(request, 'UPDATE', 'facultades', obj.id, {'codigo': obj.codigo, 'nombre': obj.nombre})
                messages.success(request, f"Facultad '{obj.nombre}' actualizada correctamente.")
            elif accion == 'eliminar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(Facultad, pk=obj_id)
                nom = obj.nombre
                eliminar_con_bitacora(request, obj, 'facultades', {'codigo': obj.codigo, 'nombre': nom})
                messages.success(request, f"Facultad '{nom}' eliminada exitosamente.")

        # 2. ÁREAS FORMATIVAS
        elif modelo == 'area':
            tab_redirect = "tab=catalogos&subtab=areas"
            if accion == 'crear':
                codigo = request.POST.get('codigo', '').strip()
                nombre = request.POST.get('nombre', '').strip()
                descripcion = request.POST.get('descripcion', '').strip()
                if codigo and nombre:
                    obj = AreaFormacion.objects.create(codigo=codigo, nombre=nombre, descripcion=descripcion)
                    registrar_log(request, 'INSERT', 'areas_formacion', obj.id, {'codigo': codigo, 'nombre': nombre})
                    messages.success(request, f"Área de Formación '{nombre}' creada exitosamente.")
            elif accion == 'editar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(AreaFormacion, pk=obj_id)
                obj.codigo = request.POST.get('codigo', obj.codigo).strip()
                obj.nombre = request.POST.get('nombre', obj.nombre).strip()
                obj.descripcion = request.POST.get('descripcion', '').strip()
                obj.activo = request.POST.get('activo') == 'on'
                obj.save()
                registrar_log(request, 'UPDATE', 'areas_formacion', obj.id, {'codigo': obj.codigo, 'nombre': obj.nombre})
                messages.success(request, f"Área '{obj.nombre}' actualizada correctamente.")
            elif accion == 'eliminar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(AreaFormacion, pk=obj_id)
                nom = obj.nombre
                eliminar_con_bitacora(request, obj, 'areas_formacion', {'codigo': obj.codigo, 'nombre': nom})
                messages.success(request, f"Área '{nom}' eliminada exitosamente.")

        # 3. TIPOS Y MODALIDADES
        elif modelo == 'tipo_modalidad':
            tab_redirect = "tab=catalogos&subtab=modalidades"
            if accion == 'crear':
                tipo = request.POST.get('tipo', '').strip()
                modalidad = request.POST.get('modalidad', '').strip()
                descripcion = request.POST.get('descripcion', '').strip()
                if tipo and modalidad:
                    obj = TipoModalidad.objects.create(tipo=tipo, modalidad=modalidad, descripcion=descripcion)
                    registrar_log(request, 'INSERT', 'tipos_modalidad', obj.id, {'tipo': tipo, 'modalidad': modalidad})
                    messages.success(request, f"Tipo/Modalidad '{tipo} ({modalidad})' registrado exitosamente.")
            elif accion == 'editar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(TipoModalidad, pk=obj_id)
                obj.tipo = request.POST.get('tipo', obj.tipo).strip()
                obj.modalidad = request.POST.get('modalidad', obj.modalidad).strip()
                obj.descripcion = request.POST.get('descripcion', '').strip()
                obj.activo = request.POST.get('activo') == 'on'
                obj.save()
                registrar_log(request, 'UPDATE', 'tipos_modalidad', obj.id, {'tipo': obj.tipo, 'modalidad': obj.modalidad})
                messages.success(request, f"Registro '{obj.tipo} ({obj.modalidad})' actualizado.")
            elif accion == 'eliminar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(TipoModalidad, pk=obj_id)
                nom = f"{obj.tipo} ({obj.modalidad})"
                eliminar_con_bitacora(request, obj, 'tipos_modalidad', {'nombre': nom})
                messages.success(request, f"Tipo/Modalidad '{nom}' eliminado exitosamente.")

        # 4. PROVEEDORES
        elif modelo == 'proveedor':
            tab_redirect = "tab=catalogos&subtab=proveedores"
            if accion == 'crear':
                nombre = request.POST.get('nombre', '').strip()
                tipo = request.POST.get('tipo', 'Externo')
                codigo = request.POST.get('codigo', '').strip() or None
                pais = request.POST.get('pais', 'Local').strip()
                contacto_nombre = request.POST.get('contacto_nombre', '').strip()
                contacto_email = request.POST.get('contacto_email', '').strip()
                contacto_telefono = request.POST.get('contacto_telefono', '').strip()
                if nombre:
                    obj = Proveedor.objects.create(
                        nombre=nombre, tipo=tipo, codigo=codigo, pais=pais,
                        contacto_nombre=contacto_nombre, contacto_email=contacto_email,
                        contacto_telefono=contacto_telefono
                    )
                    registrar_log(request, 'INSERT', 'proveedores', obj.id, {'nombre': nombre})
                    messages.success(request, f"Proveedor '{nombre}' registrado exitosamente.")
            elif accion == 'editar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(Proveedor, pk=obj_id)
                obj.nombre = request.POST.get('nombre', obj.nombre).strip()
                obj.tipo = request.POST.get('tipo', obj.tipo)
                obj.pais = request.POST.get('pais', obj.pais).strip()
                obj.contacto_nombre = request.POST.get('contacto_nombre', '').strip()
                obj.contacto_email = request.POST.get('contacto_email', '').strip()
                obj.contacto_telefono = request.POST.get('contacto_telefono', '').strip()
                obj.activo = request.POST.get('activo') == 'on'
                obj.save()
                registrar_log(request, 'UPDATE', 'proveedores', obj.id, {'nombre': obj.nombre})
                messages.success(request, f"Proveedor '{obj.nombre}' actualizado.")
            elif accion == 'eliminar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(Proveedor, pk=obj_id)
                nom = obj.nombre
                eliminar_con_bitacora(request, obj, 'proveedores', {'nombre': nom})
                messages.success(request, f"Proveedor '{nom}' eliminado exitosamente.")

        # 5. PROYECTOS / FONDOS
        elif modelo == 'proyecto':
            tab_redirect = "tab=catalogos&subtab=proyectos"
            if accion == 'crear':
                codigo = request.POST.get('codigo', '').strip()
                nombre = request.POST.get('nombre', '').strip()
                fuente = request.POST.get('fuente_financiamiento', '').strip()
                presupuesto = presupuesto_proyecto(request)
                if codigo and nombre:
                    with transaction.atomic():
                        validar_codigo_nuevo(codigo)
                        obj = Proyecto.objects.create(
                            codigo=codigo, nombre=nombre, fuente_financiamiento=fuente,
                            presupuesto_asignado=presupuesto
                        )
                    registrar_log(request, 'INSERT', 'proyectos', obj.id, {'codigo': codigo, 'nombre': nombre})
                    messages.success(request, f"Proyecto/Fondo '{nombre}' creado exitosamente.")
            elif accion == 'editar':
                obj_id = request.POST.get('id')
                # Bloqueado hasta guardar: el presupuesto histórico no cambia entre comparar y escribir.
                with transaction.atomic():
                    esperar_turno_de_alta()  # antes que la fila del proyecto
                    # Sin permiso de montos el presupuesto queda diferido: ni se lee ni se reescribe.
                    obj = get_object_or_404(proyectos_sin_montos(Proyecto.objects.select_for_update(), request.user), pk=obj_id)
                    codigo = request.POST.get('codigo', obj.codigo).strip()
                    if codigo != obj.codigo:
                        validar_codigo_nuevo(codigo, obj.pk)
                    obj.codigo = codigo
                    obj.nombre = request.POST.get('nombre', obj.nombre).strip()
                    obj.fuente_financiamiento = request.POST.get('fuente_financiamiento', '').strip()
                    presupuesto = presupuesto_proyecto(request, obj)
                    # Vaciar el campo es «no registrado», solo para quien puede editar montos; si el
                    # campo no viene, el presupuesto guardado se conserva.
                    if 'presupuesto_asignado' in request.POST and puede_editar_montos(request.user):
                        obj.presupuesto_asignado = presupuesto
                    obj.activo = request.POST.get('activo') == 'on'
                    obj.save()
                    registrar_log(request, 'UPDATE', 'proyectos', obj.id, {'codigo': obj.codigo, 'nombre': obj.nombre})
                    messages.success(request, f"Proyecto '{obj.nombre}' actualizado.")
            elif accion == 'eliminar':
                obj_id = request.POST.get('id')
                obj = get_object_or_404(proyectos_sin_montos(Proyecto.objects.all(), request.user), pk=obj_id)
                nom = obj.nombre
                eliminar_con_bitacora(request, obj, 'proyectos', {'nombre': nom})
                messages.success(request, f"Proyecto '{nom}' eliminado exitosamente.")

    except ProtectedError:
        messages.error(request, "No se puede eliminar este registro porque está vinculado a cursos o registros activos.")
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    except (IntegrityError, DataError):
        # Código o nombre duplicado, o valor demasiado largo para la columna.
        logger.warning('Operación de catálogo %s/%s rechazada por la base de datos.', modelo, accion, exc_info=True)
        messages.error(request, "No se pudo guardar: el código o nombre ya existe, o algún valor no es válido.")

    return redirect(f"{redirect('core:panel_administracion').url}?{tab_redirect}")


@user_passes_test(lambda user: user.is_active and user.is_superuser)
def usuario_crud_view(request, accion):
    """
    CRUD completo de usuarios y asignación de roles desde la web.
    """
    if request.method != 'POST':
        return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

    try:
        if accion == 'crear':
            username = request.POST.get('username', '').strip().lower()
            password = request.POST.get('password', '')
            first_name = request.POST.get('first_name', '').strip()
            last_name = request.POST.get('last_name', '').strip()
            email = request.POST.get('email', '').strip()
            rol = request.POST.get('rol', '')

            if not username or not password:
                messages.error(request, "El nombre de usuario y la contraseña son obligatorios.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

            if User.objects.filter(username=username).exists():
                messages.error(request, f"El usuario '{username}' ya existe.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

            if rol not in roles_usuario.ROLES:
                messages.error(request, "Elige un rol para el usuario.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

            validate_password(password, User(username=username, first_name=first_name, last_name=last_name, email=email))

            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    password=password,
                    first_name=first_name,
                    last_name=last_name,
                    email=email,
                )
                # Sin los grupos el usuario entra pero no ve nada.
                roles_usuario.aplicar_rol(user, rol)
            registrar_log(request, 'INSERT', 'auth_user', user.id, {'username': username, 'rol': rol})
            messages.success(request, f"Usuario '{username}' creado exitosamente con rol {rol}.")

        elif accion == 'editar':
            user_id = request.POST.get('user_id')
            user = get_object_or_404(User, pk=user_id)
            user.first_name = request.POST.get('first_name', user.first_name).strip()
            user.last_name = request.POST.get('last_name', user.last_name).strip()
            user.email = request.POST.get('email', user.email).strip()
            user.is_active = (request.POST.get('is_active') == 'on')

            rol = request.POST.get('rol', '')
            if rol and rol not in roles_usuario.ROLES:
                messages.error(request, "Ese rol no existe.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")
            if rol and user.pk == request.user.pk and rol != 'ADMIN':
                messages.error(request, "No puedes quitarte tu propio rol de superusuario.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

            # El formulario llega con el rol actual ya elegido. Volver a aplicarlo recalcularía is_staff
            # y quitaría grupos de rol que se combinan (p. ej. Consulta financiera de un Coordinador),
            # así que solo se aplica cuando cambia. Vacío también conserva el rol actual.
            # `rol_original` es el rol que tenía al abrir el formulario: si no se tocó el selector, no
            # se cambia aunque otro lo haya cambiado mientras tanto (si no, se restauraría el viejo).
            # Si se tocó y el rol ya no es el de entonces, no se guarda nada: hay que volver a abrirlo.
            rol_actual = roles_usuario.rol_de(user)
            rol_original = request.POST.get('rol_original')
            if rol_original is not None and rol and rol != rol_original and rol_original != rol_actual:
                messages.error(request, f"El rol de '{user.username}' cambió mientras lo editabas. "
                                        "Vuelve a abrirlo para ver el actual.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")
            if rol == rol_actual or (rol_original is not None and rol == rol_original):
                rol = ''

            with transaction.atomic():
                user.save()
                if rol:
                    roles_usuario.aplicar_rol(user, rol)
            registrar_log(request, 'UPDATE', 'auth_user', user.id, {'username': user.username, 'rol': rol})
            messages.success(request, f"Usuario '{user.username}' actualizado correctamente.")

        elif accion == 'password':
            user_id = request.POST.get('user_id')
            nueva_pass = request.POST.get('nueva_password', '')
            if not nueva_pass:
                messages.error(request, "La nueva contraseña no puede estar vacía.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

            user = get_object_or_404(User, pk=user_id)
            validate_password(nueva_pass, user)
            user.set_password(nueva_pass)
            user.save()
            registrar_log(request, 'UPDATE', 'auth_user', user.id, {'accion': 'reset_password'})
            messages.success(request, f"Contraseña actualizada para el usuario '{user.username}'.")

        elif accion == 'eliminar':
            user_id = request.POST.get('user_id')
            user = get_object_or_404(User, pk=user_id)

            if request.user.is_authenticated and request.user.id == user.id:
                messages.error(request, "No puedes eliminar tu propio usuario activo en sesión.")
                return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")

            uname = user.username
            eliminar_con_bitacora(request, user, 'auth_user', {'username': uname})
            messages.success(request, f"Usuario '{uname}' eliminado exitosamente.")

    except ValidationError as error:
        # validate_password: sus mensajes están pensados para el usuario.
        messages.error(request, ' '.join(error.messages))
    except roles_usuario.RolInvalido as error:
        messages.error(request, str(error))
    except IntegrityError:
        logger.warning('Operación de usuario %s rechazada por la base de datos.', accion, exc_info=True)
        messages.error(request, "No se pudo guardar el usuario: el nombre de usuario ya existe.")

    return redirect(f"{redirect('core:panel_administracion').url}?tab=usuarios")


@administrative_permission_required('capacitaciones.change_capacitacion')
def cambiar_estado_capacitacion_view(request, pk):
    """Cambia el estado de una capacitación de 1 clic desde la web."""
    if request.method == 'POST':
        cap = get_object_or_404(Capacitacion, pk=pk)
        nuevo_estado = request.POST.get('nuevo_estado')
        if nuevo_estado in ['Planificada', 'En Curso', 'Finalizada', 'Cancelada']:
            estado_anterior = cap.estado
            cap.estado = nuevo_estado
            cap.save()
            registrar_log(request, 'UPDATE', 'capacitaciones', cap.id, {
                'codigo': cap.codigo, 'estado_anterior': estado_anterior, 'nuevo_estado': nuevo_estado
            })
            messages.success(request, f"Estado de '{cap.codigo}' actualizado a '{nuevo_estado}'.")
    return redirect(f"{redirect('core:panel_administracion').url}?tab=capacitaciones")


def conmutar_rol_web_view(request):
    """Legacy role switching now requires explicit account credentials."""
    return redirect('login')
