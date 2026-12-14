from django.apps import AppConfig

class CapacitacionesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.capacitaciones'
    verbose_name = 'Gestión de Capacitaciones y Eventos'

    def ready(self):
        from . import archivos  # noqa: F401  (registra el borrado de archivos tras el commit)
