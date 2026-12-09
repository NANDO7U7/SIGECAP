"""Validación central de montos (gastos y presupuestos).

Se valida en la entrada (API PIF, Excel, catálogos y Django Admin), nunca con validadores
de modelo: así no hace falta migración y los registros históricos no cambian.

Reglas (decisiones D1 y D3 de la Tarea 8b): solo Decimal, sin pasar por float; se rechazan
bool, null, listas, diccionarios, texto no numérico, NaN, Infinity, negativos, más de dos
decimales y valores sobre el máximo. La cadena vacía equivale a cero (sin rubro).
"""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError

CENTAVO = Decimal('0.01')

# Máximos técnicos de las columnas: GastoCapacitacion (max_digits=12) y
# Proyecto/PresupuestoAnual (max_digits=14), ambos con 2 decimales. Evitan el desbordamiento
# en PostgreSQL; NO son el límite institucional.
MAXIMO_TECNICO_GASTO = Decimal('9999999999.99')
MAXIMO_TECNICO_PRESUPUESTO = Decimal('999999999999.99')

# D4 pendiente de confirmación de Fernando: mientras valga None solo rige el máximo técnico.
LIMITE_INSTITUCIONAL_GASTO = None
LIMITE_INSTITUCIONAL_PRESUPUESTO = None


def _maximo(tecnico, institucional):
    return tecnico if institucional is None else min(tecnico, institucional)


def maximo_gasto():
    return _maximo(MAXIMO_TECNICO_GASTO, LIMITE_INSTITUCIONAL_GASTO)


def maximo_presupuesto():
    return _maximo(MAXIMO_TECNICO_PRESUPUESTO, LIMITE_INSTITUCIONAL_PRESUPUESTO)


def validar_monto(valor, *, maximo, etiqueta='El monto'):
    """Convierte `valor` a Decimal con dos decimales o lanza ValidationError.

    Acepta int, Decimal, float finito (JSON) y texto numérico. La cadena vacía es cero.
    """
    if isinstance(valor, bool) or valor is None or not isinstance(valor, (int, float, Decimal, str)):
        raise ValidationError(f'{etiqueta} debe ser un número.')
    if isinstance(valor, str):
        valor = valor.strip()
        if valor == '':
            return Decimal('0.00')
    try:
        # str() de un float da su representación más corta ('10.15'), no la binaria.
        monto = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError):
        raise ValidationError(f'{etiqueta} debe ser un número.') from None
    if not monto.is_finite():
        raise ValidationError(f'{etiqueta} debe ser un número finito.')
    if monto < 0:
        raise ValidationError(f'{etiqueta} no puede ser negativo.')
    if monto > maximo:
        raise ValidationError(f'{etiqueta} supera el máximo permitido ({maximo}).')
    if monto != monto.quantize(CENTAVO):
        raise ValidationError(f'{etiqueta} admite como máximo dos decimales.')
    return monto.quantize(CENTAVO)
