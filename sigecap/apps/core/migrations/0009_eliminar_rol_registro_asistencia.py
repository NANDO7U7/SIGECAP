"""Decisión del 2026-12-15: se elimina el rol «Registro de asistencia».

El rol existía para registrar la asistencia con el QR, que se quitó. Sin el QR solo le quedaba
mirar capacitaciones, así que se borra el grupo.

Los usuarios que lo tenían quedan sin ese grupo: pueden iniciar sesión pero no ven nada hasta que
un administrador les asigne otro rol. No se les da otro rol automáticamente porque Consulta ve el
padrón de docentes, que este rol no veía.

Reversible: PermisoAgregadoMigracion guarda, con la clave USUARIOS, a quién se le quitó el grupo
(grupo_id guarda el ID del usuario y permiso_id va en 0) y, con la clave PERMISOS, los permisos que
tenía el grupo (grupo_id va en 0; una fila con permiso_id 0 marca que se guardaron, aunque no
fuera ninguno). La vuelta atrás recrea el grupo con esos permisos, para no perder los ajustes
hechos a mano, y se lo devuelve a esos usuarios. Sin permisos guardados (bases que la aplicaron
antes de que los guardara) usa la lista congelada de 0005. Ver docs/seguridad.md, «Roles y
asignación de permisos».

Editada después de entrar en nando, con autorización de Fernando (auditoría de los PR #9 a #14,
hallazgo 7), porque aún no estaba en main. En las bases que ya la aplicaron no cambia nada.
"""
from importlib import import_module

from django.db import migrations

roles_0005 = import_module('apps.core.migrations.0005_grupos_roles')

REGISTRO_ASISTENCIA = 'Registro de asistencia'
USUARIOS = 'core.0009:usuarios'
PERMISOS = 'core.0009:permisos'
GUARDADOS = 0  # permiso_id de la fila que marca que los permisos se guardaron


def eliminar_rol(apps, schema_editor):
    Registro = apps.get_model('core', 'PermisoAgregadoMigracion')
    grupo = apps.get_model('auth', 'Group').objects.filter(name=REGISTRO_ASISTENCIA).first()
    if grupo is None:
        return
    for usuario_id in grupo.user_set.values_list('pk', flat=True):
        Registro.objects.get_or_create(migracion=USUARIOS, grupo_id=usuario_id, permiso_id=0)
    for permiso_id in [GUARDADOS, *grupo.permissions.values_list('pk', flat=True)]:
        Registro.objects.get_or_create(migracion=PERMISOS, grupo_id=0, permiso_id=permiso_id)
    grupo.delete()


def recrear_rol(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    User = apps.get_model('auth', 'User')
    Registro = apps.get_model('core', 'PermisoAgregadoMigracion')
    roles_0005._asegurar_permisos(apps)
    grupo, _ = Group.objects.get_or_create(name=REGISTRO_ASISTENCIA)
    guardados = Registro.objects.filter(migracion=PERMISOS)
    if guardados.filter(permiso_id=GUARDADOS).exists():
        # Los que aún existen: un permiso borrado desde entonces ya no se puede devolver.
        grupo.permissions.set(Permission.objects.filter(pk__in=guardados.values_list('permiso_id', flat=True)))
    else:
        grupo.permissions.set(roles_0005._permisos(Permission, roles_0005.REGISTRO_ASISTENCIA))
    guardados.delete()
    registros = Registro.objects.filter(migracion=USUARIOS)
    grupo.user_set.add(*User.objects.filter(pk__in=registros.values_list('grupo_id', flat=True)))
    registros.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0008_coordinador_sin_editar_capacitaciones'),
    ]

    operations = [
        migrations.RunPython(eliminar_rol, recrear_rol),
    ]
