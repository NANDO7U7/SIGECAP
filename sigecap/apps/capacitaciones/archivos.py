"""Borrado físico de los archivos de evidencia, solo después de confirmar la transacción.

Un receptor post_delete cubre todas las vías: la vista de eliminar evidencia, el borrado en
cascada de una capacitación, Django Admin y sus acciones masivas. Al reemplazar un archivo, el
anterior se borra cuando el nuevo ya está guardado. Si la transacción se revierte, on_commit no se ejecuta y
el archivo queda intacto.

Archivos huérfanos: si el almacenamiento falla después del commit, el registro ya no existe y
el archivo queda en MEDIA_ROOT. El error se registra (logger «apps.capacitaciones.archivos»)
con la ruta; el procedimiento para revisarlos está en docs/seguridad.md.
"""
import logging
from functools import partial

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import Evidencia

logger = logging.getLogger(__name__)

CAMPOS_DEL_ARCHIVO = ('archivo', 'nombre_original', 'tamano_bytes', 'mime_type')


def borrar_archivo(storage, nombre):
    try:
        storage.delete(nombre)
    except OSError:
        logger.exception('No se pudo borrar el archivo de evidencia %s; queda huérfano.', nombre)


@receiver(post_delete, sender=Evidencia, dispatch_uid='evidencia_borrar_archivo_tras_commit')
def programar_borrado_de_archivo(sender, instance, using, **kwargs):
    if instance.archivo:
        transaction.on_commit(partial(borrar_archivo, instance.archivo.storage, instance.archivo.name), using=using)


@receiver(pre_save, sender=Evidencia, dispatch_uid='evidencia_comprobar_archivo_guardado')
def comprobar_archivo_guardado(sender, instance, using, update_fields=None, **kwargs):
    """Anota el archivo que se reemplaza, o conserva el que otra edición guardó mientras tanto."""
    instance._archivo_reemplazado = None
    if instance._state.adding or (update_fields is not None and 'archivo' not in update_fields):
        return
    filas = sender._base_manager.using(using).filter(pk=instance.pk)
    if transaction.get_connection(using).in_atomic_block:
        filas = filas.select_for_update()  # dos ediciones de la misma evidencia van de una en una
    guardada = filas.values(*CAMPOS_DEL_ARCHIVO).first()
    if not guardada or not guardada['archivo'] or instance.archivo.name == guardada['archivo']:
        return
    if instance.archivo and instance.archivo._committed:
        # No se subió nada: la instancia se leyó antes de que otra edición cambiara el archivo.
        for campo, valor in guardada.items():
            setattr(instance, campo, valor)
    else:
        instance._archivo_reemplazado = guardada['archivo']


@receiver(post_save, sender=Evidencia, dispatch_uid='evidencia_borrar_archivo_reemplazado')
def programar_borrado_del_reemplazado(sender, instance, using, **kwargs):
    # En post_save, y no antes: si falla el almacenamiento del nuevo, el anterior sigue en su sitio.
    anterior = getattr(instance, '_archivo_reemplazado', None)
    if anterior and instance.archivo.name != anterior:
        storage = sender._meta.get_field('archivo').storage
        transaction.on_commit(partial(borrar_archivo, storage, anterior), using=using)
    instance._archivo_reemplazado = None
