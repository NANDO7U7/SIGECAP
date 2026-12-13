"""Un código identifica a un solo proyecto, sin distinguir mayúsculas ni espacios sobrantes.

Se compara en Python y no con `iexact`: SQLite no reconoce las mayúsculas con acento y una
restricción en la base impediría migrar si ya hubiera códigos repetidos. Para que dos altas
simultáneas no creen el mismo código, todas esperan el mismo turno (`esperar_turno_de_alta`).
"""
import unicodedata

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import F

from apps.core.models import ContadorCodigo

from .models import Proyecto

TURNO = {'prefijo': 'PROYECTO', 'anio': 0}


def codigo_normalizado(codigo):
    """Forma en que se guardan los códigos nuevos."""
    return unicodedata.normalize('NFC', unicodedata.normalize('NFC', ' '.join(codigo.split())).upper())


def clave_codigo(codigo):
    """Igual para dos códigos equivalentes. Parte de la forma guardada: «ı» y «i» acaban en «I»."""
    return unicodedata.normalize('NFC', codigo_normalizado(codigo).casefold())


def _iguales(codigo):
    clave = clave_codigo(codigo)
    return [p for p in Proyecto.objects.only('pk', 'codigo').order_by('codigo') if clave_codigo(p.codigo) == clave]


def esperar_turno_de_alta():
    """Bloquea las demás altas y cambios de código hasta el final de la transacción.

    Para evitar interbloqueos se toma antes que la fila de un proyecto y que el contador de
    códigos de capacitación.
    """
    if connection.vendor == 'sqlite':  # toma el bloqueo de escritura antes de leer
        ContadorCodigo.objects.filter(**TURNO).update(ultimo_valor=F('ultimo_valor'))
    ContadorCodigo.objects.get_or_create(**TURNO)
    ContadorCodigo.objects.select_for_update().get(**TURNO)


def buscar_proyecto(codigo, actual_id=None):
    """Proyecto del código o None. El código exacto manda; si no, vale el equivalente.

    Si ya había varios equivalentes, se conserva el actual del evento (`actual_id`); sin él se
    rechaza: no se elige uno por el usuario.
    """
    exacto = Proyecto.objects.only('pk', 'codigo').filter(codigo=codigo).first()
    if exacto is not None:
        return exacto
    iguales = _iguales(codigo)
    for proyecto in iguales:
        if proyecto.pk == actual_id:
            return proyecto
    if len(iguales) > 1:
        codigos = ', '.join(f'«{p.codigo}»' for p in iguales)
        raise ValidationError(f'El código de proyecto «{codigo}» es ambiguo: existen {codigos}. '
                              'Escríbalo exactamente como está en el catálogo.')
    return iguales[0] if iguales else None


def crear_proyecto(codigo, **datos):
    """Proyecto del código, creado en mayúsculas si no existe. `datos` solo se usa al crearlo."""
    nuevo = codigo_normalizado(codigo)
    largo = Proyecto._meta.get_field('codigo').max_length
    if len(nuevo) > largo:  # algunas letras ocupan más en mayúsculas
        raise ValidationError(f'El código de proyecto admite como máximo {largo} caracteres.')
    with transaction.atomic():
        esperar_turno_de_alta()
        return buscar_proyecto(codigo) or Proyecto.objects.create(
            codigo=nuevo, **{'nombre': f'Proyecto {nuevo}', **datos})


def validar_codigo_nuevo(codigo, excluir_pk=None):
    """Rechaza en el catálogo un código equivalente al de otro proyecto.

    Debe llamarse en la transacción que guarda: el turno dura hasta que termina.
    """
    esperar_turno_de_alta()
    otro = next((p for p in _iguales(codigo) if p.pk != excluir_pk), None)
    if otro is not None:
        raise ValidationError(f'Ya existe un proyecto con el código «{otro.codigo}».')
