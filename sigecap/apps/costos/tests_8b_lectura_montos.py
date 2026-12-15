"""Tarea 8b: regresiones de los hallazgos importantes de la auditoría de 976e989.

Importes fuera de rango, gastos que el Excel no puede reimportar y lecturas de montos sin
`costos.view_gastocapacitacion`.
"""
import json
from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from apps.capacitaciones.entrada_pif import CAMPOS_MONTOS_ENTRADA_PIF
from apps.capacitaciones.models import Capacitacion
from apps.catalogos.models import Proyecto

from .tests_8b_bloqueantes import HONORARIOS, MATERIALES
from .tests_8b_importantes import CERTIFICACION, BaseConsola

ESCRITURA = tuple(f'costos.{accion}_gastocapacitacion' for accion in ('add', 'change', 'delete'))


class BaseLectura(BaseConsola):
    def usuario(self, nombre, *permisos):
        user = User.objects.create_user(nombre)
        for permiso in permisos:
            app_label, codename = permiso.split('.', 1)
            user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
        self.client.force_login(user)
        return user

    def enviar(self, **datos):
        payload = {'id': str(self.cap.pk), 'nombre_evento': 'Renombrado', 'codigo_proyecto': 'IGA004', **datos}
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                        content_type='application/json')
        return response, [q['sql'] for q in ctx.captured_queries]


class ImportesFueraDeRangoTests(BaseLectura):
    def test_importe_desmesurado_responde_400(self):
        self.gasto(HONORARIOS, 10, 10)
        antes = self.foto()
        self.client.force_login(self.admin)
        ceros = dict.fromkeys(CAMPOS_MONTOS_ENTRADA_PIF, 0)
        for valor in ('1e999999', '1e30', '9' * 40, 10 ** 4000, '-1e999999', '1e-999999'):
            for originales in ({**ceros, 'inv_honorarios': valor}, {**ceros, 'inv_honorarios': 10}, None):
                with self.subTest(valor=str(valor)[:12], originales=originales is not None):
                    extra = {} if originales is None else {'montos_originales': originales}
                    response, _ = self.enviar(**{**ceros, 'inv_honorarios': valor}, **extra)
                    self.assertEqual(response.status_code, 400, response.content[:200])
                    self.assertEqual(self.foto(), antes)

    def test_exponente_fuera_del_rango_decimal_responde_400(self):
        self.gasto(HONORARIOS, 10, 10)
        antes = self.foto()
        self.client.force_login(self.admin)
        for numero in ('1e99999999999999999999', '-1e99999999999999999999', '1e-99999999999999999999'):
            for plantilla in ('{"id":"%s","nombre_evento":"X","inv_honorarios":%s}',
                              '{"id":"%s","nombre_evento":"X","horas_totales":%s}'):
                with self.subTest(numero=numero, plantilla=plantilla):
                    response = self.client.post(reverse('capacitaciones:guardar_pif'), plantilla % (self.cap.pk, numero),
                                                content_type='application/json')
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertEqual(self.foto(), antes)

    def test_la_suma_de_historicos_sobre_el_limite_sigue_siendo_valida(self):
        for _ in range(3):
            self.gasto(HONORARIOS, '9999999999.99', '9999999999.99')
        self.assertEqual(self.guardar(inv_materiales=5).status_code, 200)


class ReimportarExcelTests(BaseLectura):
    def reimportar(self):
        self.client.force_login(self.admin)
        libro = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        contenido = b''.join(libro.streaming_content) if libro.streaming else libro.content
        response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                    {'excel_file': SimpleUploadedFile('pif.xlsx', contenido)})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_avisa_de_los_gastos_que_el_excel_no_desglosa(self):
        self.gasto('Otro', 100, 150)
        self.gasto(CERTIFICACION, 80, 75)
        self.gasto(HONORARIOS, 20, 20)
        datos = self.reimportar()
        self.assertEqual(datos['imported_count'], 1)
        self.assertIn('fila 2', datos['advertencia'])
        self.assertIn('TOTAL', datos['advertencia'])
        self.assertIn(datos['advertencia'], datos['message'])

    def libro(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        return load_workbook(BytesIO(b''.join(response.streaming_content) if response.streaming else response.content))

    def importar(self, libro):
        salida = BytesIO()
        libro.save(salida)
        response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                    {'excel_file': SimpleUploadedFile('pif.xlsx', salida.getvalue())})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_avisa_aunque_el_gasto_no_supere_el_costo_publicado(self):
        for ejecutado in (75, 500, 501):
            with self.subTest(ejecutado=ejecutado):
                Capacitacion.objects.exclude(pk=self.cap.pk).delete()
                self.cap.gastos.all().delete()
                self.gasto('Otro', 500, 500)
                self.gasto(CERTIFICACION, 0, ejecutado)
                self.assertIn('fila 2', self.reimportar()['advertencia'])

    def test_el_excel_detalla_los_gastos_sin_columna(self):
        self.gasto(CERTIFICACION, 80, 75, descripcion='=HYPERLINK("http://x")', numero_comprobante='F-3')
        self.gasto('Otro', 100, 150, descripcion='Imprenta')
        self.gasto(MATERIALES, 5, 5)
        hoja = self.libro()['Gastos sin columna']
        filas = sorted(tuple(c.value for c in fila)[2:-1] for fila in hoja.iter_rows(min_row=2))
        self.assertEqual(filas, [(CERTIFICACION, 80, 75, 'Ejecutado', 'F-3', '\'=HYPERLINK("http://x")'),
                                 ('Otro', 100, 150, 'Ejecutado', None, 'Imprenta')])

    def test_la_hoja_solo_existe_si_hace_falta_y_con_permiso(self):
        self.gasto(HONORARIOS, 20, 20)
        self.gasto('Otro', 500, 500)
        self.assertNotIn('Gastos sin columna', self.libro().sheetnames)
        self.gasto(CERTIFICACION, 80, 75)
        self.assertIn('Gastos sin columna', self.libro().sheetnames)
        self.usuario('l_exporta', 'capacitaciones.view_capacitacion')
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        contenido = b''.join(response.streaming_content) if response.streaming else response.content
        self.assertNotIn('Gastos sin columna', load_workbook(BytesIO(contenido)).sheetnames)

    def test_el_aviso_identifica_todas_las_filas_aunque_cambie_el_orden(self):
        self.gasto('Otro', 500, 500)
        self.gasto(CERTIFICACION, 0, 75)
        libro = self.libro()
        registro = libro['Registro']
        original = [c.value for c in registro[2]]
        registro.delete_rows(2)
        sin_gasto = [*original[:5], 'Otro evento', *original[6:21], 500, *original[22:]]
        for numero in range(2, 18):
            registro.append(sin_gasto if numero in (2, 15) else original)
        datos = self.importar(libro)
        self.assertEqual(datos['imported_count'], 16)
        self.assertIn('las filas 3-14, 16-17 ', datos['advertencia'])

    def test_una_hoja_de_detalle_alterada_no_rompe_la_importacion(self):
        self.gasto(CERTIFICACION, 0, 75)
        libro = self.libro()
        hoja = libro['Gastos sin columna']
        hoja.append([None, 5, None, 'x'])
        hoja.append([])
        self.assertEqual(self.importar(libro)['imported_count'], 1)

    def test_sin_gastos_ocultos_no_hay_aviso(self):
        for gastos in ([(HONORARIOS, '20.10', '20.10'), ('Otro', 500, 500)], [('Otro', 500, 500)],
                       [(HONORARIOS, '0.10', '0.10'), ('Materiales y Didácticos', '0.20', '0.20')], []):
            with self.subTest(gastos=gastos):
                Capacitacion.objects.exclude(pk=self.cap.pk).delete()
                self.cap.gastos.all().delete()
                for gasto in gastos:
                    self.gasto(*gasto)
                self.assertEqual(self.reimportar()['advertencia'], '')


class CambioDeProyectoSinPermisoTests(BaseLectura):
    def setUp(self):
        super().setUp()
        Proyecto.objects.create(codigo='PRY-2', nombre='Destino')

    def test_la_respuesta_no_revela_si_se_supera_el_limite(self):
        self.usuario('l_editor', 'capacitaciones.change_capacitacion')
        respuestas = []
        for monto in ('1000000.01', '1000000.00', '5.00'):
            self.cap.gastos.all().delete()
            self.gasto(HONORARIOS, monto, monto)
            response, consultas = self.enviar(codigo_proyecto='PRY-2')
            respuestas.append((response.status_code, response.content))
            self.assertEqual([q for q in consultas if 'monto_' in q], [])
        self.assertEqual(respuestas[0][0], 400)
        self.assertEqual(len(set(respuestas)), 1)
        self.cap.refresh_from_db()
        self.assertEqual((self.cap.nombre, self.cap.proyecto_id), ('Original', self.proyecto.pk))

    def test_sin_gastos_o_sin_cambiar_de_proyecto_se_guarda(self):
        self.usuario('l_editor2', 'capacitaciones.change_capacitacion')
        self.gasto(HONORARIOS, 5, 5)
        self.assertEqual(self.enviar()[0].status_code, 200)
        self.cap.gastos.all().delete()
        self.assertEqual(self.enviar(codigo_proyecto='PRY-2')[0].status_code, 200)

    def test_con_permiso_solo_se_bloquea_el_historico(self):
        self.usuario('l_financiero', 'capacitaciones.change_capacitacion', 'costos.view_gastocapacitacion')
        self.gasto(HONORARIOS, '1000000.01', '1000000.01')
        self.assertEqual(self.enviar(codigo_proyecto='PRY-2')[0].status_code, 400)
        self.cap.gastos.all().delete()
        self.gasto(HONORARIOS, '1000000.00', '1000000.00')
        self.assertEqual(self.enviar(codigo_proyecto='PRY-2')[0].status_code, 200)


class EscrituraSinLecturaTests(BaseLectura):
    """Editar montos exige poder verlos: sin lectura, el servidor no los consulta."""

    def test_la_consola_rechaza_los_montos_sin_consultarlos(self):
        self.gasto(HONORARIOS, 5, 5)
        antes = self.foto()
        self.usuario('l_escribe', 'capacitaciones.change_capacitacion', 'capacitaciones.view_capacitacion', *ESCRITURA)
        response, consultas = self.enviar(**dict.fromkeys(CAMPOS_MONTOS_ENTRADA_PIF, 1))
        self.assertEqual(response.status_code, 403)
        self.assertEqual([q for q in consultas if 'gastos_capacitaciones' in q], [])
        self.assertEqual(self.foto(), antes)
        perfil = self.client.get(reverse('capacitaciones:sistema_gestion'))
        self.assertEqual(perfil.status_code, 200)
        self.assertEqual(self.enviar()[0].status_code, 200)  # lo demás sí se edita

    def test_el_panel_no_lee_ni_cambia_el_presupuesto(self):
        user = self.usuario('l_panel', 'catalogos.change_proyecto', *ESCRITURA)
        User.objects.filter(pk=user.pk).update(is_staff=True)
        url = reverse('core:catalogo_crud', args=['proyecto', 'editar'])
        datos = {'id': str(self.proyecto.pk), 'codigo': 'IGA004', 'nombre': 'Nuevo nombre', 'activo': 'on'}
        with CaptureQueriesContext(connection) as ctx:
            con_monto = self.client.post(url, {**datos, 'presupuesto_asignado': '10'})
            sin_monto = self.client.post(url, datos)
        self.assertEqual((con_monto.status_code, sin_monto.status_code), (403, 302))
        self.assertEqual([q['sql'] for q in ctx.captured_queries if 'presupuesto_asignado' in q['sql']], [])
        self.proyecto.refresh_from_db()
        self.assertEqual((self.proyecto.nombre, self.proyecto.presupuesto_asignado),
                         ('Nuevo nombre', Decimal('7654321.09')))
