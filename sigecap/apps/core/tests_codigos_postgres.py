"""Concurrencia real del contador de códigos en PostgreSQL.

SQLite serializa todas las escrituras de la base, así que no puede demostrar que
SELECT ... FOR UPDATE bloquea la fila del contador. Estas pruebas abren conexiones
independientes (una por hilo) contra PostgreSQL y se saltan con cualquier otro motor.
Se ejecutan en CI con --settings=sigecap.ci_settings.
"""
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from django.db import connection, transaction
from django.test import TransactionTestCase

from .codigos import siguiente_codigo_capacitacion, siguiente_codigo_persona
from .models import ContadorCodigo

ESPERA = 15  # segundos; generoso para runners de CI lentos


def en_conexion_propia(funcion):
    """Ejecuta `funcion` en el hilo actual con su propia conexión y la cierra al terminar."""
    def envoltura(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        finally:
            connection.close()
    return envoltura


def esperar_backend_bloqueado(pid_excluido, limite=ESPERA):
    """Devuelve True cuando otra conexión espera un bloqueo de fila (wait_event_type = 'Lock')."""
    fin = time.monotonic() + limite
    with connection.cursor() as cursor:
        while time.monotonic() < fin:
            cursor.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> %s AND wait_event_type = 'Lock'",
                [pid_excluido],
            )
            if cursor.fetchone()[0]:
                return True
            time.sleep(0.05)
    return False


@unittest.skipUnless(connection.vendor == 'postgresql', 'Requiere PostgreSQL: SQLite no tiene bloqueo por fila.')
class ContadorCodigosPostgresTests(TransactionTestCase):

    def test_segunda_conexion_espera_el_bloqueo_y_no_repite_codigo(self):
        # El contador ya existe: así la espera solo puede deberse a SELECT ... FOR UPDATE.
        ContadorCodigo.objects.create(prefijo='CAP', anio=2030, ultimo_valor=0)
        resultados, errores = {}, []
        a_tiene_bloqueo, liberar_a, b_termino = threading.Event(), threading.Event(), threading.Event()
        pid_a = {}

        @en_conexion_propia
        def conexion_a():
            try:
                with transaction.atomic():
                    resultados['a'] = siguiente_codigo_capacitacion(2030)
                    with connection.cursor() as cursor:
                        cursor.execute('SELECT pg_backend_pid()')
                        pid_a['pid'] = cursor.fetchone()[0]
                    a_tiene_bloqueo.set()
                    # Mantiene la transacción abierta (y la fila bloqueada) hasta recibir la orden.
                    liberar_a.wait(ESPERA)
            except Exception as error:  # noqa: BLE001 — se reporta en el hilo principal
                errores.append(error)
                a_tiene_bloqueo.set()

        @en_conexion_propia
        def conexion_b():
            try:
                resultados['b'] = siguiente_codigo_capacitacion(2030)
            except Exception as error:  # noqa: BLE001
                errores.append(error)
            finally:
                b_termino.set()

        hilo_a = threading.Thread(target=conexion_a)
        hilo_b = threading.Thread(target=conexion_b)
        hilo_a.start()
        try:
            self.assertTrue(a_tiene_bloqueo.wait(ESPERA), 'La conexión A no llegó a tomar el contador.')
            self.assertEqual(errores, [])
            hilo_b.start()

            # B debe quedar bloqueada por PostgreSQL mientras A no confirme.
            self.assertTrue(esperar_backend_bloqueado(pid_a['pid']), 'La conexión B no esperó el bloqueo de fila.')
            self.assertFalse(b_termino.is_set(), 'B obtuvo código sin esperar a que A confirmara.')
        finally:
            liberar_a.set()
            hilo_a.join(ESPERA)
            if hilo_b.ident is not None:  # solo si llegó a arrancar
                hilo_b.join(ESPERA)

        self.assertEqual(errores, [])
        self.assertEqual(resultados, {'a': 'CAP-2030-001', 'b': 'CAP-2030-002'})
        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=2030).ultimo_valor, 2)

    def test_muchas_conexiones_simultaneas_generan_codigos_unicos_y_correlativos(self):
        hilos, por_hilo = 8, 5
        barrera = threading.Barrier(hilos)

        @en_conexion_propia
        def generar(indice):
            barrera.wait(ESPERA)
            if indice % 2:
                return [siguiente_codigo_persona() for _ in range(por_hilo)]
            return [siguiente_codigo_capacitacion(2031) for _ in range(por_hilo)]

        with ThreadPoolExecutor(max_workers=hilos) as executor:
            lotes = list(executor.map(generar, range(hilos)))

        total = hilos // 2 * por_hilo
        cap = sorted(codigo for lote in lotes for codigo in lote if codigo.startswith('CAP-'))
        doc = sorted(codigo for lote in lotes for codigo in lote if codigo.startswith('DOC-'))
        self.assertEqual(cap, [f'CAP-2031-{n:03d}' for n in range(1, total + 1)])
        self.assertEqual(doc, [f'DOC-{n:04d}' for n in range(1, total + 1)])
        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=2031).ultimo_valor, total)
        self.assertEqual(ContadorCodigo.objects.get(prefijo='DOC', anio=0).ultimo_valor, total)
