"""Validación central de montos (gastos y presupuestos).

Se valida en la entrada (API PIF, Excel, panel de administración y Django Admin), nunca con
validadores de modelo: así no hace falta migración y los registros históricos no cambian.

Reglas (decisiones D1, D3 y D4 de la Tarea 8b): solo Decimal, sin pasar por float; se rechazan
bool, null, listas, diccionarios, texto no numérico, NaN, Infinity, negativos, más de dos
decimales y valores sobre el límite institucional. La cadena vacía equivale a cero (sin rubro).
"""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError

CENTAVO = Decimal('0.01')

# D4: límite institucional por campo monetario individual (cada rubro de gasto, monto
# planificado, monto ejecutado, presupuesto de proyecto y presupuesto anual), en USD e
# inclusivo. No limita totales, sumas ni informes. Es menor que el máximo técnico de todas las
# columnas monetarias (DecimalField con 12 o 14 dígitos y 2 decimales), que no cambia.
MAX_MONTO_INSTITUCIONAL = Decimal('1000000.00')


def validar_monto(valor, *, etiqueta='El monto', actual=None):
    """Convierte `valor` a Decimal con dos decimales o lanza ValidationError.

    Acepta int, Decimal, float finito (JSON) y texto numérico. La cadena vacía es cero.
    `actual` es el importe ya guardado en el mismo campo: si se reenvía sin cambios, un
    registro histórico superior al límite no impide guardar el resto del formulario.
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
    if monto > MAX_MONTO_INSTITUCIONAL and (actual is None or monto != actual):
        raise ValidationError(f'{etiqueta} supera el máximo permitido ({MAX_MONTO_INSTITUCIONAL} USD).')
    try:
        redondeado = monto.quantize(CENTAVO)
    except InvalidOperation:  # más dígitos de los que admite el contexto decimal
        raise ValidationError(f'{etiqueta} supera el máximo permitido ({MAX_MONTO_INSTITUCIONAL} USD).') from None
    # Por escala, no por valor: «1.230» puede ser mil doscientos treinta con separador de miles.
    if monto.as_tuple().exponent < -2:
        raise ValidationError(f'{etiqueta} admite como máximo dos decimales.')
    return redondeado


def monto_guardado(form, campo):
    """Importe guardado de `campo` en la instancia que edita un ModelForm (None si es nueva)."""
    return getattr(form.instance, campo) if form.instance.pk else None


def historico_sin_traslado(form, campos_monto, campos_identidad):
    """Excepción D4 en un ModelForm: un importe histórico sobre el límite solo se conserva si
    el registro sigue siendo el mismo (no cambia de capacitación, rubro, proyecto o año)."""
    historicos = [campo for campo in campos_monto
                  if (form.cleaned_data.get(campo) or 0) > MAX_MONTO_INSTITUCIONAL]
    trasladados = [campo for campo in campos_identidad if campo in form.changed_data]
    if historicos and trasladados:
        raise ValidationError('Un importe histórico superior al límite institucional no se puede '
                              'trasladar a otro registro, rubro o proyecto.')
