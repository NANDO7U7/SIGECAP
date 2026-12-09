"""Tarea 8b (decisiones D6 y D8 de Fernando): dos permisos más para el Coordinador.

- capacitaciones.delete_evidencia: eliminar evidencias ahora exige este permiso (D6).
- personas.add_matriculamatrizdocente: crear una matrícula nueva lo exige (D8).

Migración de datos, sin cambios de esquema. Idempotente: permissions.add no duplica.
Solo añade estos dos permisos al grupo existente; no crea el grupo si falta ni toca otros
permisos, grupos o usuarios. La vuelta atrás quita únicamente estos dos permisos del
Coordinador (el estado definido en 0005). Ver docs/seguridad.md, «Roles y asignación de permisos».
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations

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
    grupo = apps.get_model('auth', 'Group').objects.filter(name=COORDINADOR).first()
    if grupo is not None:
        grupo.permissions.add(*_permisos(apps))


def quitar_permisos(apps, schema_editor):
    grupo = apps.get_model('auth', 'Group').objects.filter(name=COORDINADOR).first()
    if grupo is not None:
        grupo.permissions.remove(*_permisos(apps))


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0005_grupos_roles'),
    ]

    operations = [
        migrations.RunPython(agregar_permisos, quitar_permisos),
    ]
