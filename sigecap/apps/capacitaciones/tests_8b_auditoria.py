"""Tarea 8b: hallazgos de las auditorías de 490272a y 0472ec0."""
import tempfile
from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest import skipUnless
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from openpyxl import load_workbook
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from apps.catalogos.codigos_proyecto import crear_proyecto
from apps.catalogos.models import Proyecto
from apps.costos.models import GastoCapacitacion, PresupuestoAnual
from apps.costos.totales import total_invertido

from . import views
from .models import Capacitacion, EncuestaSatisfaccion, Evidencia, Participacion
from .services import excel_pif
from .tests_8b_integridad import RUBRO, Base
from .services.excel_pif import _formulas_sin_resultado
from .tests_excel_pif import fila_registro, libro_registro

INSTITUCIONAL = 'Costo Publicado Institucional'
MATERIALES = 'Materiales y Didácticos'
CERTIFICACION = 'Certificación'
CEROS = {c: 0 for c in ('costo_publicado', 'inv_honorarios', 'inv_materiales', 'viaticos_alimentacion',
                        'gastos_transporte', 'gastos_alojamiento')}


class BaseGastos(Base):
    def otro_gasto(self, rubro, planificado, ejecutado, **extra):
        return GastoCapacitacion.objects.create(**{
            'capacitacion': self.cap, 'rubro': rubro, 'monto_planificado': planificado,
            'monto_ejecutado': ejecutado, 'estado': 'Ejecutado', **extra})

    def guardar_montos(self, **montos):
        return self.guardar_pif(id=str(self.cap.pk), codigo_proyecto='IGA004', **{**CEROS, **montos})


class CeroNoBorraGastosRealesTests(BaseGastos):
    def test_un_gasto_ejecutado_no_se_borra_desde_la_consola(self):
        casos = ((RUBRO, {}), (MATERIALES, {'descripcion': INSTITUCIONAL}), (RUBRO, {'estado': 'Planificado'}),
                 (MATERIALES, {'numero_comprobante': 'F-1'}), ('Otro', {}))
        for rubro, extra in casos:
            with self.subTest(rubro=rubro, extra=extra):
                self.cap.gastos.all().delete()
                gasto = self.otro_gasto(rubro, 200, 200, **extra)
                response = self.guardar_montos()
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn('administración de gastos', response.json()['message'])
                gasto.refresh_from_db()
                self.assertEqual(gasto.monto_ejecutado, 200)

    def test_guardados_sucesivos_no_pierden_el_planificado_ni_el_ejecutado(self):
        gasto = self.otro_gasto(RUBRO, 200, 100, numero_comprobante='F-1')
        for valor in (200, 150):
            self.assertEqual(self.guardar_montos(inv_honorarios=valor).status_code, 200)
            gasto.refresh_from_db()
            self.assertEqual((gasto.monto_planificado, gasto.monto_ejecutado), (200, valor))
        response = self.guardar_montos()  # tampoco con un planificado distinto
        self.assertEqual(response.status_code, 400, response.content)
        gasto.refresh_from_db()
        self.assertEqual((gasto.monto_planificado, gasto.monto_ejecutado), (200, 150))

    def test_admin_pide_aclarar_un_otro_que_parece_costo_publicado(self):
        self.client.force_login(self.admin)
        url = reverse('admin:costos_gastocapacitacion_add')
        datos = {'capacitacion': self.cap.pk, 'rubro': 'Otro', 'monto_planificado': 200, 'monto_ejecutado': 200,
                 'estado': 'Planificado'}
        response = self.client.post(url, datos)
        self.assertEqual(response.status_code, 200)
        self.assertIn('descripcion', response.context['adminform'].form.errors)
        self.assertFalse(self.cap.gastos.exists())
        for cambio, total in (({'estado': 'Ejecutado'}, 200), ({'descripcion': 'Imprenta'}, 200),
                              ({'numero_comprobante': 'F-2'}, 200), ({'monto_ejecutado': 0}, 0),
                              ({'descripcion': INSTITUCIONAL}, 0), ({'rubro': MATERIALES}, 200)):
            with self.subTest(cambio=cambio):
                self.cap.gastos.all().delete()
                self.assertEqual(self.client.post(url, {**datos, **cambio}).status_code, 302)
                self.otro_gasto(RUBRO, 20, 20)
                self.assertEqual(total_invertido(list(self.cap.gastos.all())), total + 20)

    def test_el_excel_identifica_el_costo_publicado(self):
        self.assertEqual(self.importar(fila_registro('Con costo', col15=90)).status_code, 200)
        gasto = GastoCapacitacion.objects.get(capacitacion__nombre='Con costo', rubro='Otro')
        self.assertEqual(gasto.descripcion, INSTITUCIONAL)

    def test_el_costo_publicado_si_se_quita(self):
        for ejecutado, descripcion in ((300, INSTITUCIONAL), (300, None), (0, INSTITUCIONAL)):
            with self.subTest(ejecutado=ejecutado, descripcion=descripcion):
                self.cap.gastos.all().delete()
                self.otro_gasto('Otro', 300, ejecutado, estado='Planificado', descripcion=descripcion)
                self.assertEqual(self.guardar_montos().status_code, 200)
                self.assertFalse(self.cap.gastos.exists())

    def test_la_consola_no_cambia_el_planificado_de_un_otro_real(self):
        casos = ((200, 0, {'estado': 'Comprometido'}), (200, 0, {'estado': 'Planificado'}),
                 (200, 0, {'estado': 'Planificado', 'descripcion': 'Imprenta'}),
                 (200, 0, {'estado': 'Comprometido', 'descripcion': INSTITUCIONAL}),
                 (200, 100, {}), (200, 100, {'estado': 'Planificado', 'descripcion': INSTITUCIONAL}))
        for planificado, ejecutado, extra in casos:
            for valor in (0, 100, 120):
                with self.subTest(ejecutado=ejecutado, extra=extra, valor=valor):
                    self.cap.gastos.all().delete()
                    gasto = self.otro_gasto('Otro', planificado, ejecutado, **extra)
                    response = self.guardar_montos(costo_publicado=valor)
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertIn('administración de gastos', response.json()['message'])
                    gasto.refresh_from_db()
                    self.assertEqual((gasto.monto_planificado, gasto.monto_ejecutado), (planificado, ejecutado))
                    self.assertEqual(self.cap.gastos.count(), 1)
                    self.assertEqual(self.guardar_montos(costo_publicado=planificado, inv_honorarios=20).status_code,
                                     200)  # lo demás sí se edita

    def test_un_otro_cancelado_o_comprometido_cuenta_aunque_lleve_la_descripcion_institucional(self):
        for estado, total in (('Cancelado', 170), ('Comprometido', 170), ('Ejecutado', 20), ('Planificado', 20)):
            with self.subTest(estado=estado):
                self.cap.gastos.all().delete()
                self.otro_gasto(RUBRO, 20, 20)
                self.otro_gasto('Otro', 150, 150, estado=estado, descripcion=INSTITUCIONAL)
                self.assertEqual(total_invertido(list(self.cap.gastos.all())), total)


class ImportesEnAdminTests(BaseGastos):
    def test_la_confirmacion_de_borrado_no_muestra_importes(self):
        self.otro_gasto(RUBRO, Decimal('4321.09'), Decimal('4321.09'))
        self.client.force_login(self.usuario(
            'a_d9', 'capacitaciones.view_capacitacion', 'capacitaciones.delete_capacitacion',
            'costos.delete_gastocapacitacion'))
        for response in (
            self.client.get(reverse('admin:capacitaciones_capacitacion_delete', args=[self.cap.pk])),
            self.client.post(reverse('admin:capacitaciones_capacitacion_changelist'),
                             {'action': 'delete_selected', '_selected_action': self.cap.pk}),
        ):
            self.assertContains(response, RUBRO)
            self.assertNotContains(response, '4,321.09')

    def test_un_proyecto_protegido_no_revela_su_presupuesto_anual(self):
        anual = PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=Decimal('7654.32'), proyecto=self.otro)
        self.client.force_login(self.usuario('a_cat', 'catalogos.view_proyecto', 'catalogos.delete_proyecto'))
        response = self.client.get(reverse('admin:catalogos_proyecto_delete', args=[self.otro.pk]))
        self.assertNotContains(response, '7,654.32')
        self.assertEqual(str(anual), 'Presupuesto 2026 - FOR002')

    def test_sin_permiso_no_se_consultan_los_importes_antes_del_403(self):
        gasto = self.otro_gasto(RUBRO, 5, 5)
        anual = PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=5)
        self.client.force_login(self.usuario(
            'a_sin', *(f'costos.{a}_{m}' for a in ('change', 'delete') for m in ('gastocapacitacion', 'presupuestoanual'))))
        for modelo, pk in (('gastocapacitacion', gasto.pk), ('presupuestoanual', anual.pk)):
            for accion in ('change', 'delete'):
                for metodo in (self.client.get, self.client.post):
                    with self.subTest(modelo=modelo, accion=accion), CaptureQueriesContext(connection) as ctx:
                        response = metodo(reverse(f'admin:costos_{modelo}_{accion}', args=[pk]))
                        self.assertEqual(response.status_code, 403)
                        self.assertFalse([q for q in ctx.captured_queries if '"monto_' in q['sql']])


class ExcelTests(BaseGastos):
    def exportado(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        return load_workbook(BytesIO(b''.join(response.streaming_content) if response.streaming else response.content))

    def reimportar(self, libro):
        salida = BytesIO()
        libro.save(salida)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                {'excel_file': SimpleUploadedFile('pif.xlsx', salida.getvalue())})

    def test_formula_de_importe_u_horas_sin_resultado_guardado_se_rechaza(self):
        antes = Capacitacion.objects.count()
        for columna in (9, 15, 16, 20):
            with self.subTest(columna=columna):
                response = self.importar(fila_registro('Buena'), fila_registro('Mala', **{f'col{columna}': '=100+50'}))
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(f'Fila 3, columna {columna + 1}:', response.json()['message'])
                self.assertIn('fórmula', response.json()['message'])
                self.assertEqual(Capacitacion.objects.count(), antes)

    def test_formula_de_texto_sin_resultado_se_rechaza(self):
        for columna in (0, 1, 4, 5, 7, 10, 13, 22):
            with self.subTest(columna=columna):
                response = self.importar(fila_registro('Buena', **{f'col{columna}': '=A9', 'col16': 150}))
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(f'Fila 2, columna {columna + 1}:', response.json()['message'])

    def test_una_nota_con_una_suma_sin_resultado_se_sigue_omitiendo(self):
        response = self.importar(fila_registro('Buena'), fila_registro('Suma', col0=None, col16='=SUM(Q2:Q2)'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['imported_count'], response.json()['skipped_notes']), (1, 1))

    def test_un_pie_de_totales_con_el_rotulo_calculado_se_omite(self):
        response = self.importar(fila_registro('Buena'), fila_registro('=A1', col0=None, col16='=SUM(Q2:Q2)'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['imported_count'], response.json()['skipped_notes']), (1, 1))

    def test_una_formula_de_texto_sin_valor_no_es_un_resultado_vacio(self):
        for valor, estado in ((None, 400), ('', 200), ('Taller', 200)):
            with self.subTest(valor=valor):
                contenido = libro_registro([fila_registro('Buena'), fila_registro('Calculada', col0='=A2')])
                contenido = self.con_resultados(contenido, {'A3': (' t="str"', valor)})
                self.client.force_login(self.admin)
                response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                            {'excel_file': SimpleUploadedFile('pif.xlsx', contenido)})
                self.assertEqual(response.status_code, estado, response.content)
                if estado == 400:
                    self.assertIn('Fila 3, columna 1:', response.json()['message'])
                else:
                    self.assertEqual(response.json()['skipped_notes'], 0 if valor else 1)

    def importar_con_matriz(self, celda, rango, *filas):
        libro = load_workbook(BytesIO(libro_registro(list(filas))))
        hoja = libro.active
        for fila in hoja[rango]:
            for otra in fila:
                otra.value = None
        hoja[celda] = ArrayFormula(rango, '=Z1:Z9')
        self.client.force_login(self.admin)
        return self.reimportar(libro)

    def test_una_matriz_sin_resultado_no_omite_eventos(self):
        antes = Capacitacion.objects.count()
        filas = (fila_registro('Una'), fila_registro('Dos'), fila_registro('Tres'))
        for celda, rango, fila, columna in (('A1', 'A1:A3', 2, 1), ('A2', 'A2:A4', 2, 1), ('A3', 'A3:A4', 3, 1),
                                            ('F1', 'F1:F4', 2, 6), ('Q2', 'Q2:Q4', 2, 17), ('P3', 'P3:Q4', 3, 16),
                                            ('A1', 'A1:X4', 2, 1)):
            with self.subTest(rango=rango):
                response = self.importar_con_matriz(celda, rango, *filas)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(f'Fila {fila}, columna {columna}:', response.json()['message'])
                self.assertEqual(Capacitacion.objects.count(), antes)

    def test_una_matriz_en_el_total_avisa_de_todas_sus_filas(self):
        response = self.importar_con_matriz('V2', 'V2:V3', fila_registro('Una', col16=10),
                                            fila_registro('Dos', col16=10), fila_registro('Tres', col16=10))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['imported_count'], 3)
        self.assertIn('las filas 2-3 ', response.json()['advertencia'])

    def importar_matriz_del_tipo(self, rango, ausentes=(), resultado=('Taller',), clase=ArrayFormula):
        """Tres eventos cuyo tipo calcula una matriz; las filas «ausentes» no existen en el XML."""
        libro = load_workbook(BytesIO(libro_registro([fila_registro(n) for n in ('Una', 'Dos', 'Tres')])))
        hoja = libro.active
        ancla = rango.split(':')[0]
        hoja[ancla] = (ArrayFormula(rango, '=Z1:Z9') if clase is ArrayFormula
                       else DataTableFormula(rango, dt2D=True, r1='Z1', r2='Z2'))
        for numero, columna in [clave for clave in hoja._cells if clave[0] in ausentes]:
            del hoja._cells[numero, columna]
        salida = BytesIO()
        libro.save(salida)
        contenido = salida.getvalue()
        if resultado:
            contenido = self.con_resultados(contenido, {ancla: (' t="str"', resultado[0])})
        self.client.force_login(self.admin)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                {'excel_file': SimpleUploadedFile('pif.xlsx', contenido)})

    def test_una_matriz_con_filas_ausentes_se_rechaza(self):
        antes = Capacitacion.objects.count()
        for rango, ausentes, fila in (('A2:A4', {3}, 3), ('A2:A4', {4}, 4), ('A2:A4', {3, 4}, 3), ('A2:A9', (), 5),
                                      ('A1:A4', {2}, 2), ('A1:A4', {2, 3, 4}, 2)):
            for resultado in (('Taller',), ()):
                with self.subTest(rango=rango, ausentes=ausentes, resultado=resultado):
                    response = self.importar_matriz_del_tipo(rango, ausentes, resultado)
                    esperada = fila if resultado else 2
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertIn(f'Fila {esperada}, columna 1:', response.json()['message'])
                    self.assertEqual(Capacitacion.objects.count(), antes)

    def test_una_fila_ausente_fuera_de_la_matriz_no_estorba(self):
        response = self.importar_matriz_del_tipo('A2:A2', {3})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['imported_count'], 2)

    def test_un_encabezado_sin_resultado_no_impide_importar(self):
        response = self.importar_matriz_del_tipo('A1:A4', resultado=())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['imported_count'], response.json()['skipped_notes']), (3, 0))

    def test_una_tabla_de_datos_sin_resultado_se_rechaza(self):
        response = self.importar_matriz_del_tipo('A2:A4', {3}, (), DataTableFormula)
        self.assertEqual(response.status_code, 400, response.content)
        response = self.importar_matriz_del_tipo('A1:A5', (), (), DataTableFormula)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('Fila 5, columna 1:', response.json()['message'])

    def test_una_matriz_con_resultados_guardados_se_importa(self):
        libro = load_workbook(BytesIO(libro_registro([fila_registro('Una'), fila_registro('Dos')])))
        libro.active['A2'] = ArrayFormula('A2:A3', '=Z1:Z2')
        salida = BytesIO()
        libro.save(salida)
        contenido = self.con_resultados(salida.getvalue(), {'A2': (' t="str"', 'Taller')})
        self.client.force_login(self.admin)
        response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                    {'excel_file': SimpleUploadedFile('pif.xlsx', contenido)})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['imported_count'], response.json()['skipped_notes']), (2, 0))

    def test_solo_se_anotan_las_formulas_de_las_columnas_del_pif(self):
        libro = load_workbook(BytesIO(libro_registro([fila_registro('Una')])))
        for columna in range(25, 60):
            libro.active.cell(2, columna, '=1+1')
        salida = BytesIO()
        libro.save(salida)
        lectura = load_workbook(salida, read_only=True, data_only=True)
        self.assertEqual(_formulas_sin_resultado(lectura['Registro']), {})
        lectura.close()

    @skipUnless(connection.features.has_select_for_update, 'La base no admite SELECT FOR UPDATE')
    def test_la_importacion_toma_el_turno_de_proyectos_antes_que_el_de_codigos(self):
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.importar(fila_registro('Sin proyecto', col13=None)).status_code, 200)
        turnos = [q['sql'] for q in ctx.captured_queries if 'contadores_codigo' in q['sql'] and 'FOR UPDATE' in q['sql']]
        self.assertIn("'PROYECTO'", turnos[0])
        self.assertTrue(any("'CAP'" in sql for sql in turnos[1:]))

    def test_total_con_formula_sin_resultado_avisa(self):
        datos = self.importar(fila_registro('Total', col16=10, col21='=Q2')).json()
        self.assertEqual(datos['imported_count'], 1)
        self.assertIn('la fila 2 ', datos['advertencia'])

    def test_formulas_con_resultado_guardado_se_importan(self):
        contenido = libro_registro([fila_registro('Calculada', col16='=100+50', col17='=IF(1=1,"","")')])
        contenido = self.con_resultados(contenido, {'Q2': ('', '150'), 'R2': (' t="str"', '')})
        self.client.force_login(self.admin)
        response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                    {'excel_file': SimpleUploadedFile('pif.xlsx', contenido)})
        self.assertEqual(response.status_code, 200, response.content)
        gastos = GastoCapacitacion.objects.filter(capacitacion__nombre='Calculada')
        self.assertEqual([(g.rubro, g.monto_ejecutado) for g in gastos], [(RUBRO, Decimal('150.00'))])

    def con_resultados(self, contenido, celdas):
        """Añade a las fórmulas el resultado que guardaría Excel (openpyxl no lo escribe)."""
        import re
        import zipfile
        salida = BytesIO()
        with zipfile.ZipFile(BytesIO(contenido)) as origen, zipfile.ZipFile(salida, 'w') as destino:
            for parte in origen.infolist():
                datos = origen.read(parte)
                if parte.filename == 'xl/worksheets/sheet1.xml':
                    texto = datos.decode('utf-8')
                    for celda, (tipo, valor) in celdas.items():
                        guardado = '' if valor is None else f'<v>{valor}</v>'
                        texto, n = re.subn(rf'<c r="{celda}"[^>]*>(<f[^>]*>.*?</f>)<v\s*/?>(</v>)?</c>',
                                           rf'<c r="{celda}"{tipo}>\g<1>{guardado}</c>', texto)
                        self.assertEqual(n, 1, celda)
                    datos = texto.encode('utf-8')
                destino.writestr(parte.filename, datos)
        return salida.getvalue()

    def test_horas_logicas_se_rechazan(self):
        for valor in (True, False):
            with self.subTest(valor=valor):
                response = self.importar(fila_registro('Lógica', col9=valor))
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn('Fila 2, columna 10:', response.json()['message'])

    def test_dos_eventos_homonimos_solo_avisan_del_que_tiene_el_gasto(self):
        self.otro_gasto(RUBRO, 10, 10)
        self.otro_gasto(CERTIFICACION, 5, 5)
        gemela = self.nueva_cap('CAP-8B-G')
        GastoCapacitacion.objects.create(capacitacion=gemela, rubro=RUBRO, monto_planificado=10, monto_ejecutado=10,
                                         estado='Ejecutado')
        libro = self.exportado()
        totales = {fila[0].row: fila[21].value for fila in libro['Registro'].iter_rows(min_row=2)}
        con_gasto = next(n for n, total in totales.items() if total == 15)
        self.assertIn(f'en la fila {con_gasto} ', self.reimportar(libro).json()['advertencia'])
        # Si los totales no permiten distinguirlos, avisa de los dos.
        libro = self.exportado()
        for fila in libro['Registro'].iter_rows(min_row=2):
            fila[21].value = None
        self.assertIn('en las filas 2-', self.reimportar(libro).json()['advertencia'])

    def test_una_hoja_de_detalle_larga_no_impide_reimportar(self):
        for _ in range(4):
            self.otro_gasto(CERTIFICACION, 5, 5)
        with patch.object(excel_pif, 'MAX_FILAS', 3):
            response = self.reimportar(self.exportado())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('la fila 2 ', response.json()['advertencia'])


class CodigosTests(Base):
    def proyecto_de(self, **datos):
        response = self.guardar_pif(**datos)
        self.assertEqual(response.status_code, 200, response.content)
        return Capacitacion.objects.get(pk=response.json()['data']['id']).proyecto

    def test_espacios_y_acentos_identifican_al_mismo_proyecto(self):
        espacios = Proyecto.objects.create(codigo=' viejo  1 ', nombre='Espacios')
        acentos = Proyecto.objects.create(codigo='área-1', nombre='Acentos')
        total = Proyecto.objects.count()
        for codigo, proyecto in (('VIEJO 1', espacios), (' viejo  1 ', espacios), ('ÁREA-1', acentos),
                                 ('Área-1', acentos)):
            with self.subTest(codigo=codigo):
                self.assertEqual(self.proyecto_de(codigo_proyecto=codigo), proyecto)
        self.client.force_login(self.admin)
        for url in (reverse('core:catalogo_crud', args=['proyecto', 'crear']), reverse('admin:catalogos_proyecto_add')):
            self.client.post(url, {'codigo': 'ÁREA-1', 'nombre': 'Repetido'})
        self.assertEqual(Proyecto.objects.count(), total)

    def test_el_codigo_guardado_no_coincide_con_otro_existente(self):
        existente = Proyecto.objects.create(codigo='i-01', nombre='Existente')
        for codigo in ('\u0131-01', 'I-01'):
            with self.subTest(codigo=codigo):
                self.assertEqual(self.proyecto_de(codigo_proyecto=codigo), existente)

    @skipUnless(connection.features.has_select_for_update, 'La base no admite SELECT FOR UPDATE')
    def test_editar_un_proyecto_toma_el_turno_antes_de_bloquear_su_fila(self):
        self.client.force_login(self.admin)
        datos = {'id': self.otro.pk, 'codigo': 'CAMBIADO', 'nombre': 'x', 'activo': 'on'}
        for url in (reverse('core:catalogo_crud', args=['proyecto', 'editar']),
                    reverse('admin:catalogos_proyecto_change', args=[self.otro.pk])):
            with self.subTest(url=url), CaptureQueriesContext(connection) as ctx:
                self.client.post(url, datos)
                bloqueos = [q['sql'] for q in ctx.captured_queries if 'FOR UPDATE' in q['sql']]
                self.assertIn('contadores_codigo', bloqueos[0])
                self.assertTrue(any('FROM "proyectos"' in sql for sql in bloqueos[1:]))

    def test_un_codigo_que_crece_al_pasar_a_mayusculas_se_rechaza(self):
        self.assertEqual(self.guardar_pif(codigo_proyecto='ß' * 50).status_code, 400)
        self.assertEqual(self.importar(fila_registro(col13='ß' * 50)).status_code, 400)
        self.assertFalse(Proyecto.objects.filter(codigo__startswith='SS').exists())

    def test_el_alta_vuelve_a_buscar_tras_esperar_el_turno(self):
        # Otra petición crea el mismo código con otras mayúsculas mientras esta espera.
        def otra_peticion():
            Proyecto.objects.create(codigo='nuevo-1', nombre='De otra petición')
        with patch('apps.catalogos.codigos_proyecto.esperar_turno_de_alta', side_effect=otra_peticion):
            self.assertEqual(crear_proyecto('Nuevo-1', nombre='x').codigo, 'nuevo-1')
        self.assertEqual(Proyecto.objects.filter(codigo__iexact='nuevo-1').count(), 1)

    @skipUnless(connection.features.has_select_for_update, 'La base no admite SELECT FOR UPDATE')
    def test_todas_las_altas_esperan_su_turno(self):
        self.client.force_login(self.admin)
        for indice, alta in enumerate((
            lambda c: self.client.post(reverse('core:catalogo_crud', args=['proyecto', 'crear']), {'codigo': c, 'nombre': c}),
            lambda c: self.client.post(reverse('admin:catalogos_proyecto_add'), {'codigo': c, 'nombre': c}),
            lambda c: self.guardar_pif(codigo_proyecto=c),
        )):
            with self.subTest(indice=indice), CaptureQueriesContext(connection) as ctx:
                alta(f'TURNO{indice}')
                self.assertTrue(Proyecto.objects.filter(codigo=f'TURNO{indice}').exists())
                self.assertTrue(any('contadores_codigo' in q['sql'] and 'FOR UPDATE' in q['sql']
                                    for q in ctx.captured_queries))


class EncuestaConcurrenteTests(Base):
    def test_una_cancelacion_durante_el_envio_impide_guardar_la_encuesta(self):
        persona = self.persona('C-1', 'Inscrito')
        original = views.bloquear_capacitacion

        def cancelar_y_bloquear(pk):  # la retirada se confirma justo antes de obtener el bloqueo
            Participacion.objects.filter(persona=persona).update(estado_asistencia='Cancelado')
            return original(pk)

        datos = {c: 4 for c in ('claridad_facilitador', 'dominio_tema', 'utilidad_practica', 'materiales_recursos')}
        self.client.force_login(self.admin)
        with patch.object(views, 'bloquear_capacitacion', side_effect=cancelar_y_bloquear):
            self.client.post(reverse('capacitaciones:encuesta', args=[self.cap.pk]),
                             {**datos, 'participante_id': persona.pk})
        self.assertFalse(EncuestaSatisfaccion.objects.exists())
        Participacion.objects.filter(persona=persona).update(estado_asistencia='Inscrito')
        with patch('apps.capacitaciones.admin.bloquear_capacitacion', side_effect=cancelar_y_bloquear):
            self.client.post(reverse('admin:capacitaciones_encuestasatisfaccion_add'),
                             {**datos, 'capacitacion': self.cap.pk, 'participante': persona.pk})
        self.assertFalse(EncuestaSatisfaccion.objects.exists())


class EvidenciasEnAdminTests(Base):
    PDF = b'%PDF-1.4 prueba'

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ajustes = override_settings(MEDIA_ROOT=carpeta.name)
        ajustes.enable()
        self.addCleanup(ajustes.disable)

    def evidencia(self):
        evidencia = Evidencia(capacitacion=self.cap, tipo_evidencia='Otro', nombre_original='a.pdf')
        evidencia.archivo.save('a.pdf', ContentFile(self.PDF))
        return evidencia

    def archivo(self, nombre='acta.pdf', contenido=PDF):
        return SimpleUploadedFile(nombre, contenido)

    def test_alta_directa_y_en_la_capacitacion_validan_el_archivo(self):
        casos = ((self.archivo('x.exe', b'MZ'), 0), (self.archivo('falso.pdf', b'MZ'), 0), (self.archivo(), 1))
        for directa in (True, False):
            Evidencia.objects.all().delete()
            for archivo, total in casos:
                with self.subTest(directa=directa, archivo=archivo.name):
                    archivo.seek(0)
                    if directa:
                        self.client.post(reverse('admin:capacitaciones_evidencia_add'), {
                            'capacitacion': self.cap.pk, 'tipo_evidencia': 'Otro', 'archivo': archivo})
                    else:
                        self.editar_admin(self.admin, self.proyecto, **{
                            'evidencias-TOTAL_FORMS': 1, 'evidencias-0-capacitacion': self.cap.pk,
                            'evidencias-0-tipo_evidencia': 'Otro', 'evidencias-0-archivo': archivo})
                    self.assertEqual(Evidencia.objects.count(), total)
            evidencia = Evidencia.objects.get()
            self.assertEqual((evidencia.nombre_original, evidencia.tamano_bytes, evidencia.mime_type),
                             ('acta.pdf', len(self.PDF), 'application/pdf'))

    def test_reemplazar_el_archivo_borra_el_anterior_tras_confirmar(self):
        evidencia = self.evidencia()
        anterior, almacen = evidencia.archivo.name, evidencia.archivo.storage
        url = reverse('admin:capacitaciones_evidencia_change', args=[evidencia.pk])
        datos = {'capacitacion': self.cap.pk, 'tipo_evidencia': 'Otro', 'descripcion': 'Nota'}
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(url, datos).status_code, 302)  # sin archivo nuevo
        self.assertTrue(almacen.exists(anterior))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(url, {**datos, 'archivo': self.archivo('b.pdf')}).status_code, 302)
        evidencia.refresh_from_db()
        self.assertEqual(evidencia.nombre_original, 'b.pdf')
        self.assertTrue(almacen.exists(evidencia.archivo.name))
        self.assertFalse(almacen.exists(anterior))

    def test_guardar_una_copia_antigua_conserva_el_archivo_reemplazado_por_otra_persona(self):
        pk = self.evidencia().pk
        antigua, actual = Evidencia.objects.get(pk=pk), Evidencia.objects.get(pk=pk)
        with self.captureOnCommitCallbacks(execute=True):
            actual.archivo, actual.nombre_original, actual.tamano_bytes = self.archivo('b.pdf'), 'b.pdf', 15
            actual.save()
        with self.captureOnCommitCallbacks(execute=True):
            antigua.descripcion = 'Nota'
            antigua.save()
        guardada = Evidencia.objects.get(pk=pk)
        self.assertEqual((guardada.archivo.name, guardada.nombre_original, guardada.tamano_bytes, guardada.descripcion),
                         (actual.archivo.name, 'b.pdf', 15, 'Nota'))
        self.assertTrue(guardada.archivo.storage.exists(guardada.archivo.name))

    def test_si_falla_el_almacenamiento_se_conserva_el_original(self):
        evidencia = self.evidencia()
        original, almacen = evidencia.archivo.name, evidencia.archivo.storage
        evidencia.archivo = self.archivo('b.pdf')
        with self.captureOnCommitCallbacks(execute=True) as pendientes:
            with patch.object(FileSystemStorage, '_save', side_effect=OSError('disco lleno')):
                with self.assertRaises(OSError):
                    evidencia.save()
        self.assertEqual(pendientes, [])
        self.assertTrue(almacen.exists(original))
