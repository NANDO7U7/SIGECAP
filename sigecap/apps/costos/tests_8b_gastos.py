"""Tarea 8b: validación de montos y sustitución de gastos (hallazgos H, H2, H3; D1-D3).

El límite institucional (D4) se prueba en tests_8b_limite.py.
"""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.tests_excel_pif import CONTENT_TYPE_XLSX, fila_registro, libro_registro
from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.core.fabricas_pruebas import permitir_editar_capacitaciones
from apps.core.montos import MAX_MONTO_INSTITUCIONAL, validar_monto

from .models import GastoCapacitacion

SEIS = {
    'costo_publicado': '100', 'inv_honorarios': '40', 'inv_materiales': '10',
    'viaticos_alimentacion': '0', 'gastos_transporte': '', 'gastos_alojamiento': 0,
}


class ValidarMontoTests(SimpleTestCase):
    def test_valores_aceptados(self):
        casos = {'10': '10.00', '10.5': '10.50', '': '0.00', ' 7 ': '7.00', 0: '0.00',
                 12: '12.00', Decimal('3.10'): '3.10', 10.15: '10.15', '1e2': '100.00',
                 '1000000.00': '1000000.00'}
        for valor, esperado in casos.items():
            with self.subTest(valor=valor):
                self.assertEqual(validar_monto(valor), Decimal(esperado))

    def test_valores_rechazados(self):
        for valor in ('abc', '-5', -0.01, 'NaN', 'Infinity', '-Infinity', float('nan'), float('inf'), [1], {'a': 1},
                      True, False, None, '1.239', '1.230', '0.001', '1e30', MAX_MONTO_INSTITUCIONAL + Decimal('0.01'),
                      '1,5', '$10'):
            with self.subTest(valor=valor), self.assertRaises(ValidationError):
                validar_monto(valor)


class GastosPifTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.admin = User.objects.create_user('g_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.coord = User.objects.create_user('g_coord')
        cls.coord.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        permitir_editar_capacitaciones(cls.coord)
        cls.financiero = User.objects.create_user('g_fin')
        for grupo in ('Coordinador de capacitación', 'Consulta financiera'):
            cls.financiero.groups.add(Group.objects.get(name=grupo))
        permitir_editar_capacitaciones(cls.financiero)

    def setUp(self):
        self.client.raise_request_exception = False
        self.cap = Capacitacion.objects.create(
            codigo='CAP-8B-G', nombre='Original', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proveedor=self.proveedor, horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
        GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Inscripción / Honorarios',
                                         monto_planificado=40, monto_ejecutado=40, estado='Ejecutado')
        GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Materiales y Didácticos',
                                         monto_planificado=10, monto_ejecutado=10, estado='Ejecutado')

    def rubros(self):
        return sorted((g.rubro, g.monto_ejecutado) for g in self.cap.gastos.all())

    def post(self, extra, user=None, nombre='Cambiado'):
        self.client.force_login(user or self.admin)
        payload = {'id': str(self.cap.pk), 'nombre_evento': nombre, **extra}
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def assertSinCambios(self, antes):
        self.assertEqual(self.rubros(), antes)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Original')

    def test_valor_invalido_responde_400_sin_perder_gastos(self):
        antes = self.rubros()
        for valor in ('abc', '-5', 'NaN', 'Infinity', [1], {'a': 1}, True, None, '1.239', '99999999999', '1e30'):
            with self.subTest(valor=valor):
                response = self.post({**SEIS, 'inv_honorarios': valor})
                self.assertEqual(response.status_code, 400, response.content)
                self.assertSinCambios(antes)

    def test_literal_json_nan_e_infinity_responden_400(self):
        antes = self.rubros()
        self.client.force_login(self.admin)
        for literal in ('NaN', 'Infinity', '-Infinity', '1e999'):
            with self.subTest(literal=literal):
                cuerpo = json.dumps({'id': str(self.cap.pk), 'nombre_evento': 'Cambiado', **SEIS})
                cuerpo = cuerpo.replace('"inv_honorarios": "40"', f'"inv_honorarios": {literal}')
                response = self.client.post(reverse('capacitaciones:guardar_pif'), cuerpo,
                                            content_type='application/json')
                self.assertEqual(response.status_code, 400, response.content)
                self.assertSinCambios(antes)

    def test_solicitud_parcial_responde_400_sin_cambios(self):
        antes = self.rubros()
        for parcial in ({'inv_materiales': 15}, {k: v for k, v in SEIS.items() if k != 'costo_publicado'}):
            with self.subTest(parcial=parcial):
                self.assertEqual(self.post(parcial).status_code, 400)
                self.assertSinCambios(antes)

    def test_seis_campos_validos_sustituyen_todo(self):
        # Un gasto ejecutado no se quita con un cero desde la consola.
        self.assertEqual(self.post({**SEIS, 'inv_honorarios': 12.35, 'inv_materiales': '0'}).status_code, 400)
        self.cap.gastos.filter(rubro='Materiales y Didácticos').delete()
        response = self.post({**SEIS, 'inv_honorarios': 12.35, 'inv_materiales': '0'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.rubros(), [('Inscripción / Honorarios', Decimal('12.35')),
                                         ('Otro', Decimal('100.00'))])
        otro = self.cap.gastos.get(rubro='Otro')
        self.assertEqual((otro.estado, otro.descripcion), ('Planificado', 'Costo Publicado Institucional'))

    def test_sin_montos_se_conservan_los_gastos(self):
        antes = self.rubros()
        self.assertEqual(self.post({}, nombre='Renombrado').status_code, 200)
        self.assertEqual(self.rubros(), antes)

    def test_sin_permiso_de_escritura_de_costos_403(self):
        antes = self.rubros()
        for user in (self.coord, self.financiero):
            for extra in (SEIS, {'inv_materiales': 1}, {**SEIS, 'inv_honorarios': 'abc'}):
                with self.subTest(user=user.username, extra=extra):
                    self.assertEqual(self.post(extra, user=user).status_code, 403)
                    self.assertSinCambios(antes)
        self.assertEqual(self.post({}, user=self.coord, nombre='Sin montos').status_code, 200)
        self.assertEqual(self.rubros(), antes)

    def test_cuerpo_de_formulario_con_seis_montos(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('capacitaciones:guardar_pif'),
                                    {'id': str(self.cap.pk), 'nombre_evento': 'Por formulario', **SEIS})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.cap.gastos.count(), 3)


class GastosExcelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        Proveedor.objects.create(nombre='No especificado')
        cls.admin = User.objects.create_superuser('gx_admin')

    def importar(self, *filas):
        self.client.force_login(self.admin)
        archivo = SimpleUploadedFile('p.xlsx', libro_registro(list(filas)), content_type=CONTENT_TYPE_XLSX)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'), {'excel_file': archivo})

    def test_monto_invalido_rechaza_toda_la_importacion(self):
        for valor in ('abc', -5, '1.239', 1e30, 'NaN'):
            with self.subTest(valor=valor):
                response = self.importar(fila_registro('Valida', col16=10), fila_registro('Mala', col16=valor))
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn('Fila 3', response.json()['message'])
                self.assertFalse(Capacitacion.objects.exists())
                self.assertFalse(GastoCapacitacion.objects.exists())

    def test_montos_validos_y_celdas_vacias(self):
        response = self.importar(fila_registro('Excel', col16=10.5, col17='', col15=None))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(list(GastoCapacitacion.objects.values_list('rubro', 'monto_ejecutado')),
                         [('Inscripción / Honorarios', Decimal('10.50'))])


class GastosAdminTests(TestCase):
    def test_formularios_del_admin_rechazan_negativos_y_tres_decimales(self):
        from apps.costos.admin import GastoCapacitacionForm, PresupuestoAnualForm
        for valor in ('-1', '1.239'):
            with self.subTest(valor=valor):
                form = GastoCapacitacionForm(data={'monto_planificado': valor, 'monto_ejecutado': '1'})
                form.is_valid()
                self.assertIn('monto_planificado', form.errors)
                form = PresupuestoAnualForm(data={'anio': 2026, 'monto_total_asignado': valor})
                form.is_valid()
                self.assertIn('monto_total_asignado', form.errors)
