"""Protección de los gastos en guardar_capacitacion_pif_api y en la importación Excel."""
import io
import json
from datetime import date
from decimal import Decimal

import openpyxl
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.core.fabricas_pruebas import permitir_editar_capacitaciones
from apps.costos.models import GastoCapacitacion

from .models import Capacitacion

MONTOS = {
    'costo_publicado': 100, 'inv_honorarios': 40, 'inv_materiales': 10,
    'viaticos_alimentacion': 0, 'gastos_transporte': 0, 'gastos_alojamiento': 0,
}


class ProteccionGastosPifTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        Proveedor.objects.create(nombre='No especificado')
        User = get_user_model()
        cls.coordinador = User.objects.create_user('coord_gastos')
        cls.coordinador.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        permitir_editar_capacitaciones(cls.coordinador)
        cls.administrador = User.objects.create_user('admin_gastos')
        cls.administrador.groups.add(Group.objects.get(name='Administrador'))

    def setUp(self):
        self.cap = Capacitacion.objects.create(
            codigo='CAP-GAS-1', nombre='Original', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proyecto=self.proyecto,
            fecha_inicio=date(2026, 3, 2), fecha_fin=date(2026, 3, 2),
        )
        GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Materiales y Didácticos',
                                         monto_planificado=55, monto_ejecutado=55, estado='Ejecutado')

    def guardar(self, usuario, **extra):
        self.client.force_login(usuario)
        payload = {
            'id': str(self.cap.pk), 'nombre_evento': 'Editado', 'area_pif': 'Especialidad',
            'codigo_proyecto': 'IGA004', 'proveedor': 'No especificado', 'fecha_inicio': '2026-03-02',
            'estado': 'Planificada', **extra,
        }
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def montos_guardados(self):
        return sorted(GastoCapacitacion.objects.filter(capacitacion=self.cap)
                      .values_list('rubro', 'monto_ejecutado'))

    def test_payload_sin_montos_conserva_los_gastos(self):
        antes = self.montos_guardados()
        response = self.guardar(self.coordinador)
        self.assertEqual(response.status_code, 200, response.content)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Editado')
        self.assertEqual(self.montos_guardados(), antes)

    def test_montos_sin_permiso_de_costos_dan_403_y_no_cambian_nada(self):
        antes = self.montos_guardados()
        response = self.guardar(self.coordinador, **MONTOS)
        self.assertEqual(response.status_code, 403)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Original')
        self.assertEqual(self.montos_guardados(), antes)

    def test_montos_en_cero_sin_permiso_tambien_se_rechazan(self):
        # Enviar ceros equivale a borrar los gastos: no basta con no tener importes.
        response = self.guardar(self.coordinador, **{campo: 0 for campo in MONTOS})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(self.montos_guardados()), 1)

    def test_administrador_reescribe_los_gastos(self):
        response = self.guardar(self.administrador, **MONTOS)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.montos_guardados(), [
            ('Inscripción / Honorarios', Decimal('40.00')),
            ('Materiales y Didácticos', Decimal('10.00')),
            ('Otro', Decimal('100.00')),
        ])

    def test_perfil_pif_indica_si_puede_editar_montos(self):
        for usuario, esperado in ((self.coordinador, False), (self.administrador, True)):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                perfil = self.client.get(reverse('capacitaciones:sistema_gestion')).context['current_user_profile']
                self.assertIs(perfil['can_edit_costos'], esperado)


class ProteccionGastosImportacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        Proveedor.objects.create(nombre='No especificado')
        cls.coordinador = get_user_model().objects.create_user('coord_import')
        cls.coordinador.groups.add(Group.objects.get(name='Coordinador de capacitación'))

    def importar(self, honorarios):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Tipo'] + ['Col'] * 22)
        fila = [''] * 23
        fila[0], fila[4], fila[5], fila[7], fila[9], fila[16] = 'Taller', 'Virtual', 'Curso importado', '2026-05-04', 4, honorarios
        ws.append(fila)
        contenido = io.BytesIO()
        wb.save(contenido)
        self.client.force_login(self.coordinador)
        archivo = SimpleUploadedFile('plantilla.xlsx', contenido.getvalue())
        return self.client.post(reverse('capacitaciones:importar_excel_pif'), {'excel_file': archivo})

    def test_filas_con_montos_exigen_permiso_de_costos_y_revierten_todo(self):
        response = self.importar(honorarios=250)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Capacitacion.objects.filter(nombre='Curso importado').exists())
        self.assertFalse(GastoCapacitacion.objects.exists())

    def test_filas_sin_montos_se_importan_sin_permiso_de_costos(self):
        response = self.importar(honorarios='')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Capacitacion.objects.filter(nombre='Curso importado').exists())
        self.assertFalse(GastoCapacitacion.objects.exists())
