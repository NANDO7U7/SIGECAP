"""Roles que el panel web asigna al crear o editar un usuario.

Cada opción del formulario se traduce en los grupos de permisos que crean las migraciones de
core (0005 y siguientes). Sin grupos el usuario puede iniciar sesión pero no ve nada, así que el
formulario siempre asigna los grupos además de is_staff e is_superuser.
"""
from django.contrib.auth.models import Group

ADMINISTRADOR = 'Administrador'
COORDINADOR = 'Coordinador de capacitación'
CONSULTA = 'Consulta'
CONSULTA_FINANCIERA = 'Consulta financiera'
GRUPOS_DE_ROL = (ADMINISTRADOR, COORDINADOR, CONSULTA, CONSULTA_FINANCIERA)

# valor del formulario -> (texto, grupos, is_staff, is_superuser)
ROLES = {
    'ADMIN': ('Superusuario · todo, también los usuarios', (), True, True),
    'ADMINISTRADOR': ('Administrador · todo menos los usuarios', (ADMINISTRADOR,), True, False),
    'COORDINADOR': ('Coordinador · registra, inscribe y sube evidencias', (COORDINADOR,), True, False),
    'CONSULTA': ('Consulta · solo mira, sin montos', (CONSULTA,), False, False),
    'CONSULTA_COSTOS': ('Consulta con costos · solo mira, con montos', (CONSULTA, CONSULTA_FINANCIERA), False, False),
}
ETIQUETAS = {
    'ADMIN': ('Superusuario', 'c-azul'),
    'ADMINISTRADOR': ('Administrador', 'c-azul'),
    'COORDINADOR': ('Coordinador', 'c-naranja'),
    'CONSULTA': ('Consulta', 'c-morado'),
    'CONSULTA_COSTOS': ('Consulta con costos', 'c-turquesa'),
    'SOLO_COSTOS': ('Solo costos', 'c-turquesa'),
    '': ('Sin rol · no ve nada', 'c-rosa'),
}


class RolInvalido(ValueError):
    pass


def opciones():
    return [(valor, texto) for valor, (texto, *_resto) in ROLES.items()]


def aplicar_rol(usuario, rol):
    """Pone flags y grupos del rol. Conserva los grupos que no son de rol. Guarda el usuario."""
    if rol not in ROLES:
        raise RolInvalido(f'El rol «{rol}» no existe.')
    _texto, nombres, staff, superusuario = ROLES[rol]
    grupos = list(Group.objects.filter(name__in=nombres))
    if len(grupos) != len(nombres):
        faltan = sorted(set(nombres) - {grupo.name for grupo in grupos})
        raise RolInvalido(f'Falta el grupo {", ".join(faltan)}. Ejecuta las migraciones (manage.py migrate).')
    usuario.is_staff = staff
    usuario.is_superuser = superusuario
    usuario.save()
    usuario.groups.remove(*Group.objects.filter(name__in=GRUPOS_DE_ROL))
    usuario.groups.add(*grupos)


def rol_de(usuario):
    """Rol del usuario para mostrarlo en el panel: un valor de ROLES, 'SOLO_COSTOS' o '' (sin rol)."""
    if usuario.is_superuser:
        return 'ADMIN'
    nombres = {grupo.name for grupo in usuario.groups.all()}
    if ADMINISTRADOR in nombres:
        return 'ADMINISTRADOR'
    if COORDINADOR in nombres:
        return 'COORDINADOR'
    if CONSULTA in nombres:
        return 'CONSULTA_COSTOS' if CONSULTA_FINANCIERA in nombres else 'CONSULTA'
    if CONSULTA_FINANCIERA in nombres:
        return 'SOLO_COSTOS'  # no es una opción del formulario: lo asignó alguien en Django Admin
    return ''
