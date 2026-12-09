import re
import time

from django.db import OperationalError, connection, transaction
from django.db.models import F
from django.utils import timezone

from .models import ContadorCodigo

MAX_REINTENTOS = 10


def anio_desde_fecha(valor):
    """Extrae el año de 4 dígitos de una fecha o devuelve el año actual."""
    texto = str(valor or '')[:4]
    return int(texto) if texto.isdigit() else timezone.now().year


def _maximo_existente(model, field, prefix):
    """Obtiene el mayor sufijo numérico existente para el prefijo dado."""
    mayor = 0
    pattern = re.compile(rf'^{re.escape(prefix)}([0-9]+)$')
    values = model.objects.filter(**{f'{field}__startswith': prefix}).values_list(field, flat=True)
    for codigo in values.iterator():
        match = pattern.fullmatch(codigo)
        if match:
            mayor = max(mayor, int(match.group(1)))
    return mayor


def _siguiente_valor_contador(prefijo, anio_clave, model, field, format_prefix):
    """
    Bloquea y avanza el contador de forma segura en PostgreSQL y SQLite.
    En PostgreSQL utiliza SELECT ... FOR UPDATE; en SQLite toma bloqueo de escritura antes de leer.
    """
    for intento in range(MAX_REINTENTOS):
        try:
            with transaction.atomic():
                if connection.vendor == 'sqlite':
                    ContadorCodigo.objects.filter(prefijo=prefijo, anio=anio_clave).update(
                        ultimo_valor=F('ultimo_valor')
                    )
                ContadorCodigo.objects.get_or_create(
                    prefijo=prefijo,
                    anio=anio_clave,
                    defaults={'ultimo_valor': _maximo_existente(model, field, format_prefix)},
                )
                contador = (
                    ContadorCodigo.objects.select_for_update()
                    .get(prefijo=prefijo, anio=anio_clave)
                )
                actual = max(
                    contador.ultimo_valor,
                    _maximo_existente(model, field, format_prefix),
                )
                siguiente = actual + 1
                contador.ultimo_valor = siguiente
                contador.save(update_fields=['ultimo_valor'])
                return siguiente
        except OperationalError as error:
            mensaje = str(error).lower()
            if 'locked' not in mensaje and 'busy' not in mensaje:
                raise
            if connection.in_atomic_block:
                raise
            time.sleep(0.02 * (intento + 1))
    raise OperationalError('No se pudo bloquear el contador de códigos tras varios intentos simultáneos.')


def previsualizar_codigo_capacitacion(anio=None):
    """Calcula el siguiente código de capacitación sin consumir ni modificar el contador."""
    from apps.capacitaciones.models import Capacitacion

    anio_val = int(anio) if anio is not None else timezone.now().year
    format_prefix = f'CAP-{anio_val}-'
    contador = ContadorCodigo.objects.filter(prefijo='CAP', anio=anio_val).first()
    ultimo_contador = contador.ultimo_valor if contador else 0
    actual = max(ultimo_contador, _maximo_existente(Capacitacion, 'codigo', format_prefix))
    return f'{format_prefix}{actual + 1:03d}'


def siguiente_codigo_capacitacion(anio=None):
    """Genera y consume el siguiente código correlativo por año para Capacitacion (CAP-{año}-{NNN})."""
    from apps.capacitaciones.models import Capacitacion

    anio_val = int(anio) if anio is not None else timezone.now().year
    format_prefix = f'CAP-{anio_val}-'
    siguiente = _siguiente_valor_contador('CAP', anio_val, Capacitacion, 'codigo', format_prefix)
    return f'{format_prefix}{siguiente:03d}'


def siguiente_codigo_persona():
    """Genera y consume el siguiente código correlativo para Persona autogenerada (DOC-{NNNN})."""
    from apps.personas.models import Persona

    format_prefix = 'DOC-'
    siguiente = _siguiente_valor_contador('DOC', 0, Persona, 'codigo_empleado', format_prefix)
    return f'{format_prefix}{siguiente:04d}'
