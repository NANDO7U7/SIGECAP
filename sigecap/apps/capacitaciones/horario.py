"""Cálculo del horario de una capacitación: sesiones, fecha de fin y texto descriptivo.

Las reglas son las de la maqueta SIGECAP sencillo:

- La primera sesión es la fecha de inicio.
- Con frecuencia semanal, cada sesión cae siete días después de la anterior.
- Con frecuencia diaria, las sesiones siguen en días hábiles: se saltan sábado y domingo.
- Hay tantas sesiones como hagan falta para cubrir las horas totales. La última puede ser más corta.
"""
from datetime import date, datetime, time, timedelta
from math import ceil

DIARIA = 'Diaria'
SEMANAL = 'Semanal'
FRECUENCIAS = [(SEMANAL, 'Semanal'), (DIARIA, 'Diaria')]

MAX_HORAS_POR_SESION = 12
MAX_SESIONES = 1000


def horas_sesion(horas, por_sesion):
    """Horas de una sesión completa: nunca más que las horas totales."""
    return max(1, min(int(por_sesion), int(horas)))


def numero_sesiones(horas, por_sesion):
    return max(1, ceil(int(horas) / horas_sesion(horas, por_sesion)))


def sesiones(fecha_inicio, horas, por_sesion, frecuencia):
    """Lista de fechas de cada sesión, empezando por fecha_inicio."""
    n = min(numero_sesiones(horas, por_sesion), MAX_SESIONES)
    fechas = [fecha_inicio]
    dia = fecha_inicio
    paso = timedelta(days=7 if frecuencia == SEMANAL else 1)
    while len(fechas) < n:
        dia += paso
        if frecuencia != SEMANAL and dia.weekday() >= 5:
            continue
        fechas.append(dia)
    return fechas


def fecha_fin(fecha_inicio, horas, por_sesion, frecuencia):
    return sesiones(fecha_inicio, horas, por_sesion, frecuencia)[-1]


def hora_fin(hora_inicio, horas):
    """Hora en que termina una sesión de `horas` horas que empieza a `hora_inicio`."""
    return (datetime.combine(date(2000, 1, 1), hora_inicio) + timedelta(hours=horas)).time()


def pasa_de_medianoche(hora_inicio, horas):
    minutos = hora_inicio.hour * 60 + hora_inicio.minute + int(horas) * 60
    return minutos > 24 * 60


def formato_hora(valor):
    return f'{valor.hour}:{valor.minute:02d}'


def _cuenta(n, singular, plural):
    return f'{n} {singular if n == 1 else plural}'


def texto(horas, por_sesion, frecuencia, hora_inicio):
    """Texto como «3 sesiones diarias (2 de 8 horas y la última de 4 horas), de 8:00 a 16:00»."""
    hs = horas_sesion(horas, por_sesion)
    n = numero_sesiones(horas, por_sesion)
    ultima = int(horas) - hs * (n - 1)
    partes = [_cuenta(n, 'sesión', 'sesiones')]
    if n > 1:
        partes.append('semanales' if frecuencia == SEMANAL else 'diarias')
    if n > 1 and ultima != hs:
        partes.append(
            f'({n - 1} de {_cuenta(hs, "hora", "horas")} y la última de {_cuenta(ultima, "hora", "horas")})'
        )
    else:
        partes.append(f'de {_cuenta(hs, "hora", "horas")}')
    if hora_inicio is None:
        return ' '.join(partes)
    fin = time(23, 59) if pasa_de_medianoche(hora_inicio, hs) else hora_fin(hora_inicio, hs)
    return f'{" ".join(partes)}, de {formato_hora(hora_inicio)} a {formato_hora(fin)}'
