from datetime import date
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils.translation import override
from openpyxl import load_workbook

from apps.capacitaciones.models import Capacitacion
from apps.catalogos.models import AreaFormacion, Proyecto, TipoModalidad
from apps.core.money import format_usd

from .models import GastoCapacitacion, PresupuestoAnual


class MoneyFormatTests(SimpleTestCase):
    def test_usd_is_independent_of_language(self):
        with override('es'):
            for amount, expected in (
                ('0', '$0.00'),
                ('125.50', '$125.50'),
                ('1250.00', '$1,250.00'),
                ('10000.00', '$10,000.00'),
                ('-1250.50', '-$1,250.50'),
                ('1.005', '$1.01'),
            ):
                with self.subTest(amount=amount):
                    self.assertEqual(format_usd(Decimal(amount)), expected)


class MoneyPresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser('pruebas_moneda')
        cls.project = Proyecto.objects.create(
            codigo='FIN', nombre='Finanzas', presupuesto_asignado=Decimal('10000.00'),
        )
        cls.budget = PresupuestoAnual.objects.create(
            anio=2026, proyecto=cls.project, monto_total_asignado=Decimal('1250.00'),
        )
        course = Capacitacion.objects.create(
            codigo='USD', nombre='Capacitación', proyecto=cls.project,
            area_formacion=AreaFormacion.objects.create(codigo='MON', nombre='Moneda'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
            fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 1, 1),
        )
        cls.expense = GastoCapacitacion.objects.create(
            capacitacion=course, rubro='Inscripción / Honorarios',
            monto_planificado=Decimal('125.50'), monto_ejecutado=Decimal('2500.75'),
            estado='Ejecutado', numero_comprobante='USD-001',
        )
        GastoCapacitacion.objects.create(
            capacitacion=course, rubro='Materiales y Didácticos',
            monto_ejecutado=Decimal('-0.25'), estado='Ejecutado',
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_budget_dashboard_and_receipts_show_dollars(self):
        response = self.client.get(reverse('costos:dashboard'))
        for value in ('$1,250.00', '$125.50', '$2,500.50', '-$1,250.50', '$2,500.75', '-$0.25', 'USD-001'):
            self.assertContains(response, value)
        self.assertContains(self.client.get('/'), '$2,500.50')

    def test_admin_lists_and_forms_show_usd(self):
        for model, record, amount, label in (
            ('catalogos_proyecto', self.project, '$10,000.00', 'Presupuesto Asignado (USD)'),
            ('costos_presupuestoanual', self.budget, '$1,250.00', 'Monto Total Asignado (USD)'),
            ('costos_gastocapacitacion', self.expense, '$2,500.75', 'Monto Ejecutado (USD)'),
        ):
            with self.subTest(model=model):
                self.assertContains(self.client.get(reverse(f'admin:{model}_changelist')), amount)
                change = self.client.get(reverse(f'admin:{model}_change', args=[record.pk]))
                self.assertContains(change, label)
        panel = self.client.get('/administracion/', {'tab': 'catalogos', 'subtab': 'proyectos'})
        self.assertContains(panel, '$10,000.00')
        self.assertContains(panel, "'10000.00'")

    def test_excel_formats_numeric_cells_and_keeps_values(self):
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        self.addCleanup(workbook.close)
        register = workbook['Registro']
        for header, cell in zip(register[1][15:22], register[2][15:22]):
            self.assertIn('USD', header.value)
            self.assertEqual(cell.data_type, 'n')
            self.assertEqual(cell.number_format, '"$"#,##0.00;-"$"#,##0.00')
        self.assertEqual([cell.value for cell in register[2][15:22]], [0, 2500.75, -0.25, 0, 0, 0, 2500.50])
        self.assertEqual(register['J2'].number_format, 'General')
