"""Ejecutor de pruebas: la base de pruebas arranca con los catálogos vacíos.

La migración catalogos/0003 deja cargadas las facultades UGB y las áreas del PIF para el uso real.
Las pruebas crean sus propios catálogos (con esos mismos códigos y nombres), así que al terminar de
migrar la base de pruebas se vacían facultades y áreas. La carga en sí se prueba en
apps/catalogos/tests_predeterminados.py.
"""
from django.db.models.signals import post_migrate
from django.test.runner import DiscoverRunner


def _vaciar_catalogos_predeterminados(sender, using, **kwargs):
    if sender.label != 'catalogos':
        return
    from apps.catalogos.models import AreaFormacion, Facultad
    Facultad.objects.using(using).all().delete()
    AreaFormacion.objects.using(using).all().delete()


class EjecutorPruebas(DiscoverRunner):
    def setup_databases(self, **kwargs):
        # Antes de clonar o serializar la base: las copias en paralelo heredan los catálogos vacíos.
        post_migrate.connect(_vaciar_catalogos_predeterminados, dispatch_uid='vaciar_catalogos_pruebas')
        try:
            return super().setup_databases(**kwargs)
        finally:
            post_migrate.disconnect(dispatch_uid='vaciar_catalogos_pruebas')
