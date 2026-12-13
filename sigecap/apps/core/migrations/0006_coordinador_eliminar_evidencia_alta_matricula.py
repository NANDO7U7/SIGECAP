"""Tarea 8b (decisiones D6 y D8 de Fernando): dos permisos más para el Coordinador.

- capacitaciones.delete_evidencia: eliminar evidencias ahora exige este permiso (D6).
- personas.add_matriculamatrizdocente: crear una matrícula nueva lo exige (D8).

Idempotente. Solo añade estos dos permisos al grupo existente; no crea el grupo si falta ni toca
otros permisos, grupos o usuarios. La tabla PermisoAgregadoMigracion guarda cuáles faltaban y
añadió esta migración: la vuelta atrás retira solo esos y conserva los que el Coordinador ya
tenía. Sin ese registro no retira nada y lo avisa en el log. Ver docs/seguridad.md, «Roles y
asignación de permisos».
"""
import logging

from django.contrib.auth.management import create_permissions
from django.db import migrations, models

logger = logging.getLogger('apps.core.migraciones')

MIGRACION = 'core.0006'

COORDINADOR = 'Coordinador de capacitación'
PERMISOS_AGREGADOS = [
    'capacitaciones.delete_evidencia',
    'personas.add_matriculamatrizdocente',
]


def _asegurar_permisos(apps):
    """En una base nueva los permisos se crean en post_migrate, después de las migraciones."""
    for app_config in apps.get_app_configs():
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None


def _permisos(apps):
    Permission = apps.get_model('auth', 'Permission')
    encontrados = []
    for nombre in PERMISOS_AGREGADOS:
        app_label, codename = nombre.split('.', 1)
        encontrados.append(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return encontrados


def agregar_permisos(apps, schema_editor):
    _asegurar_permisos(apps)
    Registro = apps.get_model('core', 'PermisoAgregadoMigracion')
    grupo = apps.get_model('auth', 'Group').objects.filter(name=COORDINADOR).first()
    if grupo is None:
        return
    for permiso in _permisos(apps):
        if not grupo.permissions.filter(pk=permiso.pk).exists():
            grupo.permissions.add(permiso)
            Registro.objects.get_or_create(migracion=MIGRACION, grupo_id=grupo.pk, permiso_id=permiso.pk)


def asegurar_tabla(apps, schema_editor):
    """Crea la tabla si falta: la primera versión de 0006 se aplicó sin ella en bases de prueba."""
    Registro = apps.get_model('core', 'PermisoAgregadoMigracion')
    if schema_editor and Registro._meta.db_table not in schema_editor.connection.introspection.table_names():
        schema_editor.create_model(Registro)


def quitar_permisos(apps, schema_editor):
    asegurar_tabla(apps, schema_editor)
    registros = apps.get_model('core', 'PermisoAgregadoMigracion').objects.filter(migracion=MIGRACION)
    Group = apps.get_model('auth', 'Group')
    if not registros.exists():
        logger.warning('Reversión de core/0006: no consta ningún permiso añadido; no se retira ninguno.')
    for registro in registros:
        grupo = Group.objects.filter(pk=registro.grupo_id).first()
        if grupo is not None:
            grupo.permissions.remove(registro.permiso_id)
    registros.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0005_grupos_roles'),
    ]

    operations = [
        migrations.CreateModel(
            name='PermisoAgregadoMigracion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('migracion', models.CharField(max_length=100, verbose_name='Migración')),
                ('grupo_id', models.BigIntegerField(verbose_name='ID del grupo')),
                ('permiso_id', models.BigIntegerField(verbose_name='ID del permiso')),
            ],
            options={
                'verbose_name': 'Permiso agregado por migración',
                'verbose_name_plural': 'Permisos agregados por migraciones',
                'db_table': 'permisos_agregados_migracion',
                'default_permissions': (),
                'constraints': [models.UniqueConstraint(
                    fields=('migracion', 'grupo_id', 'permiso_id'), name='permiso_agregado_migracion_uniq')],
            },
        ),
        migrations.RunPython(agregar_permisos, quitar_permisos),
    ]
