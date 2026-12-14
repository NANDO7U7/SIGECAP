"""Reconoce una facultad o unidad por su nombre completo.

Antes se buscaba por las cuatro primeras letras («FACU») y todas las «Facultad de…» acababan en la
misma. Lo usan la importación de Excel, la Consola PIF y la carga de la Matriz Docente.
"""
import re
import unicodedata

from django.core.exceptions import ValidationError

from .carga import nombre_normalizado
from .models import Facultad

_PREFIJO = re.compile(r'^(?:facultad|unidad) de (?:la |el |los |las )?')
_SIN_INICIAL = {'a', 'al', 'de', 'del', 'e', 'el', 'en', 'la', 'las', 'los', 'o', 'para', 'por', 'y'}
INTENTOS = 100


def _clave(texto):
    """Sin distinguir mayúsculas, tildes ni espacios sobrantes: «Tecnologia» vale por «Tecnología»."""
    separado = unicodedata.normalize('NFKD', nombre_normalizado(texto))
    return ''.join(letra for letra in separado if not unicodedata.combining(letra))


def _preferencia(facultad):
    """Entre repetidas: primero la activa y la que no tiene un código creado por el fallo anterior."""
    codigo = facultad.codigo.upper()
    heredado = codigo in (facultad.nombre[:4].upper(), facultad.nombre[:10].upper().replace(' ', '_'))
    return not facultad.activo, heredado, facultad.created_at, facultad.codigo


def buscar_facultad(nombre):
    """Facultad con ese nombre, con ese código o con el nombre sin «Facultad de»; None si no está."""
    clave = _clave(nombre)
    if not clave:
        return None
    facultades = sorted(Facultad.objects.all(), key=_preferencia)
    for coincide in (
        lambda f: _clave(f.nombre) == clave,
        lambda f: _clave(f.codigo) == clave,
    ):
        for facultad in facultades:
            if coincide(facultad):
                return facultad
    # «Ciencia y Tecnología» por «Facultad de Ciencia y Tecnología», solo si no hay otra posible.
    corta = _PREFIJO.sub('', clave)
    parecidas = [f for f in facultades if _PREFIJO.sub('', _clave(f.nombre)) == corta
                 and corta in (clave, _clave(f.nombre))]
    return parecidas[0] if len({_clave(f.nombre) for f in parecidas}) == 1 else None


def _codigo_sugerido(nombre):
    """Iniciales: «Facultad de Ciencias de la Salud» → FCS. Una sola palabra da sus primeras letras."""
    palabras = re.findall(r'[^\W_]+', _clave(nombre))
    iniciales = ''.join(p[0] for p in palabras if p not in _SIN_INICIAL)
    return (iniciales if len(iniciales) > 1 else ''.join(palabras)[:4] or 'UNIDAD').upper()[:12]


def obtener_facultad(nombre, crear=Facultad.objects.get_or_create):
    """Facultad del nombre; si no existe se da de alta con `crear` (get_or_create o su variante con permisos).

    Si el código sugerido ya es de otra facultad se prueba con el siguiente número: nunca se devuelve
    una facultad con otro nombre, tampoco si dos altas coinciden en el tiempo.
    """
    nombre = ' '.join(str(nombre).split())
    facultad = buscar_facultad(nombre)
    if facultad is not None:
        return facultad
    base, clave = _codigo_sugerido(nombre), _clave(nombre)
    ocupados = {codigo.upper() for codigo in Facultad.objects.values_list('codigo', flat=True)}
    for numero in range(1, INTENTOS):
        codigo = base if numero == 1 else f'{base}-{numero}'
        if codigo in ocupados:
            continue
        facultad, creada = crear(codigo=codigo, defaults={'nombre': nombre})
        if creada or _clave(facultad.nombre) == clave:
            return facultad
    raise ValidationError(f'No se pudo asignar un código a «{nombre}». Regístrela en el catálogo de facultades.')
