"""Borrado físico de los archivos de evidencia, solo después de confirmar la transacción.

Un receptor post_delete cubre todas las vías: la vista de eliminar evidencia, el borrado en
cascada de una capacitación, Django Admin y sus acciones masivas. Otro pre_save borra el
archivo anterior cuando se reemplaza. Si la transacción se revierte, on_commit no se ejecuta y
el archivo queda intacto.

Archivos huérfanos: si el almacenamiento falla después del commit, el registro ya no existe y
el archivo queda en MEDIA_ROOT. El error se registra (logger «apps.capacitaciones.archivos»)
con la ruta; el procedimiento para revisarlos está en docs/seguridad.md.
"""
import logging
from functools import partial

from django.db import transaction
from django.db.models.signals import post_delete, pre_save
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


@receiver(pre_save, sender=Evidencia, dispatch_uid='evidencia_borrar_archivo_reemplazado')
def programar_borrado_del_reemplazado(sender, instance, using, update_fields=None, **kwargs):
    if instance._state.adding or (update_fields is not None and 'archivo' not in update_fields):
        return
    anterior = sender._base_manager.using(using).filter(pk=instance.pk).values_list('archivo', flat=True).first()
    # Un archivo recién subido aún no tiene su nombre definitivo (_committed es False).
    if anterior and (not instance.archivo or not instance.archivo._committed or instance.archivo.name != anterior):
        storage = sender._meta.get_field('archivo').storage
        transaction.on_commit(partial(borrar_archivo, storage, anterior), using=using)
