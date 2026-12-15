from django.apps import AppConfig

class CatalogosConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.catalogos'
    verbose_name = 'Catálogos Institucionales'

    def ready(self):
        from . import facultades  # noqa: F401  registra la señal de borrado
