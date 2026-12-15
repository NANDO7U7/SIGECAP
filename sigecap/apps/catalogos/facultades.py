"""Reconoce una facultad o unidad por su nombre completo.

Antes se buscaba por las cuatro primeras letras («FACU») y todas las «Facultad de…» acababan en la
misma. Lo usan la importación de Excel, la Consola PIF y la carga de la Matriz Docente.

Orden de bloqueos: turno de altas, tabla de facultades y después lo demás.
"""
import re
import unicodedata
from itertools import count

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from .carga import bloquear_catalogo, nombre_normalizado
from .codigos_proyecto import esperar_turno_de_alta
from .models import Facultad

_PREFIJO = re.compile(r'^(?:facultad|unidad) de (?:la |el |los |las )?')
_PREFIJO_FACULTAD = re.compile(r'^facultad de (?:la |el |los |las )?')
_SIN_INICIAL = {'a', 'al', 'de', 'del', 'e', 'el', 'en', 'la', 'las', 'los', 'o', 'para', 'por', 'y'}


def texto_limpio(valor):
    return ' '.join(str(valor).split())


def _clave(texto):
    """Sin distinguir mayúsculas, tildes ni espacios sobrantes: «Tecnologia» vale por «Tecnología»."""
    separado = unicodedata.normalize('NFKD', nombre_normalizado(texto))
    return ''.join(letra for letra in separado if not unicodedata.combining(letra))


def _preferencia(facultad):
    """Entre nombres idénticos: primero la activa y la que no tiene un código creado por el fallo anterior."""
    codigo = facultad.codigo.upper()
    heredado = codigo in (facultad.nombre[:4].upper(), facultad.nombre[:10].upper().replace(' ', '_'))
    return not facultad.activo, heredado, facultad.created_at, facultad.codigo


class _Ficha:
    def __init__(self, facultad, nueva=False):
        self.nueva = nueva  # dada de alta en esta misma carga
        self.facultad = facultad
        self.nombre = facultad.nombre.strip()  # dos heredadas pueden distinguirse por un espacio interior
        self.clave = _clave(self.nombre)
        self.clave_codigo = _clave(facultad.codigo)
        self.corta = _PREFIJO.sub('', self.clave)


class BuscadorFacultades:
    """Facultad de cada nombre, con el catálogo leído una vez. Úselo dentro de una transacción.

    Crearlo espera el turno de altas: hágalo antes de bloquear capacitaciones, proyectos o contadores.
    `crear` es get_or_create o su variante con permisos.
    """

    def __init__(self, crear=Facultad.objects.get_or_create):
        esperar_turno_de_alta()
        self._crear = crear
        self._bloqueado = False
        self._resueltas = {}  # clave → {texto: facultad}
        self._leer()

    def _leer(self):
        self._fichas = [_Ficha(f) for f in sorted(Facultad.objects.all(), key=_preferencia)]

    def buscar(self, nombre):
        """De lo más exacto a lo menos; None si no está. Entre varias parecidas no elige: la rechaza."""
        literal, nombre = str(nombre), str(nombre).strip()
        clave = _clave(nombre)
        if not clave:
            return None
        exactas = [f.facultad for f in self._fichas if f.nombre == nombre]
        if exactas:  # los espacios de los extremos solo desempatan
            return next((f for f in exactas if f.nombre == literal), exactas[0])
        # «Ciencia y Tecnología» abrevia «Facultad de Ciencia y Tecnología». Al revés no (salvo la
        # excepción de más abajo): serían dos
        # nombres completos distintos, y «Unidad de…» también acabaría en la misma ficha.
        # Las creadas en esta carga no se reconocen por su abreviatura ni por su código recién puesto:
        # dependería del orden de las filas. Solo cuentan para avisar de que hay ambigüedad.
        por_nombre, por_codigo = [f for f in self._fichas if f.clave == clave], []
        if not _PREFIJO.match(clave):  # «Facultad de…» es un nombre completo: ni abreviatura ni código
            cortas = [f for f in self._fichas if f.corta == clave]
            if not por_nombre and any(not f.nueva for f in cortas):
                por_nombre = cortas
            con_codigo = [f for f in self._fichas if f.clave_codigo == clave and not f.nueva]
            por_codigo = [f for f in con_codigo if f.facultad.codigo == nombre] or con_codigo
        elif not por_nombre and _PREFIJO_FACULTAD.match(clave):
            # Excepción: «Facultad de Ciencias de la Salud» sí es la «Ciencias de la Salud» que ya estaba
            # en el catálogo, si no existe con el nombre completo. La migración catalogos/0003 no da de
            # alta la de nombre completo en ese caso, así que el Excel tiene que poder usarla. Solo con
            # «Facultad de» (no «Unidad de») y solo con las que ya estaban antes de esta carga.
            corta = _PREFIJO_FACULTAD.sub('', clave)
            if not _PREFIJO.match(corta):
                por_nombre = [f for f in self._fichas if f.clave == corta and not f.nueva]
        # Si el texto es el código de una y el nombre de otra, tampoco se elige. El nombre completo sí
        # manda sobre el abreviado: «NORTE» es «Norte» aunque exista «Facultad de Norte».
        fichas = por_codigo + por_nombre
        if len({f.nombre for f in fichas}) > 1:
            opciones = ', '.join(dict.fromkeys(f'«{f.nombre}» ({f.facultad.codigo})' for f in fichas))
            raise ValidationError(f'La facultad «{nombre}» es ambigua: existen {opciones}. '
                                  'Escriba el nombre exactamente como está en el catálogo.')
        return fichas[0].facultad if fichas else None

    def obtener(self, nombre):
        """Facultad del nombre; si no existe la da de alta con un código libre."""
        nombre = str(nombre).strip()
        if not nombre:
            raise ValidationError('Indique el nombre de la facultad.')
        clave = _clave(nombre)
        if nombre not in self._resueltas.get(clave, {}):
            facultad = self.buscar(nombre)
            if facultad is None and not self._bloqueado:
                # Nadie más escribe en el catálogo hasta el final de la transacción: se relee y se crea.
                bloquear_catalogo(connection, Facultad)
                self._bloqueado = True
                self._leer()
                self._comprobar_resueltas(list(self._resueltas))
                facultad = self.buscar(nombre)
            facultad = facultad or self._alta(nombre)
            self._resueltas.setdefault(clave, {})[nombre] = facultad
        return self._resueltas[clave][nombre]

    def _comprobar_resueltas(self, claves):
        """Lo ya asignado en esta carga debe seguir valiendo: el resultado no depende del orden de las filas."""
        for clave in claves:
            for texto, facultad in self._resueltas.get(clave, {}).items():
                if self.buscar(texto) != facultad:  # si ahora encaja con varias, buscar ya la rechaza
                    raise ValidationError(f'La facultad «{texto}» es ambigua. '
                                          'Escriba el nombre exactamente como está en el catálogo.')

    def _alta(self, nombre):
        nombre = texto_limpio(nombre)
        base = _codigo_sugerido(nombre)
        ocupados = {ficha.clave_codigo for ficha in self._fichas}
        codigo = next(c for c in (base if n == 1 else f'{base}-{n}' for n in count(1)) if _clave(c) not in ocupados)
        facultad, _ = self._crear(codigo=codigo, defaults={'nombre': nombre})
        nueva = _Ficha(facultad, nueva=True)
        self._fichas.append(nueva)
        self._comprobar_resueltas({nueva.clave, nueva.corta})
        return facultad


def _codigo_sugerido(nombre):
    """Iniciales: «Facultad de Ciencias de la Salud» → FCS. Una sola palabra da sus primeras letras."""
    palabras = re.findall(r'[^\W_]+', _clave(nombre))
    iniciales = ''.join(p[0] for p in palabras if p not in _SIN_INICIAL)
    return (iniciales if len(iniciales) > 1 else ''.join(palabras)[:4] or 'UNIDAD').upper()[:12]


@receiver(pre_delete, sender=Facultad, dispatch_uid='facultad_esperar_turno_al_borrar')
def _esperar_turno_al_borrar(**kwargs):
    """Antes de quitar sus vínculos: si no, se interbloquea con quien la está cambiando en un curso."""
    esperar_turno_de_alta()


def validar_nombre_nuevo(nombre, excluir_pk=None):
    """Rechaza en el catálogo un nombre que ya tiene otra facultad, aunque cambien tildes o mayúsculas.

    Debe llamarse en la transacción que guarda: el bloqueo dura hasta que termina. Con el turno, una
    facultad tampoco cambia de nombre mientras una importación o la Consola la están asignando.
    """
    esperar_turno_de_alta()
    bloquear_catalogo(connection, Facultad)
    clave = _clave(nombre)
    for facultad in Facultad.objects.exclude(pk=excluir_pk):
        if _clave(facultad.nombre) == clave:
            raise ValidationError(f'Ya existe la facultad «{facultad.nombre}» con el código «{facultad.codigo}».')
