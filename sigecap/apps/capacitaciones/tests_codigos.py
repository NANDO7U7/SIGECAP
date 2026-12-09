from datetime import date
import io
import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.catalogos.models import AreaFormacion, TipoModalidad
from apps.core.codigos import previsualizar_codigo_capacitacion, siguiente_codigo_capacitacion
from apps.core.models import ContadorCodigo
from apps.personas.models import Persona

from .models import Capacitacion


class CodigosCapacitacionTests(TestCase):
    """Pruebas de integración de las vistas de capacitaciones con apps.core.codigos."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('admin_codigos')
        cls.area = AreaFormacion.objects.create(codigo='COD-AREA', nombre='Área Códigos')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual')

    def setUp(self):
        self.client.force_login(self.admin)

    def _crear_curso(self, codigo, fecha=date(2026, 6, 1)):
        return Capacitacion.objects.create(
            codigo=codigo,
            nombre=f'Curso {codigo}',
            area_formacion=self.area,
            tipo_modalidad=self.modalidad,
            fecha_inicio=fecha,
            fecha_fin=fecha,
        )

    def test_formularios_sugieren_codigo_sin_consumirlo_e_ignoran_huecos(self):
        anio_actual = timezone.now().year
        c1 = self._crear_curso(f'CAP-{anio_actual}-001', fecha=date(anio_actual, 6, 1))
        c2 = self._crear_curso(f'CAP-{anio_actual}-002', fecha=date(anio_actual, 6, 1))
        self._crear_curso(f'CAP-{anio_actual}-003', fecha=date(anio_actual, 6, 1))
        self._crear_curso('MANUAL-99', fecha=date(anio_actual, 6, 1))
        self._crear_curso(f'CAP-{anio_actual - 2}-050', fecha=date(anio_actual - 2, 6, 1))
        c2.delete()

        self.assertEqual(previsualizar_codigo_capacitacion(anio_actual), f'CAP-{anio_actual}-004')

        resp_crear = self.client.get(reverse('capacitaciones:crear'))
        self.assertEqual(resp_crear.status_code, 200)
        self.assertEqual(resp_crear.context['next_code'], f'CAP-{anio_actual}-004')

        resp_duplicar = self.client.get(reverse('capacitaciones:duplicar', args=[c1.pk]))
        self.assertEqual(resp_duplicar.status_code, 200)
        self.assertEqual(resp_duplicar.context['nuevo_codigo'], f'CAP-{anio_actual}-004')

        self.assertFalse(ContadorCodigo.objects.filter(prefijo='CAP', anio=anio_actual).exists())
        self.assertEqual(siguiente_codigo_capacitacion(anio_actual), f'CAP-{anio_actual}-004')
        self.assertEqual(ContadorCodigo.objects.get(prefijo='CAP', anio=anio_actual).ultimo_valor, 4)

    def test_guardar_pif_e_importar_excel_evitan_colision_tras_eliminaciones(self):
        for codigo in ('CAP-2026-001', 'CAP-2026-002', 'CAP-2026-003'):
            self._crear_curso(codigo)
        Capacitacion.objects.get(codigo='CAP-2026-002').delete()

        for emp in ('DOC-0001', 'DOC-0002', 'DOC-0003'):
            Persona.objects.create(codigo_empleado=emp, nombres='Doc', apellidos=emp)
        Persona.objects.get(codigo_empleado='DOC-0002').delete()

        resp_save = self.client.post(
            reverse('capacitaciones:guardar_pif'),
            data=json.dumps({
                'nombre_evento': 'Taller Seguro PIF',
                'fecha_inicio': '2026-07-01',
                'asistentes': [{'nombre': 'Lucía Morales', 'puesto': 'Docente'}],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_save.status_code, 200)
        self.assertEqual(resp_save.json()['data']['codigo'], 'CAP-2026-004')
        self.assertTrue(
            Persona.objects.filter(codigo_empleado='DOC-0004', nombres='Lucía', apellidos='Morales').exists()
        )

        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Tipo'] + ['Col'] * 22)
        for fila_idx, fecha in enumerate(('2026-08-01', '2026-08-02'), start=1):
            row = [''] * 23
            row[0] = 'Taller'
            row[4] = 'Virtual'
            row[5] = f'Curso Excel {fila_idx}'
            row[7] = fecha
            row[9] = 4
            row[10] = 'Mario Vega'
            row[11] = 'Docente Titular'
            ws.append(row)
        row_2027 = [''] * 23
        row_2027[0] = 'Curso'
        row_2027[4] = 'Virtual'
        row_2027[5] = 'Curso Anio Nuevo'
        row_2027[7] = '2027-01-15'
        row_2027[9] = 8
        ws.append(row_2027)

        excel_bytes = io.BytesIO()
        wb.save(excel_bytes)

        resp_import = self.client.post(
            reverse('capacitaciones:importar_excel_pif'),
            {'excel_file': SimpleUploadedFile('lote.xlsx', excel_bytes.getvalue())},
        )
        self.assertEqual(resp_import.status_code, 200)
        self.assertEqual(resp_import.json()['imported_count'], 3)
        self.assertTrue(Capacitacion.objects.filter(codigo='CAP-2026-005').exists())
        self.assertTrue(Capacitacion.objects.filter(codigo='CAP-2026-006').exists())
        self.assertTrue(Capacitacion.objects.filter(codigo='CAP-2027-001').exists())
        self.assertEqual(Persona.objects.filter(nombres='Mario', apellidos='Vega').count(), 1)
        self.assertTrue(Persona.objects.filter(codigo_empleado='DOC-0005', nombres='Mario').exists())

    def test_importar_excel_no_falla_con_docentes_homonimos(self):
        Persona.objects.create(codigo_empleado='DOC-0001', nombres='Laura', apellidos='Gómez')
        Persona.objects.create(codigo_empleado='DOC-0002', nombres='Laura', apellidos='Gómez')

        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Tipo'] + ['Col'] * 22)
        row = [''] * 23
        row[0], row[4], row[5], row[7], row[10] = 'Curso', 'Virtual', 'Curso Homónimos', '2026-09-01', 'Laura Gómez'
        ws.append(row)
        excel_bytes = io.BytesIO()
        wb.save(excel_bytes)

        response = self.client.post(
            reverse('capacitaciones:importar_excel_pif'),
            {'excel_file': SimpleUploadedFile('homonimos.xlsx', excel_bytes.getvalue())},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Persona.objects.filter(nombres='Laura', apellidos='Gómez').count(), 2)


class IndicesModelosTests(TestCase):
    """Comprueba que las migraciones crearon en esquema todos los índices esperados."""

    def test_indices_creados_en_tablas_principales(self):
        esperados = {
            'capacitaciones': {'cap_fecha_inicio_idx', 'cap_estado_fecha_idx'},
            'participaciones': {'part_estado_rev_idx', 'part_estado_asist_idx'},
            'evidencias': {'evid_cap_created_idx'},
            'encuestas_satisfaccion': {'enc_cap_created_idx'},
            'personas': {'pers_activo_nombre_idx', 'pers_tipo_nombre_idx'},
            'competencias_matriz': {'comp_activo_orden_idx'},
            'presupuestos_anuales': {'presup_anio_idx'},
            'gastos_capacitaciones': {'gasto_estado_idx', 'gasto_created_idx', 'gasto_rubro_idx'},
            'auditoria_logs': {'audit_tabla_reg_fecha_idx', 'audit_fecha_idx'},
        }
        with connection.cursor() as cursor:
            for tabla, nombres in esperados.items():
                constraints = connection.introspection.get_constraints(cursor, tabla)
                indices_reales = {
                    nombre
                    for nombre, info in constraints.items()
                    if info.get('index')
                }
                for esperado in nombres:
                    with self.subTest(tabla=tabla, indice=esperado):
                        self.assertIn(esperado, indices_reales)
