"""
URL configuration for SIGECAP project.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.http import FileResponse, Http404
from apps.core.auth_views import SigecapLoginView, SigecapLogoutView, admin_login

# Maqueta interactiva de SIGECAP sencillo (archivo único en /maqueta del repositorio).
MAQUETA = settings.BASE_DIR.parent / 'maqueta' / 'index.html'


def maqueta(request):
    """Muestra la maqueta a los usuarios con sesión iniciada."""
    if not MAQUETA.is_file():
        raise Http404('La maqueta no está en esta instalación.')
    return FileResponse(MAQUETA.open('rb'), content_type='text/html; charset=utf-8')


urlpatterns = [
    path('login/', SigecapLoginView.as_view(), name='login'),
    path('logout/', SigecapLogoutView.as_view(), name='logout'),
    path('admin/login/', admin_login),
    path('admin/logout/', SigecapLogoutView.as_view()),
    path('admin/', admin.site.urls),
    path('', include('apps.core.urls')),
    path('catalogos/', include('apps.catalogos.urls')),
    path('personas/', include('apps.personas.urls')),
    path('capacitaciones/', include('apps.capacitaciones.urls')),
    path('costos/', include('apps.costos.urls')),
    path('maqueta/', maqueta, name='maqueta'),
]

if settings.DEBUG:
    # Los archivos subidos (evidencias) no se publican: se descargan con permiso desde su ficha.
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# Personalización del panel administrativo Django Admin
admin.site.site_header = "SIGECAP — Panel de Administración"
admin.site.site_title = "SIGECAP Admin"
admin.site.index_title = "Gestión de Datos y Catálogos Universitarios"
