"""Crea los grupos de roles de SIGECAP con sus permisos nativos.

Idempotente: cada ejecución deja cada grupo exactamente con la lista de permisos de abajo
(get_or_create + permissions.set), así que repetirla o aplicarla sobre grupos ya creados a
mano los normaliza. Reversible: la vuelta atrás elimina solo estos cinco grupos (y con ellos
la asignación de usuarios a esos grupos); no toca usuarios ni permisos.

Las listas están congeladas aquí a propósito: una migración no debe depender del código
actual de la aplicación. Cambiar un rol requiere una migración nueva.
Ver docs/seguridad.md, sección «Roles y asignación de permisos».
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations

APPS_ADMINISTRADOR = ('capacitaciones', 'personas', 'catalogos', 'costos')

COORDINADOR = [
    'capacitaciones.view_capacitacion', 'capacitaciones.add_capacitacion', 'capacitaciones.change_capacitacion',
    'capacitaciones.view_participacion', 'capacitaciones.add_participacion', 'capacitaciones.change_participacion',
    'capacitaciones.view_evidencia', 'capacitaciones.add_evidencia', 'capacitaciones.change_evidencia',
    'capacitaciones.view_encuestasatisfaccion', 'capacitaciones.add_encuestasatisfaccion',
    'capacitaciones.aprobar_horas',
    'personas.view_persona', 'personas.add_persona', 'personas.change_persona',
    'personas.view_matriculamatrizdocente', 'personas.change_matriculamatrizdocente',
    'personas.view_competenciamatriz',
    'catalogos.view_facultad', 'catalogos.view_areaformacion', 'catalogos.view_tipomodalidad',
    'catalogos.view_proyecto', 'catalogos.view_proveedor',
]

REGISTRO_ASISTENCIA = [
    'capacitaciones.view_capacitacion',
    'capacitaciones.view_participacion', 'capacitaciones.add_participacion',
    'capacitaciones.add_encuestasatisfaccion',
]

CONSULTA = [
    'capacitaciones.view_capacitacion', 'capacitaciones.view_participacion',
    'capacitaciones.view_evidencia', 'capacitaciones.view_encuestasatisfaccion',
    'personas.view_persona', 'personas.view_matriculamatrizdocente',
]

CONSULTA_FINANCIERA = [
    'costos.view_gastocapacitacion', 'costos.view_presupuestoanual',
]

# None = todos los permisos de APPS_ADMINISTRADOR + core.view_auditlog.
ROLES = {
    'Administrador': None,
    'Coordinador de capacitación': COORDINADOR,
    'Registro de asistencia': REGISTRO_ASISTENCIA,
    'Consulta': CONSULTA,
    'Consulta financiera': CONSULTA_FINANCIERA,
}


def _asegurar_permisos(apps):
    """En una base nueva los permisos se crean en post_migrate, después de esta migración."""
    for app_config in apps.get_app_configs():
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None


def _permisos(Permission, nombres):
    claves = [tuple(nombre.split('.', 1)) for nombre in nombres]
    encontrados = {
        (p.content_type.app_label, p.codename): p
        for p in Permission.objects.select_related('content_type').filter(
            codename__in=[codename for _, codename in claves],
            content_type__app_label__in={app for app, _ in claves},
        )
    }
    faltan = sorted('.'.join(clave) for clave in claves if clave not in encontrados)
    if faltan:
        raise RuntimeError(f'Permisos inexistentes en la migración de roles: {faltan}')
    return [encontrados[clave] for clave in claves]


def crear_grupos(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    _asegurar_permisos(apps)

    for nombre, codenames in ROLES.items():
        if codenames is None:
            permisos = list(Permission.objects.filter(content_type__app_label__in=APPS_ADMINISTRADOR))
            permisos += _permisos(Permission, ['core.view_auditlog'])
        else:
            permisos = _permisos(Permission, codenames)
        grupo, _ = Group.objects.get_or_create(name=nombre)
        grupo.permissions.set(permisos)


def eliminar_grupos(apps, schema_editor):
    apps.get_model('auth', 'Group').objects.filter(name__in=ROLES).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('core', '0004_inicializar_contadores_codigo'),
        ('capacitaciones', '0006_capacitacion_cap_fecha_inicio_idx_and_more'),
        ('personas', '0004_competenciamatriz_comp_activo_orden_idx_and_more'),
        ('catalogos', '0001_initial'),
        ('costos', '0002_gastocapacitacion_gasto_estado_idx_and_more'),
    ]

    operations = [
        migrations.RunPython(crear_grupos, eliminar_grupos),
    ]
