"""Altas simultáneas de facultades. Solo PostgreSQL: SQLite no tiene bloqueo por fila (se ejecuta en CI)."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.test import Client, TransactionTestCase
from django.urls import reverse

from apps.capacitaciones import views
from apps.capacitaciones.entrada_pif import CAMPOS_MONTOS_ENTRADA_PIF
from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.services.excel_pif import ENCABEZADOS_REGISTRO
from apps.core.tests_codigos_postgres import esperar_backend_bloqueado

from .codigos_proyecto import esperar_turno_de_alta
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

    def otro_espera(self, pid):
        # Desde otra conexión: dentro de una transacción pg_stat_activity no se actualiza.
        def mirar():
            try:
                return esperar_backend_bloqueado(pid)
            finally:
                connection.close()

        with ThreadPoolExecutor(1) as hilo:
            return hilo.submit(mirar).result()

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

    def test_renombrar_espera_a_quien_esta_asignando_o_editando(self):
        norte, sur = 'Facultad de Norte', 'Facultad de Sur'
        facultad = Facultad.objects.create(codigo='FN', nombre=norte)
        editar = reverse('core:catalogo_crud', args=['facultad', 'editar'])
        clientes = self.cliente(), self.cliente()

        def renombrar(cliente, nombre):
            try:
                cliente.post(editar, {'id': facultad.pk, 'codigo': 'FN', 'nombre': nombre, 'activo': 'on'})
            finally:
                connection.close()

        # Mientras se asigna «Norte», el cambio de nombre espera.
        with transaction.atomic():
            self.assertEqual(BuscadorFacultades().obtener(norte), facultad)
            hilo = threading.Thread(target=renombrar, args=(clientes[0], sur))
            hilo.start()
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_backend_pid()')
                pid = cursor.fetchone()[0]
            self.assertTrue(self.otro_espera(pid))
            self.assertEqual(Facultad.objects.get().nombre, norte)
        hilo.join(15)
        self.assertEqual(Facultad.objects.get().nombre, sur)

        # Quien guarda después con el nombre anterior no deja dos «Norte».
        with transaction.atomic():
            esperar_turno_de_alta()
            hilo = threading.Thread(target=renombrar, args=(clientes[1], sur))
            hilo.start()
            self.assertTrue(self.otro_espera(pid))
            Facultad.objects.filter(pk=facultad.pk).update(nombre=norte)
            Facultad.objects.create(codigo='FS', nombre=sur)
        hilo.join(15)
        self.assertCountEqual(Facultad.objects.values_list('nombre', flat=True), [norte, sur])

    def test_borrar_una_facultad_mientras_se_cambia_en_un_curso(self):
        url, editor = reverse('capacitaciones:guardar_pif'), self.cliente()
        base = {'nombre_evento': 'Evento', 'fecha_inicio': '2026-04-02', 'tipo': 'Taller',
                'modalidad': 'Virtual', 'area': 'Especialidad'}
        respuesta = editor.post(url, {**base, 'unidades': NOMBRES[0]}, content_type='application/json')
        self.assertEqual(respuesta.status_code, 200)
        cap, vieja = Capacitacion.objects.get(), Facultad.objects.get()
        vias = {
            'panel': (reverse('core:catalogo_crud', args=['facultad', 'eliminar']), {'id': vieja.pk}),
            'admin': (reverse('admin:catalogos_facultad_delete', args=[vieja.pk]), {'post': 'yes'}),
            'accion': (reverse('admin:catalogos_facultad_changelist'),
                       {'action': 'delete_selected', '_selected_action': str(vieja.pk), 'post': 'yes'}),
        }
        alta, con_tabla, salida = BuscadorFacultades._alta, threading.Event(), {}

        def alta_y_espera(buscador, nombre):
            # La edición ya tiene la tabla de facultades: espera a que el borrado quede detenido.
            con_tabla.set()
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_backend_pid()')
                self.otro_espera(cursor.fetchone()[0])
            return alta(buscador, nombre)

        def enviar(nombre, cliente, *args, **kwargs):
            try:
                salida[nombre] = cliente.post(*args, **kwargs).status_code
            finally:
                connection.close()

        for via, (borrar, datos) in vias.items():
            with self.subTest(via=via):
                con_tabla.clear()
                Facultad.objects.exclude(pk=vieja.pk).delete()
                vieja.save(force_insert=not Facultad.objects.filter(pk=vieja.pk).exists())
                cap.facultades.set([vieja])
                borrador = self.cliente()
                editor.raise_request_exception = borrador.raise_request_exception = False
                with patch.object(BuscadorFacultades, '_alta', alta_y_espera):
                    hilos = [threading.Thread(target=enviar, args=('editar', editor, url, {
                        **base, 'id': str(cap.pk), 'unidades': NOMBRES[1]}), kwargs={'content_type': 'application/json'})]
                    hilos[0].start()
                    self.assertTrue(con_tabla.wait(15))
                    hilos.append(threading.Thread(target=enviar, args=('borrar', borrador, borrar, datos)))
                    hilos[1].start()
                    for hilo in hilos:
                        hilo.join(30)
                self.assertEqual(salida, {'editar': 200, 'borrar': 302})
                self.assertEqual(cap.facultades.get().nombre, NOMBRES[1])
                self.assertFalse(Facultad.objects.filter(pk=vieja.pk).exists())

    def test_editar_con_y_sin_montos_a_la_vez_no_se_interbloquea(self):
        url, cliente, otro = reverse('capacitaciones:guardar_pif'), self.cliente(), self.cliente()
        base = {'nombre_evento': 'Evento', 'fecha_inicio': '2026-04-02', 'unidades': NOMBRES[0],
                'tipo': 'Taller', 'modalidad': 'Virtual', 'area': 'Especialidad'}
        self.assertEqual(cliente.post(url, base, content_type='application/json').status_code, 200)
        cap = Capacitacion.objects.get()
        bloquear, con_fila, salida = views.bloquear_capacitacion, threading.Event(), {}

        def bloquear_y_avisar(*args):
            # La primera edición retiene la capacitación hasta que la otra espera un bloqueo.
            obj = bloquear(*args)
            if not con_fila.is_set():
                con_fila.set()
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()')
                    self.otro_espera(cursor.fetchone()[0])
            return obj

        def editar(nombre, quien, datos):
            try:
                salida[nombre] = quien.post(url, {**base, 'id': str(cap.pk), **datos}, content_type='application/json')
            finally:
                connection.close()

        montos = {campo: '0' for campo in CAMPOS_MONTOS_ENTRADA_PIF}
        cliente.raise_request_exception = otro.raise_request_exception = False
        with patch.object(views, 'bloquear_capacitacion', bloquear_y_avisar):
            hilos = [threading.Thread(target=editar, args=('con', cliente, montos))]
            hilos[0].start()
            self.assertTrue(con_fila.wait(15))
            hilos.append(threading.Thread(target=editar, args=('sin', otro, {})))
            hilos[1].start()
            for hilo in hilos:
                hilo.join(30)
        self.assertEqual({n: r.status_code for n, r in salida.items()}, {'con': 200, 'sin': 200},
                         [r.content for r in salida.values()])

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
