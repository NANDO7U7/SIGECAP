from django.utils import timezone

from .permissions import admin_panel_tabs, can_view_catalogs


def global_context(request):
    """
    Variables globales compartidas para todas las plantillas del sistema.

    NAV_* replican las reglas de las vistas que no dependen de un solo permiso nativo
    (exigen además is_staff), para que el menú no muestre enlaces que acaben en 403.
    Son invocables: la plantilla solo las evalúa si llega a usarlas.
    """
    from django.contrib.auth.models import AnonymousUser

    user = getattr(request, 'user', None) or AnonymousUser()
    return {
        'APP_NAME': 'SIGECAP',
        'APP_FULL_NAME': 'Sistema de Gestión de Capacitaciones Docentes y Administrativas',
        'CURRENT_YEAR': timezone.now().year,
        'CURRENT_DATE': timezone.now().date(),
        'NAV_CATALOGOS': lambda: can_view_catalogs(user),
        'NAV_PANEL': lambda: any(admin_panel_tabs(user).values()),
    }
