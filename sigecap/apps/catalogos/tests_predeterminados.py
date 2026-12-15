"""Facultades UGB y áreas del PIF cargadas por defecto (migraciones catalogos/0003 y 0004)."""
import importlib
from io import BytesIO

from django.apps import apps
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import reverse
from openpyxl import Workbook

from apps.capacitaciones.models import Capacitacion
from apps.capacitaciones.services.excel_pif import ENCABEZADOS_REGISTRO
from apps.capacitaciones.views import resolver_area_pif

from .models import AreaFormacion, Facultad

carga = importlib.import_module('apps.catalogos.migrations.0003_catalogos_predeterminados_ugb')


def cargar():
    carga.cargar_predeterminados(apps, None)


class CatalogosPredeterminadosTests(TestCase):
    def test_base_vacia_recibe_las_siete_facultades_y_las_siete_areas(self):
        cargar()
        self.assertEqual(
            sorted(Facultad.objects.values_list('codigo', 'nombre')), sorted(carga.FACULTADES_UGB))
        self.assertEqual(
            sorted(AreaFormacion.objects.values_list('codigo', 'nombre')), sorted(carga.AREAS_PIF))
        self.assertFalse(Facultad.objects.filter(activo=False).exists())
        self.assertFalse(AreaFormacion.objects.filter(activo=False).exists())

    def test_cargar_dos_veces_no_repite_nada(self):
        cargar()
        cargar()
        self.assertEqual(Facultad.objects.count(), 7)
        self.assertEqual(AreaFormacion.objects.count(), 7)

    def test_las_que_ya_existen_se_dejan_como_estan(self):
        salud = Facultad.objects.create(codigo='FACU', nombre='  ciencias de la SALUD ', activo=False)
        tecnologia = Facultad.objects.create(codigo='FCT', nombre='Facultad de Ciencia y Tecnologia')
        pedagogia = AreaFormacion.objects.create(codigo='PIF-PED', nombre='Pedagogia')
        cargar()
        self.assertEqual(Facultad.objects.count(), 7)
        self.assertEqual(AreaFormacion.objects.count(), 7)
        salud.refresh_from_db()
        tecnologia.refresh_from_db()
        pedagogia.refresh_from_db()
        self.assertEqual((salud.codigo, salud.nombre, salud.activo), ('FACU', '  ciencias de la SALUD ', False))
        self.assertEqual(tecnologia.nombre, 'Facultad de Ciencia y Tecnologia')
        self.assertEqual(pedagogia.nombre, 'Pedagogia')

    def test_codigo_ocupado_por_otro_nombre_usa_el_siguiente(self):
        AreaFormacion.objects.create(codigo='pif-int', nombre='Interculturalidad')
        Facultad.objects.create(codigo='UGB-POS', nombre='Unidad de Posgrados Antigua')
        cargar()
        self.assertEqual(AreaFormacion.objects.get(nombre='Integral').codigo, 'PIF-INT-2')
        self.assertEqual(Facultad.objects.get(nombre='Facultad de Postgrado').codigo, 'UGB-POS-2')
        self.assertEqual(AreaFormacion.objects.get(codigo='pif-int').nombre, 'Interculturalidad')

    def test_el_excel_sin_tildes_usa_el_area_predeterminada(self):
        cargar()
        request = RequestFactory().post('/')
        request.user = User.objects.create_superuser('carga_areas', 'carga@example.invalid', 'x')
        self.assertEqual(resolver_area_pif(request, 'Pedagogia').codigo, 'PIF-PED')
        self.assertEqual(resolver_area_pif(request, 'virtualidad y herramientas  tecnologicas').codigo, 'PIF-TEC')
        self.assertEqual(AreaFormacion.objects.count(), 7)


carga_0004 = importlib.import_module('apps.catalogos.migrations.0004_facultades_ugb_con_la_regla_del_importador')


class FacultadesConLaReglaDelImportadorTests(TestCase):
    """Auditoría de las correcciones, punto 8: 0003 tomaba «Unidad de X» por «Facultad de X»."""

    def cargar_todo(self):
        cargar()
        carga_0004.cargar_faltantes(apps, None)

    def test_una_unidad_no_cuenta_como_la_facultad(self):
        unidad = Facultad.objects.create(codigo='UCS', nombre='Unidad de Ciencias de la Salud')
        self.cargar_todo()
        oficial = Facultad.objects.get(nombre='Facultad de Ciencias de la Salud')
        self.assertEqual(oficial.codigo, 'UGB-SAL')
        unidad.refresh_from_db()
        self.assertEqual(unidad.nombre, 'Unidad de Ciencias de la Salud')
        self.assertEqual(Facultad.objects.count(), 8)

    def test_la_corta_o_la_completa_ya_cuentan_y_repetir_no_crea_nada(self):
        Facultad.objects.create(codigo='CS', nombre='ciencias de la SALUD')
        Facultad.objects.create(codigo='FIA', nombre='FACULTAD DE INGENIERIA Y ARQUITECTURA')
        self.cargar_todo()
        carga_0004.cargar_faltantes(apps, None)
        self.assertEqual(Facultad.objects.count(), 7)
        self.assertFalse(Facultad.objects.filter(nombre='Facultad de Ciencias de la Salud').exists())

    def test_el_excel_usa_la_facultad_cargada_sin_pedir_permiso_de_alta(self):
        Facultad.objects.create(codigo='UCS', nombre='Unidad de Ciencias de la Salud')
        self.cargar_todo()
        usuario = User.objects.create_user('importa_ucs', is_staff=True)
        usuario.user_permissions.add(*Permission.objects.filter(codename__in=[
            'add_capacitacion', 'add_proveedor', 'add_tipomodalidad', 'add_areaformacion']))
        datos = {0: 'Taller', 1: 'Proveedor', 4: 'Virtual', 5: 'Curso salud', 7: '2026-03-15', 9: 8,
                 12: 'Facultad de Ciencias de la Salud', 14: 'Especialidad'}
        wb, contenido = Workbook(), BytesIO()
        wb.active.title = 'Registro'
        wb.active.append(ENCABEZADOS_REGISTRO)
        wb.active.append([datos.get(c) for c in range(len(ENCABEZADOS_REGISTRO))])
        wb.save(contenido)
        self.client.force_login(usuario)
        response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                    {'excel_file': SimpleUploadedFile('p.xlsx', contenido.getvalue())})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Capacitacion.objects.get(nombre='Curso salud').facultades.get().codigo, 'UGB-SAL')
