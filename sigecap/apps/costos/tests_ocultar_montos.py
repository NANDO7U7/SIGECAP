"""Sin costos.view_gastocapacitacion no se calculan ni se envían montos (comprobado en el servidor)."""
import io
import json
from datetime import date
from unittest.mock import patch

import openpyxl
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.views import CAMPOS_MONTOS_PIF
from apps.catalogos.models import AreaFormacion, Proyecto, TipoModalidad

from .models import GastoCapacitacion

MONTO = '4321.99'          # importe reconocible en cualquier respuesta
PRESUPUESTO = '98765.43'   # presupuesto aprobado del proyecto


class OcultarMontosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.proyecto = Proyecto.objects.create(codigo='MNT01', nombre='Proyecto Montos', presupuesto_asignado=PRESUPUESTO)
        cls.cap = Capacitacion.objects.create(
            codigo='CAP-MNT-1', nombre='Curso con gastos', proyecto=cls.proyecto,
            area_formacion=AreaFormacion.objects.create(codigo='A-MNT', nombre='Área montos'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
            # Año actual: la Consola PIF muestra por defecto solo el año en curso (?anio=).
            fecha_inicio=date(timezone.localdate().year, 4, 6),
            fecha_fin=date(timezone.localdate().year, 4, 6), estado='Finalizada',
        )
        GastoCapacitacion.objects.create(capacitacion=cls.cap, rubro='Inscripción / Honorarios',
                                         monto_planificado=MONTO, monto_ejecutado=MONTO, estado='Ejecutado')
        User = get_user_model()
        cls.usuarios = {}
        for nombre, grupos in {
            'Administrador': ['Administrador'],
            'Coordinador': ['Coordinador de capacitación'],
            'Registro': ['Registro de asistencia'],
            'Consulta': ['Consulta'],
            'Consulta + financiera': ['Consulta', 'Consulta financiera'],
        }.items():
            usuario = User.objects.create_user(nombre.lower().replace(' ', '_').replace('+', 'y'))
            usuario.groups.add(*Group.objects.filter(name__in=grupos))
            cls.usuarios[nombre] = usuario
    VEN_MONTOS = {'Administrador', 'Consulta + financiera'}

    def como(self, nombre):
        self.client.force_login(self.usuarios[nombre])

    def test_consola_pif_no_envia_montos_ni_presupuesto(self):
        for nombre in self.usuarios:
            with self.subTest(usuario=nombre):
                self.como(nombre)
                response = self.client.get(reverse('capacitaciones:sistema_gestion'))
                caps = json.loads(response.context['capacitaciones_json'])
                proyectos = json.loads(response.context['proyectos_json'])
                ve = nombre in self.VEN_MONTOS
                self.assertEqual(any(campo in caps[0] for campo in CAMPOS_MONTOS_PIF), ve)
                self.assertEqual(bool(proyectos), ve)
                self.assertEqual(MONTO in response.content.decode(), ve)
                self.assertEqual(PRESUPUESTO.split('.')[0] in response.content.decode(), ve)
                self.assertIs(response.context['current_user_profile']['can_view_costos'], ve)

    def test_sin_proyectos_no_se_envia_el_presupuesto_de_reserva(self):
        Proyecto.objects.update(activo=False)
        self.como('Consulta')
        response = self.client.get(reverse('capacitaciones:sistema_gestion'))
        self.assertEqual(json.loads(response.context['proyectos_json']), {})
        self.assertNotIn('2500', response.content.decode())

    def test_sin_permiso_ni_siquiera_se_consultan_los_gastos(self):
        self.como('Coordinador')
        with patch('apps.capacitaciones.views.montos_capacitacion_pif') as montos:
            self.client.get(reverse('capacitaciones:sistema_gestion'))
            self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        montos.assert_not_called()

    def test_dashboard(self):
        for nombre in ('Administrador', 'Coordinador', 'Registro', 'Consulta', 'Consulta + financiera'):
            with self.subTest(usuario=nombre):
                self.como(nombre)
                response = self.client.get(reverse('core:dashboard'))
                ve = nombre in self.VEN_MONTOS
                self.assertEqual(response.context['presupuesto_ejecutado'] is not None, ve)
                self.assertEqual('Gasto Ejecutado' in response.content.decode(), ve)

    def test_detalle(self):
        for nombre in ('Administrador', 'Coordinador', 'Consulta'):
            with self.subTest(usuario=nombre):
                self.como(nombre)
                response = self.client.get(reverse('capacitaciones:detalle', args=[self.cap.pk]))
                self.assertEqual(len(response.context['gastos']), 1 if nombre == 'Administrador' else 0)

    def test_exportar_excel_deja_vacias_las_columnas_de_costos(self):
        for nombre, ve in (('Administrador', True), ('Consulta', False)):
            with self.subTest(usuario=nombre):
                self.como(nombre)
                response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
                hoja = openpyxl.load_workbook(io.BytesIO(response.content))['Registro']
                fila = [celda.value for celda in hoja[2]]
                self.assertEqual(len(fila), 24)  # formato de plantilla intacto
                costos = fila[15:22]
                if ve:
                    self.assertEqual(costos[1], float(MONTO))
                else:
                    self.assertEqual(costos, [None] * 7)
                    self.assertEqual(fila[5], 'Curso con gastos')  # el resto sí se exporta
