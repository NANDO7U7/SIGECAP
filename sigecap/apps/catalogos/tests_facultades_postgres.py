"""Altas simultáneas de facultades. Solo PostgreSQL: SQLite no tiene bloqueo por fila (se ejecuta en CI)."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.test import Client, TransactionTestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.services.excel_pif import ENCABEZADOS_REGISTRO

from .facultades import BuscadorFacultades
from .models import AreaFormacion, Facultad, Proveedor, TipoModalidad
from .tests_facultades_por_nombre import fila, libro

NOMBRES = ('Facultad de Prueba Sintética', 'Facultad de Ejemplo Ficticio')


@unittest.skipUnless(connection.vendor == 'postgresql', 'Requiere PostgreSQL: SQLite no tiene bloqueo por fila.')
class AltasSimultaneasTests(TransactionTestCase):
    def a_la_vez(self, *acciones):
        salida = threading.Barrier(len(acciones), timeout=15)

        def ejecutar(accion):
            try:
                salida.wait()
                return accion()
            finally:
                connection.close()

        with ThreadPoolExecutor(len(acciones)) as hilos:
            return list(hilos.map(ejecutar, acciones))

    def cliente(self):
        cliente = Client()
        cliente.force_login(User.objects.get_or_create(
            username='admin_pg', defaults={'is_superuser': True, 'is_staff': True})[0])
        return cliente

    def test_dos_procesos_en_orden_inverso_no_duplican_ni_se_bloquean(self):
        def alta(nombres):
            with transaction.atomic():
                buscador = BuscadorFacultades()
                return {buscador.obtener(nombre).pk for nombre in nombres}

        for _ in range(5):
            Facultad.objects.all().delete()
            uno, dos = self.a_la_vez(lambda: alta(NOMBRES), lambda: alta(NOMBRES[::-1]))
            self.assertEqual(uno, dos)
            self.assertCountEqual(Facultad.objects.values_list('nombre', flat=True), NOMBRES)

    def test_consola_excel_y_panel_a_la_vez(self):
        consola, excel, panel = self.cliente(), self.cliente(), self.cliente()
        contenido = libro('Registro', ENCABEZADOS_REGISTRO, fila('Excel', NOMBRES[0]))
        for _ in range(5):
            for modelo in (Capacitacion, Facultad, TipoModalidad, AreaFormacion, Proveedor):
                modelo.objects.all().delete()
            respuestas = self.a_la_vez(
                lambda: consola.post(reverse('capacitaciones:guardar_pif'), {
                    'nombre_evento': 'Consola', 'fecha_inicio': '2026-04-02', 'unidades': NOMBRES[0],
                    'tipo': 'Taller', 'modalidad': 'Virtual', 'area': 'Especialidad',
                }, content_type='application/json'),
                lambda: excel.post(reverse('capacitaciones:importar_excel_pif'),
                                   {'excel_file': SimpleUploadedFile('p.xlsx', contenido)}),
                lambda: panel.post(reverse('core:catalogo_crud', args=['facultad', 'crear']),
                                   {'codigo': 'CAT', 'nombre': NOMBRES[0]}),
            )
            self.assertEqual([r.status_code for r in respuestas], [200, 200, 302])
            facultad = Facultad.objects.get()
            self.assertEqual({c.facultades.get() for c in Capacitacion.objects.all()}, {facultad})
            self.assertEqual(Capacitacion.objects.count(), 2)
