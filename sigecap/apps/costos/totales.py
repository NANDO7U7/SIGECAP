"""Regla única del total invertido: la usan la Consola PIF, el Excel y el Dashboard.

Suma todo lo ejecutado, en cualquier estado (también los gastos cancelados, por decisión
institucional). Si una capacitación no tiene nada ejecutado, su total es el costo publicado.
"""
from decimal import Decimal
from itertools import groupby

from .models import GastoCapacitacion


# Descripción con la que la consola guarda el costo publicado.
DESCRIPCION_COSTO_PUBLICADO = 'Costo Publicado Institucional'


def _es_descripcion_institucional(gasto):
    return (gasto.descripcion or '').strip().casefold() == DESCRIPCION_COSTO_PUBLICADO.casefold()


def gasto_documentado(gasto):
    """Tiene comprobante o una descripción propia: es un gasto real, no una cifra de la consola.

    La descripción institucional solo es de la consola en «Otro», el rubro del costo publicado.
    """
    return bool((gasto.numero_comprobante or '').strip()
                or ((gasto.descripcion or '').strip()
                    and not (gasto.rubro == 'Otro' and _es_descripcion_institucional(gasto))))


def es_copia_del_costo_publicado(gasto):
    """Gasto «Otro» cuyo ejecutado solo repite el costo publicado y por eso no se suma.

    Es el que guardan la consola y el Excel: importes iguales, sin documentar y en Planificado. Con
    la descripción institucional también vale en Ejecutado, como lo guardan los datos de ejemplo.
    Cualquier otro «Otro», incluido el cancelado o comprometido, es un gasto real.
    """
    return (gasto.rubro == 'Otro' and gasto.monto_ejecutado == gasto.monto_planificado
            and not gasto_documentado(gasto)
            and (gasto.estado == 'Planificado'
                 or (gasto.estado == 'Ejecutado' and _es_descripcion_institucional(gasto))))


def editable_como_costo_publicado(gasto):
    """Registro «Otro» del costo publicado, el único que la consola puede cambiar o quitar.

    Es la copia que guardan la consola y el Excel, o uno en Planificado con la descripción
    institucional y nada ejecutado. Cualquier otro puede ser un gasto real y se edita en Django Admin.
    """
    return gasto.estado == 'Planificado' and (
        es_copia_del_costo_publicado(gasto)
        or (gasto.rubro == 'Otro' and not gasto.monto_ejecutado and _es_descripcion_institucional(gasto)
            and not gasto_documentado(gasto)))


def total_invertido(gastos):
    """Total de una capacitación a partir de sus gastos."""
    gastos = list(gastos)
    ejecutado = sum((g.monto_ejecutado for g in gastos if not es_copia_del_costo_publicado(g)), Decimal('0.00'))
    return ejecutado or sum((g.monto_planificado for g in gastos if g.rubro == 'Otro'), Decimal('0.00'))


def total_invertido_institucional():
    """Suma del total invertido de todas las capacitaciones, en una sola consulta."""
    gastos = GastoCapacitacion.objects.only(
        'capacitacion_id', 'rubro', 'monto_planificado', 'monto_ejecutado', 'estado', 'numero_comprobante',
        'descripcion').order_by('capacitacion_id')
    return sum((total_invertido(grupo) for _, grupo in groupby(gastos, key=lambda g: g.capacitacion_id)),
               Decimal('0.00'))
