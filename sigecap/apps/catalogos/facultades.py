"""Reconoce una facultad o unidad por su nombre completo.

Antes se buscaba por las cuatro primeras letras («FACU») y todas las «Facultad de…» acababan en la
misma. Lo usan la importación de Excel, la Consola PIF y la carga de la Matriz Docente.
"""
import re
import unicodedata

from django.core.exceptions import ValidationError
from django.db import transaction

from .carga import nombre_normalizado
from .codigos_proyecto import esperar_turno_de_alta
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


def _texto(valor):
    return ' '.join(str(valor).split())


def mismo_nombre(facultad, nombre):
    return nombre_normalizado(facultad.nombre) == nombre_normalizado(nombre)


def buscar_facultad(nombre):
    """Facultad con ese nombre, con ese código o con el nombre sin «Facultad de»; None si no está.

    De lo más exacto a lo menos: lo escrito igual que en el catálogo siempre manda.
    """
    nombre = _texto(nombre)
    clave = _clave(nombre)
    if not clave:
        return None
    facultades = sorted(Facultad.objects.all(), key=_preferencia)
    for coincide in (
        lambda f: _texto(f.nombre) == nombre,
        lambda f: mismo_nombre(f, nombre),
        lambda f: _clave(f.nombre) == clave,
        lambda f: f.codigo == nombre,
    ):
        for facultad in facultades:
            if coincide(facultad):
                return facultad
    por_codigo = [f for f in facultades if _clave(f.codigo) == clave]
    if len(por_codigo) > 1:
        codigos = ', '.join(f'«{f.codigo}»' for f in por_codigo)
        raise ValidationError(f'La facultad «{nombre}» es ambigua: existen los códigos {codigos}. '
                              'Escriba el nombre completo.')
    if por_codigo:
        return por_codigo[0]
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

    Las altas esperan el turno común del catálogo y vuelven a buscar: dos procesos no crean la misma
    facultad dos veces ni se bloquean entre sí. Llámela antes de pedir el código de una capacitación.
    """
    nombre = _texto(nombre)
    facultad = buscar_facultad(nombre)
    if facultad is not None:
        return facultad
    with transaction.atomic():
        esperar_turno_de_alta()
        facultad = buscar_facultad(nombre)
        if facultad is not None:
            return facultad
        base, clave = _codigo_sugerido(nombre), _clave(nombre)
        ocupados = {_clave(codigo) for codigo in Facultad.objects.values_list('codigo', flat=True)}
        for numero in range(1, INTENTOS):
            codigo = base if numero == 1 else f'{base}-{numero}'
            if _clave(codigo) in ocupados:
                continue
            # El panel y Django Admin no esperan el turno: se comprueba que no sea una recién creada.
            facultad, creada = crear(codigo=codigo, defaults={'nombre': nombre})
            if creada or _clave(facultad.nombre) == clave:
                return facultad
    raise ValidationError(f'No se pudo asignar un código a «{nombre}». Regístrela en el catálogo de facultades.')
