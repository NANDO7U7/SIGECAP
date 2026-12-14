"""Tarea 8b, decisión D4: límite institucional de 1.000.000,00 USD por campo monetario.

Inclusivo, con dos decimales como máximo y sin redondeos. No limita totales ni informes, y un
importe histórico superior que no se modifica no impide guardar el resto del registro.
"""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Sum
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.capacitaciones.entrada_pif import CAMPOS_MONTOS_ENTRADA_PIF
from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.tests_excel_pif import CONTENT_TYPE_XLSX, fila_registro, libro_registro
from apps.catalogos.admin import ProyectoForm
from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.core.fabricas_pruebas import permitir_editar_capacitaciones
from apps.core.montos import MAX_MONTO_INSTITUCIONAL, validar_monto

from .admin import GastoCapacitacionForm, PresupuestoAnualForm
from .models import GastoCapacitacion, PresupuestoAnual

HISTORICO = Decimal('1500000.00')
SEIS_CERO = {campo: '0' for campo in CAMPOS_MONTOS_ENTRADA_PIF}
# Rubro que guarda cada campo PIF (monto ejecutado; «Otro» es el costo publicado).
RUBRO = {
    'costo_publicado': 'Otro',
    'inv_honorarios': 'Inscripción / Honorarios',
    'inv_materiales': 'Materiales y Didácticos',
    'viaticos_alimentacion': 'Alimentación / Coffee Break',
    'gastos_transporte': 'Transporte / Pasajes',
    'gastos_alojamiento': 'Viáticos y Hospedaje',
}


class LimiteInstitucionalTests(SimpleTestCase):
    def test_constante_unica_en_decimal(self):
        self.assertEqual(MAX_MONTO_INSTITUCIONAL, Decimal('1000000.00'))
        self.assertIsInstance(MAX_MONTO_INSTITUCIONAL, Decimal)

    def test_limites_inclusivos(self):
        casos = {'0.00': '0.00', '0.01': '0.01', '999999.99': '999999.99', '1000000.00': '1000000.00',
                 '1000000': '1000000.00', 1000000: '1000000.00', '1e6': '1000000.00',
                 Decimal('1E+6'): '1000000.00', 999999.99: '999999.99'}
        for valor, esperado in casos.items():
            with self.subTest(valor=valor):
                self.assertEqual(validar_monto(valor), Decimal(esperado))

    def test_valores_rechazados(self):
        rechazados = (
            '1000000.01', '1000001.00', 1000000.01, Decimal('1000000.001'), '999999.999',
            '-0.01', '-1', '-1000000.00', 'NaN', 'sNaN', 'Infinity', '-Infinity', float('nan'),
            float('inf'), True, False, None, [], [1], {}, {'monto': 1}, 'abc', '1,000,000.00',
            '$5', '', 'e', '1e', '1e6.5',
            # Exponentes extremos, en texto, Decimal, float e int de miles de dígitos.
            '1e999999999', '1E+999999999999999999', '-1e999999999', '1e-999999999',
            '1E-999999999999999999', Decimal('1E+100000'), 1e308, 10 ** 400, 10 ** 5000, '9' * 5000,
        )
        for indice, valor in enumerate(rechazados):
            if isinstance(valor, str) and valor == '':
                continue  # cadena vacía = sin rubro (D3); se comprueba aparte
            with self.subTest(indice=indice, tipo=type(valor).__name__), self.assertRaises(ValidationError):
                validar_monto(valor)
        self.assertEqual(validar_monto(''), Decimal('0.00'))

    def test_historico_sin_cambios_se_admite_y_cualquier_cambio_se_valida(self):
        self.assertEqual(validar_monto('1500000.00', actual=HISTORICO), HISTORICO)
        self.assertEqual(validar_monto(1500000, actual=HISTORICO), HISTORICO)
        for valor in ('1500000.01', '1400000.00', '1500000.001'):
            with self.subTest(valor=valor), self.assertRaises(ValidationError):
                validar_monto(valor, actual=HISTORICO)
        self.assertEqual(validar_monto('10', actual=HISTORICO), Decimal('10.00'))  # bajar es válido
        with self.assertRaises(ValidationError):
            validar_monto('-1', actual=Decimal('-1'))  # un histórico nunca habilita otras reglas


class BasePif(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.admin = User.objects.create_user('l_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.coord = User.objects.create_user('l_coord')
        cls.coord.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        permitir_editar_capacitaciones(cls.coord)
        cls.financiero = User.objects.create_user('l_fin')
        for grupo in ('Coordinador de capacitación', 'Consulta financiera'):
            cls.financiero.groups.add(Group.objects.get(name=grupo))
        permitir_editar_capacitaciones(cls.financiero)

    def setUp(self):
        self.client.raise_request_exception = False
        self.cap = Capacitacion.objects.create(
            codigo='CAP-8B-L', nombre='Original', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proveedor=self.proveedor, horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))

    def post(self, extra, user=None, nombre='Cambiado', cap_id=True):
        self.client.force_login(user or self.admin)
        payload = {'nombre_evento': nombre, **extra}
        if cap_id:
            payload['id'] = str(self.cap.pk)
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def gastos(self):
        return sorted((g.rubro, g.monto_planificado, g.monto_ejecutado) for g in self.cap.gastos.all())


class LimitePifTests(BasePif):
    def test_cada_campo_admite_exactamente_el_limite(self):
        response = self.post({campo: '1000000.00' for campo in CAMPOS_MONTOS_ENTRADA_PIF})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.gastos(), sorted((rubro, MAX_MONTO_INSTITUCIONAL, MAX_MONTO_INSTITUCIONAL)
                                               for rubro in RUBRO.values()))
        # Seis rubros en el límite: el total (6.000.000) no está limitado.
        self.assertEqual(self.cap.gastos.aggregate(total=Sum('monto_ejecutado'))['total'], Decimal('6000000.00'))

    def test_cada_campo_rechaza_un_centimo_mas_sin_cambios(self):
        GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Materiales y Didácticos',
                                         monto_planificado=10, monto_ejecutado=10, estado='Ejecutado')
        antes = self.gastos()
        for campo in CAMPOS_MONTOS_ENTRADA_PIF:
            for valor in ('1000000.01', '1000001.00', 1000000.01, '1e7'):
                with self.subTest(campo=campo, valor=valor):
                    response = self.post({**SEIS_CERO, campo: valor})
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertIn('máximo permitido', response.json()['message'])
                    self.assertEqual(self.gastos(), antes)
                    self.cap.refresh_from_db()
                    self.assertEqual(self.cap.nombre, 'Original')

    def test_null_y_otros_tipos_en_cada_campo_400(self):
        antes = self.gastos()
        for campo in CAMPOS_MONTOS_ENTRADA_PIF:
            for valor in (None, True, [], {}, 'abc', '-0.01', '0.001', 'NaN'):
                with self.subTest(campo=campo, valor=valor):
                    self.assertEqual(self.post({**SEIS_CERO, campo: valor}).status_code, 400)
                    self.assertEqual(self.gastos(), antes)

    def test_alta_sobre_el_limite_no_crea_nada(self):
        response = self.post({**SEIS_CERO, 'inv_honorarios': '1000000.01'}, cap_id=False, nombre='Nueva')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Capacitacion.objects.filter(nombre='Nueva').exists())

    def test_totales_superan_el_limite_individual(self):
        for nombre in ('Evento A', 'Evento B'):
            response = self.post({**SEIS_CERO, 'inv_honorarios': '750000.00'}, cap_id=False, nombre=nombre)
            self.assertEqual(response.status_code, 200, response.content)
        total = GastoCapacitacion.objects.aggregate(total=Sum('monto_ejecutado'))['total']
        self.assertEqual(total, Decimal('1500000.00'))
        PresupuestoAnual.objects.create(anio=2026, monto_total_asignado=Decimal('750000.00'))
        PresupuestoAnual.objects.create(anio=2027, monto_total_asignado=Decimal('750000.00'))
        self.client.force_login(self.admin)
        contexto = self.client.get(reverse('costos:dashboard')).context
        self.assertEqual(contexto['total_ejecutado'], Decimal('1500000.00'))
        self.assertEqual(contexto['total_presupuesto'], Decimal('1500000.00'))

    def test_sin_autorizacion_financiera_403_aunque_respete_el_limite(self):
        for user in (self.coord, self.financiero):
            for valor in ('1000000.00', '1000000.01'):
                with self.subTest(user=user.username, valor=valor):
                    self.assertEqual(self.post({**SEIS_CERO, 'inv_honorarios': valor}, user=user).status_code, 403)
        self.assertFalse(self.cap.gastos.exists())


class HistoricoPifTests(BasePif):
    """Registros previos a D4 por encima del límite: no se alteran ni bloquean otras ediciones."""

    def setUp(self):
        super().setUp()
        GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Inscripción / Honorarios',
                                         monto_planificado=HISTORICO, monto_ejecutado=HISTORICO,
                                         estado='Ejecutado')

    def test_edicion_sin_montos_conserva_el_historico(self):
        self.assertEqual(self.post({}, user=self.coord, nombre='Renombrado').status_code, 200)
        self.assertEqual(self.gastos(), [('Inscripción / Honorarios', HISTORICO, HISTORICO)])

    def test_reenviar_el_historico_sin_cambios_permite_guardar(self):
        # La consola reenvía los seis montos que mostró al guardar cualquier cambio.
        for valor in ('1500000.00', 1500000.0, '1500000'):
            with self.subTest(valor=valor):
                response = self.post({**SEIS_CERO, 'inv_honorarios': valor}, nombre='Renombrado')
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(self.gastos(), [('Inscripción / Honorarios', HISTORICO, HISTORICO)])
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Renombrado')

    def test_modificar_el_historico_o_moverlo_de_rubro_se_valida(self):
        antes = self.gastos()
        for extra in ({'inv_honorarios': '1500000.01'}, {'inv_honorarios': '1400000.00'},
                      {'inv_materiales': '1500000.00'}, {'costo_publicado': '1500000.00'}):
            with self.subTest(extra=extra):
                self.assertEqual(self.post({**SEIS_CERO, **extra}).status_code, 400)
                self.assertEqual(self.gastos(), antes)

    def test_bajar_el_historico_al_limite_es_valido(self):
        self.assertEqual(self.post({**SEIS_CERO, 'inv_honorarios': '1000000.00'}).status_code, 200)
        self.assertEqual(self.gastos(), [('Inscripción / Honorarios', Decimal('1500000.00'),  # solo el ejecutado
                                          MAX_MONTO_INSTITUCIONAL)])

    def test_el_historico_de_otra_capacitacion_no_habilita_el_importe(self):
        otra = Capacitacion.objects.create(
            codigo='CAP-8B-L2', nombre='Otra', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proveedor=self.proveedor, horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
        self.client.force_login(self.admin)
        payload = {'id': str(otra.pk), 'nombre_evento': 'Otra', **SEIS_CERO, 'inv_honorarios': '1500000.00'}
        response = self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(otra.gastos.exists())


class LimiteExcelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        Proveedor.objects.create(nombre='No especificado')
        cls.admin = User.objects.create_superuser('lx_admin')

    def importar(self, *filas):
        self.client.force_login(self.admin)
        archivo = SimpleUploadedFile('p.xlsx', libro_registro(list(filas)), content_type=CONTENT_TYPE_XLSX)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'), {'excel_file': archivo})

    def test_limite_inclusivo_en_cada_columna(self):
        columnas = {f'col{c}': 1000000 for c in range(15, 21)}
        response = self.importar(fila_registro('En el limite', **columnas))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(GastoCapacitacion.objects.filter(monto_ejecutado=MAX_MONTO_INSTITUCIONAL).count(), 6)

    def test_sobre_el_limite_rechaza_toda_la_importacion(self):
        for columna in range(15, 21):
            for valor in (1000000.01, '1000001.00', '1e999999999'):
                with self.subTest(columna=columna, valor=valor):
                    response = self.importar(fila_registro('Valida', col16=750000),
                                             fila_registro('Excede', **{f'col{columna}': valor}))
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertIn(f'Fila 3, columna {columna + 1}', response.json()['message'])
                    self.assertFalse(Capacitacion.objects.exists())
                    self.assertFalse(GastoCapacitacion.objects.exists())

    def test_totales_de_varias_filas_superan_el_limite(self):
        response = self.importar(fila_registro('A', col16=750000), fila_registro('B', col16='750000.00'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(GastoCapacitacion.objects.aggregate(total=Sum('monto_ejecutado'))['total'],
                         Decimal('1500000.00'))


class LimiteFormulariosAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.cap = Capacitacion.objects.create(
            codigo='CAP-8B-A', nombre='Admin', area_formacion=area, tipo_modalidad=modalidad,
            horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))

    def gasto(self, **datos):
        return {'capacitacion': self.cap.pk, 'rubro': 'Otro', 'estado': 'Planificado',
                'monto_planificado': '1', 'monto_ejecutado': '1', **datos}

    def test_alta_respeta_el_limite_inclusivo(self):
        formularios = (
            (GastoCapacitacionForm, lambda v: self.gasto(monto_planificado=v), 'monto_planificado'),
            (GastoCapacitacionForm, lambda v: self.gasto(monto_ejecutado=v), 'monto_ejecutado'),
            (PresupuestoAnualForm, lambda v: {'anio': 2026, 'monto_total_asignado': v}, 'monto_total_asignado'),
            (ProyectoForm, lambda v: {'codigo': 'PRY-L', 'nombre': 'P', 'presupuesto_asignado': v},
             'presupuesto_asignado'),
        )
        for form_class, datos, campo in formularios:
            for valor, valido in (('0.00', True), ('0.01', True), ('999999.99', True), ('1000000.00', True),
                                  ('1000000.01', False), ('1000001.00', False), ('-0.01', False),
                                  ('1.239', False)):
                with self.subTest(form=form_class.__name__, campo=campo, valor=valor):
                    form = form_class(data=datos(valor))
                    self.assertEqual(form.is_valid(), valido, form.errors)
                    self.assertEqual(campo in form.errors, not valido)

    def test_historico_sin_cambios_no_bloquea_la_edicion(self):
        gasto = GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Otro', estado='Planificado',
                                                 monto_planificado=HISTORICO, monto_ejecutado=HISTORICO)
        anual = PresupuestoAnual.objects.create(anio=2025, monto_total_asignado=HISTORICO)
        proyecto = Proyecto.objects.create(codigo='PRY-H', nombre='Histórico', presupuesto_asignado=HISTORICO)
        casos = (
            (GastoCapacitacionForm, gasto, self.gasto(monto_planificado='1500000.00', monto_ejecutado='1500000.00',
                                                     estado='Ejecutado'),
             {'monto_planificado': '1500000.01'}),
            (PresupuestoAnualForm, anual, {'anio': 2025, 'monto_total_asignado': '1500000.00',
                                           'observaciones': 'Nota'},
             {'monto_total_asignado': '1400000.00'}),
            (ProyectoForm, proyecto, {'codigo': 'PRY-H', 'nombre': 'Renombrado', 'presupuesto_asignado': '1500000.00',
                                      'activo': 'on'},
             {'presupuesto_asignado': '1500000.01'}),
        )
        for form_class, instancia, datos, cambio in casos:
            with self.subTest(form=form_class.__name__):
                self.assertTrue(form_class(data=datos, instance=instancia).is_valid())
                self.assertFalse(form_class(data={**datos, **cambio}, instance=instancia).is_valid())
                # En un alta, el mismo importe supera el límite.
                self.assertFalse(form_class(data=datos).is_valid())


class LimitePanelProyectoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user('lp_admin', is_staff=True)
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.historico = Proyecto.objects.create(codigo='PRY-PH', nombre='Histórico', presupuesto_asignado=HISTORICO)

    def editar(self, presupuesto, nombre='Renombrado'):
        self.client.force_login(self.admin)
        self.client.post(reverse('core:catalogo_crud', args=['proyecto', 'editar']),
                         {'id': self.historico.pk, 'codigo': 'PRY-PH', 'nombre': nombre,
                          'presupuesto_asignado': presupuesto, 'activo': 'on'})
        self.historico.refresh_from_db()
        return self.historico.nombre, self.historico.presupuesto_asignado

    def test_alta_con_limite_inclusivo(self):
        self.client.force_login(self.admin)
        url = reverse('core:catalogo_crud', args=['proyecto', 'crear'])
        self.client.post(url, {'codigo': 'PRY-OK', 'nombre': 'Ok', 'presupuesto_asignado': '1000000.00'})
        self.client.post(url, {'codigo': 'PRY-NO', 'nombre': 'No', 'presupuesto_asignado': '1000000.01'})
        self.assertEqual(Proyecto.objects.get(codigo='PRY-OK').presupuesto_asignado, MAX_MONTO_INSTITUCIONAL)
        self.assertFalse(Proyecto.objects.filter(codigo='PRY-NO').exists())

    def test_historico_reenviado_sin_cambios_permite_renombrar(self):
        self.assertEqual(self.editar('1500000.00'), ('Renombrado', HISTORICO))

    def test_cambiar_el_historico_sobre_el_limite_se_rechaza_sin_cambios(self):
        self.assertEqual(self.editar('1500000.01', nombre='No'), ('Histórico', HISTORICO))
        self.assertEqual(self.editar('1000000.00', nombre='Ajustado'), ('Ajustado', MAX_MONTO_INSTITUCIONAL))
