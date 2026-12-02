from decimal import Decimal, ROUND_HALF_UP


USD_EXCEL_FORMAT = '"$"#,##0.00;-"$"#,##0.00'


def format_usd(value):
    amount = Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    sign = '-' if amount < 0 else ''
    return f'{sign}${abs(amount):,.2f}'
