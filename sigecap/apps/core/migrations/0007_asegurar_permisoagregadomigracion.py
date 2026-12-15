"""Tarea 8b: crea permisos_agregados_migracion donde 0006 se aplicó en su primera versión.

Aquella versión no tenía la tabla, y Django no repite una migración ya aplicada. En las demás
bases no hace nada. La tabla nueva queda vacía: no consta qué permisos añadió 0006, así que
revertirla no retira ninguno y lo avisa en el log. La vuelta atrás de 0007 no hace nada; la
tabla la elimina 0006.
"""
from importlib import import_module

from django.db import migrations

migracion_0006 = import_module('apps.core.migrations.0006_coordinador_eliminar_evidencia_alta_matricula')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0006_coordinador_eliminar_evidencia_alta_matricula'),
    ]

    operations = [
        migrations.RunPython(migracion_0006.asegurar_tabla, migrations.RunPython.noop),
    ]
