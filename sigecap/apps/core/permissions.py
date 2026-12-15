"""Small authorization policy built on Django's model permissions."""
from functools import wraps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


CATALOG_MODELS = {
    'facultad': 'facultad', 'area': 'areaformacion',
    'tipo_modalidad': 'tipomodalidad', 'proveedor': 'proveedor', 'proyecto': 'proyecto',
}
CATALOG_ACTIONS = {'crear': 'add', 'editar': 'change', 'eliminar': 'delete'}


def is_administrator(user):
    return user.is_active and (user.is_superuser or user.is_staff)


def require_administrative_permission(user, permission):
    if not is_administrator(user) or not user.has_perm(permission):
        raise PermissionDenied


def administrative_permission_required(permission):
    def decorate(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            require_administrative_permission(request.user, permission)
            return view(request, *args, **kwargs)
        return wrapped
    return decorate


def can_view_catalogs(user):
    return is_administrator(user) and any(
        user.has_perm(f'catalogos.view_{model}') for model in CATALOG_MODELS.values()
    )


def admin_panel_tabs(user):
    """Pestañas del panel de administración que el usuario puede abrir (vista y menú)."""
    return {
        'catalogos': can_view_catalogs(user),
        'usuarios': user.is_active and user.is_superuser,
        'capacitaciones': is_administrator(user) and user.has_perm('capacitaciones.view_capacitacion'),
        'auditoria': is_administrator(user) and user.has_perm('core.view_auditlog'),
    }


def visible_catalog(user, model):
    query = model.objects.all()
    return query if user.has_perm(f'catalogos.view_{model._meta.model_name}') else query.none()


def catalog_get_or_create(request, model, **kwargs):
    lookup = {key: value for key, value in kwargs.items() if key != 'defaults'}
    try:
        return model.objects.get(**lookup), False
    except model.DoesNotExist:
        require_administrative_permission(request.user, f'catalogos.add_{model._meta.model_name}')
        return model.objects.get_or_create(**kwargs)


def record_get_or_create(request, model, **kwargs):
    """get_or_create que exige el permiso de alta solo cuando el registro es nuevo.

    Si otro proceso lo crea entre la lectura y la escritura, get_or_create devuelve el
    existente (restricción única): el usuario sin permiso de alta no llega a crear nada.
    """
    lookup = {key: value for key, value in kwargs.items() if key != 'defaults'}
    try:
        return model.objects.get(**lookup), False
    except model.DoesNotExist:
        if not request.user.has_perm(f'{model._meta.app_label}.add_{model._meta.model_name}'):
            raise PermissionDenied
        return model.objects.get_or_create(**kwargs)


PERMISO_VER_MONTOS = 'costos.view_gastocapacitacion'


def puede_ver_montos(user):
    """Montos y costos: sin este permiso no se calculan ni se envían cifras al cliente."""
    return user.has_perm(PERMISO_VER_MONTOS)


def pif_user_profile(user):
    can_create = user.has_perm('capacitaciones.add_capacitacion')
    can_edit = user.has_perm('capacitaciones.change_capacitacion')
    can_delete = user.has_perm('capacitaciones.delete_capacitacion')
    if user.is_superuser:
        role, label = 'ADMIN', 'Edición Total'
    elif can_edit or can_delete:
        role, label = 'UGB_PIF', 'Edición UGB · PIF'
    elif can_create:
        role, label = 'UGB_PIF', 'Registro UGB · PIF'  # da de alta, pero no edita lo guardado
    else:
        role, label = 'CONSULTA', 'Solo Lectura'
    return {'username': user.username, 'nombre': user.get_full_name() or user.username,
            'rol': role, 'label': label, 'can_create': can_create,
            'can_edit': can_edit, 'can_delete': can_delete,
            'can_edit_costos': puede_editar_montos(user),
            'can_view_costos': puede_ver_montos(user)}


PERMISOS_EDITAR_MONTOS = (
    'costos.add_gastocapacitacion', 'costos.change_gastocapacitacion', 'costos.delete_gastocapacitacion',
)


def puede_editar_montos(user):
    """Editar montos exige los tres permisos de escritura y poder verlos: la validación compara
    con el importe guardado, que sin permiso de lectura no se consulta."""
    return puede_ver_montos(user) and user.has_perms(PERMISOS_EDITAR_MONTOS)


# Columnas de Proyecto que son montos (docs/seguridad.md, «Montos y costos»).
CAMPOS_MONTO_PROYECTO = ('presupuesto_asignado',)


def proyectos_sin_montos(queryset, user, ruta=''):
    """Excluye del SELECT el presupuesto del proyecto si el usuario no puede ver montos.

    `ruta` es el prefijo de la relación (por ejemplo 'proyecto__') cuando el proyecto llega
    por select_related. Quien llame no debe leer el campo diferido: Django lo cargaría con
    una consulta extra; las pruebas con SQL capturado lo comprueban.
    """
    if puede_ver_montos(user):
        return queryset
    return queryset.defer(*(f'{ruta}{campo}' for campo in CAMPOS_MONTO_PROYECTO))
