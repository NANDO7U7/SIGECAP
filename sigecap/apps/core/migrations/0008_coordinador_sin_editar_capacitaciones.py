"""Tarea 8d (decisión de Fernando del 2026-12-13): tres permisos menos para el Coordinador.

- capacitaciones.change_capacitacion: no edita capacitaciones guardadas ni retira participantes.
- capacitaciones.delete_evidencia: no borra evidencias (deja sin efecto D6 para este rol).
- capacitaciones.change_evidencia: en Django Admin permitiría reemplazar el archivo, que equivale
  a borrarlo.

Sigue registrando capacitaciones, inscribiendo, subiendo evidencias y editando docentes. Solo toca
ese grupo: no crea el grupo si falta ni cambia otros grupos o permisos directos de un usuario.
PermisoAgregadoMigracion guarda, con la clave RETIRADOS, los que el grupo tenía: la vuelta atrás
devuelve solo esos. Ver docs/seguridad.md, «Roles y asignación de permisos».
"""
from django.db import migrations

RETIRADOS = 'core.0008:retirados'
COORDINADOR = 'Coordinador de capacitación'
PERMISOS_RETIRADOS = ['change_capacitacion', 'delete_evidencia', 'change_evidencia']


def retirar_permisos(apps, schema_editor):
    Registro = apps.get_model('core', 'PermisoAgregadoMigracion')
    grupo = apps.get_model('auth', 'Group').objects.filter(name=COORDINADOR).first()
    if grupo is None:
        return
    for permiso in grupo.permissions.filter(
            content_type__app_label='capacitaciones', codename__in=PERMISOS_RETIRADOS):
        Registro.objects.get_or_create(migracion=RETIRADOS, grupo_id=grupo.pk, permiso_id=permiso.pk)
        grupo.permissions.remove(permiso)


def devolver_permisos(apps, schema_editor):
    registros = apps.get_model('core', 'PermisoAgregadoMigracion').objects.filter(migracion=RETIRADOS)
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    for registro in registros:
        grupo = Group.objects.filter(pk=registro.grupo_id).first()
        permiso = Permission.objects.filter(pk=registro.permiso_id).first()
        if grupo is not None and permiso is not None:
            grupo.permissions.add(permiso)
    registros.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0007_asegurar_permisoagregadomigracion'),
    ]

    operations = [
        migrations.RunPython(retirar_permisos, devolver_permisos),
    ]
