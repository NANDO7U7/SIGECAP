"""Deja cargadas las facultades de la UGB y las áreas de formación del Excel del PIF.

Así ya están al entrar por primera vez. Solo agrega las que faltan: una que ya existe con el
mismo nombre (sin distinguir mayúsculas, tildes ni espacios; en facultades, también con o sin
«Facultad de») se deja como está, con su código, su nombre y su estado. Si el código propuesto
ya lo usa otro registro, se usa el siguiente libre (UGB-EMP-2, …).

Facultades: Guía para Estudiantes Internacionales 2024 de la UGB.
Áreas: encabezados del Excel del PIF y de la matriz docente.

Revertir no borra nada: los registros pueden estar ya asignados a capacitaciones y docentes.
"""
import re
import unicodedata

from django.db import migrations

FACULTADES_UGB = (
    ('UGB-EMP', 'Facultad de Ciencias Empresariales'),
    ('UGB-HUM', 'Facultad de Ciencias y Humanidades'),
    ('UGB-SAL', 'Facultad de Ciencias de la Salud'),
    ('UGB-TEC', 'Facultad de Ciencia y Tecnología'),
    ('UGB-DER', 'Facultad de Derecho y Relaciones Internacionales'),
    ('UGB-ING', 'Facultad de Ingeniería y Arquitectura'),
    ('UGB-POS', 'Facultad de Postgrado'),
)

AREAS_PIF = (
    ('PIF-ESP', 'Especialidad'),
    ('PIF-PED', 'Pedagogía'),
    ('PIF-BAS', 'Básica institucional'),
    ('PIF-INV', 'Investigación'),
    ('PIF-INT', 'Integral'),
    ('PIF-TEC', 'Virtualidad y Herramientas Tecnológicas'),
    ('PIF-EXT', 'Internacional'),
)

_PREFIJO = re.compile(r'^(?:facultad|unidad) de (?:la |el |los |las )?')


def clave(texto):
    """Sin distinguir mayúsculas, tildes ni espacios sobrantes (como apps.catalogos.facultades)."""
    texto = unicodedata.normalize('NFKD', ' '.join(str(texto).split()).casefold())
    return ''.join(letra for letra in texto if not unicodedata.combining(letra))


def clave_facultad(texto):
    return _PREFIJO.sub('', clave(texto))


def codigo_libre(codigo, usados):
    candidato, n = codigo, 1
    while candidato.casefold() in usados:
        n += 1
        candidato = f'{codigo}-{n}'
    usados.add(candidato.casefold())
    return candidato


def cargar(modelo, lista, clave_de):
    existentes = list(modelo.objects.values_list('codigo', 'nombre'))
    usados = {codigo.casefold() for codigo, _ in existentes}
    nombres = {clave_de(nombre) for _, nombre in existentes}
    for codigo, nombre in lista:
        if clave_de(nombre) in nombres:
            continue
        modelo.objects.create(codigo=codigo_libre(codigo, usados), nombre=nombre, activo=True)
        nombres.add(clave_de(nombre))


def cargar_predeterminados(apps, schema_editor):
    cargar(apps.get_model('catalogos', 'Facultad'), FACULTADES_UGB, clave_facultad)
    cargar(apps.get_model('catalogos', 'AreaFormacion'), AREAS_PIF, clave)


class Migration(migrations.Migration):

    dependencies = [
        ('catalogos', '0002_proyecto_presupuesto_no_registrado'),
    ]

    operations = [
        migrations.RunPython(cargar_predeterminados, migrations.RunPython.noop),
    ]
