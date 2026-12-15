"""Cálculo del horario de una capacitación: sesiones, fecha de fin y texto descriptivo.

Las reglas son las de la maqueta SIGECAP sencillo:

- La primera sesión es la fecha de inicio.
- Con frecuencia semanal, cada sesión cae siete días después de la anterior.
- Con frecuencia diaria, las sesiones siguen en días hábiles: se saltan sábado y domingo.
- Hay tantas sesiones como hagan falta para cubrir las horas totales. La última puede ser más corta.
"""
import re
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


# --- Texto de la columna «Horario» del PIF (Excel y Consola PIF) ---------------------------------
# La plantilla PIF tiene una sola columna «Horario» de texto libre: no se añaden columnas. Se escribe
# como «Diaria, de 8:00 a 16:00, 8 horas por sesión» y se interpreta solo si el texto dice la
# frecuencia (semanal o diaria) y una hora de inicio. Un texto como «08:00-10:00», sin frecuencia,
# se guarda como antes: en las observaciones y sin calcular sesiones.

_FRECUENCIA = re.compile(r'\b(semanal(?:es|mente)?|diari[oa]s?|diariamente)\b', re.IGNORECASE)
_HORA = re.compile(r'(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?:\s*([ap])\.?\s*m\b\.?)?', re.IGNORECASE)
_POR_SESION = re.compile(r'(\d{1,2})\s*(?:h|hrs?|horas?)\.?\s*(?:por|/|x)\s*sesi[oó]n', re.IGNORECASE)
# Lo que el horario (una hora de inicio, una frecuencia y horas por sesión) no puede guardar: días
# concretos, «2 veces por semana», otras frecuencias. Con esto el texto se deja entero en las
# observaciones en vez de convertirlo en algo distinto («lunes y miércoles» en una sesión semanal).
_NO_REPRESENTABLE = re.compile(r'\b(?:veces|quincenal\w*|mensual\w*|altern\w*|intercalad\w*)\b', re.IGNORECASE)
# Días de la semana, completos o abreviados («lun.», «mié»). Índices de date.weekday().
_DIAS = re.compile(
    r'\b(?:(lun(?:es)?)|(mar(?:tes)?)|(mi[eé](?:rcoles)?)|(jue(?:ves)?)|(vie(?:rnes)?)|(s[aá]b(?:ados?)?)'
    r'|(dom(?:ingos?)?))\b\.?',
    re.IGNORECASE,
)


def texto_pif(frecuencia, hora_inicio, por_sesion, horas):
    hs = horas_sesion(horas, por_sesion)
    fin = hora_fin(hora_inicio, hs)
    return (f'{frecuencia}, de {formato_hora(hora_inicio)} a {formato_hora(fin)}, '
            f'{_cuenta(hs, "hora", "horas")} por sesión')


def _hora(coincidencia):
    hora, minuto, sufijo = int(coincidencia.group(1)), int(coincidencia.group(2)), coincidencia.group(3)
    if sufijo:
        if hora > 12 or hora == 0:
            return None
        hora = hora % 12 + (12 if sufijo.lower() == 'p' else 0)
    return time(hora, minuto)


def _dias(texto):
    return {next(i for i, grupo in enumerate(d.groups()) if grupo) for d in _DIAS.finditer(texto)}


def interpretar_texto_pif(texto, horas, dia_inicio=None):
    """(hora_inicio, frecuencia, horas_por_sesion) o None si el texto no describe un horario completo.

    `dia_inicio` es el date.weekday() de la fecha de inicio. Un día de la semana en el texto solo
    se admite si es semanal, es uno solo y coincide con él («Semanal los lunes» con inicio en
    lunes): el horario no guarda días, así que otro día o varios cambiarían las fechas.
    """
    texto = str(texto or '')
    frecuencia = _FRECUENCIA.search(texto)
    horas_encontradas = [_hora(h) for h in _HORA.finditer(texto)]
    if not frecuencia or not horas_encontradas or None in horas_encontradas[:2] or not horas:
        return None
    # Varios tramos, las dos frecuencias o días concretos: no cabe en un horario, no se adivina.
    frecuencias = {f.group(1).lower().startswith('seman') for f in _FRECUENCIA.finditer(texto)}
    if len(horas_encontradas) > 2 or len(frecuencias) > 1 or _NO_REPRESENTABLE.search(texto):
        return None
    frecuencia = SEMANAL if frecuencia.group(1).lower().startswith('seman') else DIARIA
    dias = _dias(texto)
    if dias and (frecuencia != SEMANAL or dias != {dia_inicio}):
        return None
    inicio = horas_encontradas[0]
    explicita = _POR_SESION.search(texto)
    por_rango = None
    if len(horas_encontradas) > 1:
        fin = horas_encontradas[1]
        minutos = (fin.hour * 60 + fin.minute) - (inicio.hour * 60 + inicio.minute)
        if minutos <= 0 or minutos % 60:
            return None
        por_rango = minutos // 60
    if explicita:
        por_sesion = int(explicita.group(1))
        # «de 8:00 a 10:00, 4 horas por sesión» se contradice: no se elige uno de los dos.
        if por_rango is not None and por_rango != por_sesion:
            return None
    else:
        por_sesion = por_rango if por_rango is not None else min(int(horas), 8)
    if not 1 <= por_sesion <= MAX_HORAS_POR_SESION:
        return None
    por_sesion = horas_sesion(horas, por_sesion)
    if pasa_de_medianoche(inicio, por_sesion):
        return None
    return inicio, frecuencia, por_sesion
