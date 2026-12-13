"""Regla única del total invertido: la usan la Consola PIF, el Excel y el Dashboard.

Suma todo lo ejecutado, en cualquier estado (también los gastos cancelados, por decisión
institucional). Si una capacitación no tiene nada ejecutado, su total es el costo publicado.
"""
from decimal import Decimal
from itertools import groupby

from .models import GastoCapacitacion


def es_copia_del_costo_publicado(gasto):
    """En «Otro» con planificado y ejecutado iguales, el ejecutado solo repite el costo publicado."""
    return gasto.rubro == 'Otro' and gasto.monto_ejecutado == gasto.monto_planificado


def total_invertido(gastos):
    """Total de una capacitación a partir de sus gastos."""
    gastos = list(gastos)
    ejecutado = sum((g.monto_ejecutado for g in gastos if not es_copia_del_costo_publicado(g)), Decimal('0.00'))
    return ejecutado or sum((g.monto_planificado for g in gastos if g.rubro == 'Otro'), Decimal('0.00'))


def total_invertido_institucional():
    """Suma del total invertido de todas las capacitaciones, en una sola consulta."""
    gastos = (GastoCapacitacion.objects.only('capacitacion_id', 'rubro', 'monto_planificado', 'monto_ejecutado')
              .order_by('capacitacion_id'))
    return sum((total_invertido(grupo) for _, grupo in groupby(gastos, key=lambda g: g.capacitacion_id)),
               Decimal('0.00'))
