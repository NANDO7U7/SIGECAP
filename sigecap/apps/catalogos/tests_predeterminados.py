"""Facultades UGB y áreas del PIF cargadas por defecto (migración catalogos/0003)."""
import importlib

from django.apps import apps
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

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
