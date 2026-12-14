"""Altas simultáneas de facultades. Solo PostgreSQL: SQLite no tiene bloqueo por fila (se ejecuta en CI)."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from django.db import connection, transaction
from django.test import TransactionTestCase

from .facultades import obtener_facultad
from .models import Facultad

NOMBRES = ('Facultad de Prueba Sintética', 'Facultad de Ejemplo Ficticio')


@unittest.skipUnless(connection.vendor == 'postgresql', 'Requiere PostgreSQL: SQLite no tiene bloqueo por fila.')
class AltasSimultaneasTests(TransactionTestCase):
    def test_dos_procesos_en_orden_inverso_no_duplican_ni_se_bloquean(self):
        salida = threading.Barrier(2, timeout=15)

        def alta(nombres):
            try:
                with transaction.atomic():
                    salida.wait()
                    return {obtener_facultad(nombre).pk for nombre in nombres}
            finally:
                connection.close()

        for _ in range(5):
            Facultad.objects.all().delete()
            with ThreadPoolExecutor(2) as hilos:
                uno, dos = hilos.map(alta, (NOMBRES, NOMBRES[::-1]))
            self.assertEqual(uno, dos)
            self.assertCountEqual(Facultad.objects.values_list('nombre', flat=True), NOMBRES)
