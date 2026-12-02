from concurrent.futures import ThreadPoolExecutor
from datetime import date
import io
import json
import threading
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.catalogos.models import AreaFormacion, TipoModalidad
from apps.personas.models import Persona

from . import codigos
from .models import Capacitacion


class CodigosCapacitacionTests(TestCase):
    """Pruebas de generación secuencial, savepoints y manejo de colisiones."""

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

    def test_siguiente_codigo_capacitacion_ignora_huecos_y_otros_anios(self):
        anio_actual = timezone.now().year
        c1 = self._crear_curso(f'CAP-{anio_actual}-001')
        c2 = self._crear_curso(f'CAP-{anio_actual}-002')
        self._crear_curso(f'CAP-{anio_actual}-003')
        self._crear_curso('MANUAL-99')
        self._crear_curso(f'CAP-{anio_actual - 2}-050')
        c2.delete()

        self.assertEqual(codigos.siguiente_codigo_capacitacion(anio_actual), f'CAP-{anio_actual}-004')

        resp_crear = self.client.get(reverse('capacitaciones:crear'))
        self.assertEqual(resp_crear.status_code, 200)
        self.assertEqual(resp_crear.context['next_code'], f'CAP-{anio_actual}-004')

        resp_duplicar = self.client.get(reverse('capacitaciones:duplicar', args=[c1.pk]))
        self.assertEqual(resp_duplicar.status_code, 200)
        self.assertEqual(resp_duplicar.context['nuevo_codigo'], f'CAP-{anio_actual}-004')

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
        self.assertTrue(Persona.objects.filter(codigo_empleado='DOC-0004', nombres='Lucía', apellidos='Morales').exists())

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

        excel_bytes = io.BytesIO()
        wb.save(excel_bytes)

        resp_import = self.client.post(
            reverse('capacitaciones:importar_excel_pif'),
            {'excel_file': SimpleUploadedFile('lote.xlsx', excel_bytes.getvalue())},
        )
        self.assertEqual(resp_import.status_code, 200)
        self.assertEqual(resp_import.json()['imported_count'], 2)
        self.assertTrue(Capacitacion.objects.filter(codigo='CAP-2026-005').exists())
        self.assertTrue(Capacitacion.objects.filter(codigo='CAP-2026-006').exists())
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

    def test_savepoint_mantiene_sana_transaccion_externa_tras_conflicto_codigo(self):
        crear_real = Capacitacion.objects.create
        intentos = []

        def crear_con_colision(**kwargs):
            intentos.append(kwargs['codigo'])
            if len(intentos) == 1:
                raise IntegrityError('UNIQUE constraint failed: capacitaciones.codigo')
            return crear_real(**kwargs)

        with transaction.atomic():
            extra_area = AreaFormacion.objects.create(codigo='SP-AREA', nombre='Área Savepoint')
            with patch.object(Capacitacion.objects, 'create', side_effect=crear_con_colision):
                cap = codigos.crear_capacitacion_con_codigo(
                    year=2026,
                    nombre='Curso con Savepoint',
                    area_formacion=extra_area,
                    tipo_modalidad=self.modalidad,
                    fecha_inicio=date(2026, 10, 1),
                    fecha_fin=date(2026, 10, 1),
                )

        self.assertEqual(intentos, ['CAP-2026-001', 'CAP-2026-002'])
        self.assertEqual(cap.codigo, 'CAP-2026-002')
        self.assertTrue(AreaFormacion.objects.filter(codigo='SP-AREA').exists())
        self.assertTrue(Capacitacion.objects.filter(codigo='CAP-2026-002').exists())

    def test_integrity_error_ajeno_al_codigo_no_reintenta(self):
        original = codigos.siguiente_codigo_capacitacion
        llamadas = []

        def contar(**kwargs):
            llamadas.append(True)
            return original(**kwargs)

        with patch('apps.capacitaciones.codigos.siguiente_codigo_capacitacion', contar):
            with self.assertRaises(IntegrityError):
                codigos.crear_capacitacion_con_codigo(
                    year=2026,
                    nombre=None,
                    area_formacion=self.area,
                    tipo_modalidad=self.modalidad,
                    fecha_inicio=date(2026, 10, 1),
                    fecha_fin=date(2026, 10, 1),
                )

        self.assertEqual(len(llamadas), 1)


class ConcurrenciaCodigosCapacitacionTests(TransactionTestCase):
    """Pruebas multihilo de colisiones concurrentes para códigos CAP- y DOC-."""

    def setUp(self):
        self.area = AreaFormacion.objects.create(codigo='CONC-AREA', nombre='Área Concurrencia')
        self.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Presencial')

    def test_dos_capacitaciones_simultaneas_obtienen_codigos_distintos(self):
        barrera = Barrier(2)
        generar = codigos.siguiente_codigo_capacitacion
        local = threading.local()

        def candidato_con_barrera(**kwargs):
            codigo = generar(**kwargs)
            if not getattr(local, 'leyo', False):
                local.leyo = True
                barrera.wait(timeout=10)
            return codigo

        def crear(indice):
            close_old_connections()
            try:
                cap = codigos.crear_capacitacion_con_codigo(
                    year=2026,
                    nombre=f'Concurrente {indice}',
                    area_formacion=self.area,
                    tipo_modalidad=self.modalidad,
                    fecha_inicio=date(2026, 11, 1),
                    fecha_fin=date(2026, 11, 1),
                )
                return cap.codigo
            finally:
                close_old_connections()

        with patch('apps.capacitaciones.codigos.siguiente_codigo_capacitacion', candidato_con_barrera):
            with ThreadPoolExecutor(max_workers=2) as executor:
                resultados = list(executor.map(crear, range(2)))

        self.assertEqual(set(resultados), {'CAP-2026-001', 'CAP-2026-002'})
        self.assertEqual(Capacitacion.objects.count(), 2)

    def test_dos_docentes_simultaneos_obtienen_codigos_distintos(self):
        barrera = Barrier(2)
        generar = codigos.siguiente_codigo_docente
        local = threading.local()

        def candidato_con_barrera(**kwargs):
            codigo = generar(**kwargs)
            if not getattr(local, 'leyo', False):
                local.leyo = True
                barrera.wait(timeout=10)
            return codigo

        def crear(indice):
            close_old_connections()
            try:
                persona = codigos.crear_docente_con_codigo(
                    nombres=f'Docente{indice}',
                    apellidos='Concurrente',
                    tipo_personal='Docente',
                )
                return persona.codigo_empleado
            finally:
                close_old_connections()

        with patch('apps.capacitaciones.codigos.siguiente_codigo_docente', candidato_con_barrera):
            with ThreadPoolExecutor(max_workers=2) as executor:
                resultados = list(executor.map(crear, range(2)))

        self.assertEqual(set(resultados), {'DOC-0001', 'DOC-0002'})
        self.assertEqual(Persona.objects.count(), 2)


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
