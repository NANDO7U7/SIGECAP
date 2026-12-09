"""Borrado físico de los archivos de evidencia, solo después de confirmar la transacción.

Un receptor post_delete cubre todas las vías: la vista de eliminar evidencia, el borrado en
cascada de una capacitación, Django Admin y sus acciones masivas. Si la transacción se
revierte, on_commit no se ejecuta y el archivo queda intacto.

Archivos huérfanos: si el almacenamiento falla después del commit, el registro ya no existe y
el archivo queda en MEDIA_ROOT. El error se registra (logger «apps.capacitaciones.archivos»)
con la ruta; el procedimiento para revisarlos está en docs/seguridad.md.
"""
import logging
from functools import partial

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Evidencia

logger = logging.getLogger(__name__)


def borrar_archivo(storage, nombre):
    try:
        storage.delete(nombre)
    except OSError:
        logger.exception('No se pudo borrar el archivo de evidencia %s; queda huérfano.', nombre)


@receiver(post_delete, sender=Evidencia, dispatch_uid='evidencia_borrar_archivo_tras_commit')
def programar_borrado_de_archivo(sender, instance, using, **kwargs):
    if instance.archivo:
        transaction.on_commit(partial(borrar_archivo, instance.archivo.storage, instance.archivo.name), using=using)
