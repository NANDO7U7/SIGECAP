from django.utils import timezone

_SECCION = {
    'core:inicio': 'inicio', 'core:dashboard': 'dashboard', 'capacitaciones:lista_clasica': 'capacitaciones',
    'capacitaciones:lista': 'mas', 'capacitaciones:sistema_gestion': 'mas', 'capacitaciones:calendario': 'mas',
    'personas:portal_docente': 'mas', 'personas:matriz_docente': 'mas',
}
_SECCION_POR_APP = {'capacitaciones': 'capacitaciones', 'personas': 'docentes'}


def seccion_activa(request):
    """Opción del menú que corresponde a la página."""
    ruta = getattr(request, 'resolver_match', None)
    if ruta is None:
        return ''
    return _SECCION.get(ruta.view_name) or _SECCION_POR_APP.get(ruta.app_name, 'mas')


def global_context(request):
    """Variables globales compartidas para todas las plantillas del sistema."""
    return {
        'APP_NAME': 'SIGECAP',
        'APP_FULL_NAME': 'Sistema de Gestión de Capacitaciones Docentes y Administrativas',
        'CURRENT_YEAR': timezone.now().year,
        'CURRENT_DATE': timezone.now().date(),
        'NAV_ACTIVO': seccion_activa(request),
    }
