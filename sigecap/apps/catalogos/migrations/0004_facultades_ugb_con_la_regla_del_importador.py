"""Da de alta las facultades de la UGB que 0003 no cargó por compararlas como «Unidad de…».

0003 quitaba «Facultad de» y también «Unidad de» al comparar, así que «Unidad de Ciencias de la
Salud» le bastaba para no crear «Facultad de Ciencias de la Salud». Pero el importador de Excel y
la Consola PIF (apps.catalogos.facultades) las distinguen: para ellos una unidad no es la
facultad. El Excel con el nombre oficial creaba entonces otra facultad o, sin permiso de alta de
catálogos, rechazaba la carga.

Esta migración aplica la regla del importador: una facultad de la UGB ya está si el catálogo tiene
su nombre completo o el nombre sin «Facultad de» («Ciencias de la Salud»), sin distinguir
mayúsculas, tildes ni espacios. Si no, la da de alta con su código (o el siguiente libre).
Repetirla no crea nada más.

Revertir no borra nada, como 0003: las facultades pueden estar ya asignadas a capacitaciones y
docentes. Si sobra alguna, se desactiva desde el catálogo.

Auditoría de las correcciones (Codex), punto 8.
"""
import re
import unicodedata

from django.db import migrations

FACULTADES_UGB = (  # las mismas de 0003, congeladas
    ('UGB-EMP', 'Facultad de Ciencias Empresariales'),
    ('UGB-HUM', 'Facultad de Ciencias y Humanidades'),
    ('UGB-SAL', 'Facultad de Ciencias de la Salud'),
    ('UGB-TEC', 'Facultad de Ciencia y Tecnología'),
    ('UGB-DER', 'Facultad de Derecho y Relaciones Internacionales'),
    ('UGB-ING', 'Facultad de Ingeniería y Arquitectura'),
    ('UGB-POS', 'Facultad de Postgrado'),
)

_PREFIJO_FACULTAD = re.compile(r'^facultad de (?:la |el |los |las )?')  # solo «Facultad de», no «Unidad de»


def clave(texto):
    texto = unicodedata.normalize('NFKD', ' '.join(str(texto).split()).casefold())
    return ''.join(letra for letra in texto if not unicodedata.combining(letra))


def codigo_libre(codigo, usados):
    candidato, n = codigo, 1
    while candidato.casefold() in usados:
        n += 1
        candidato = f'{codigo}-{n}'
    usados.add(candidato.casefold())
    return candidato


def cargar_faltantes(apps, schema_editor):
    Facultad = apps.get_model('catalogos', 'Facultad')
    existentes = list(Facultad.objects.values_list('codigo', 'nombre'))
    usados = {codigo.casefold() for codigo, _ in existentes}
    nombres = {clave(nombre) for _, nombre in existentes}
    for codigo, nombre in FACULTADES_UGB:
        completo = clave(nombre)
        if completo in nombres or _PREFIJO_FACULTAD.sub('', completo) in nombres:
            continue
        Facultad.objects.create(codigo=codigo_libre(codigo, usados), nombre=nombre, activo=True)
        nombres.add(completo)


class Migration(migrations.Migration):

    dependencies = [
        ('catalogos', '0003_catalogos_predeterminados_ugb'),
    ]

    operations = [
        migrations.RunPython(cargar_faltantes, migrations.RunPython.noop),
    ]
