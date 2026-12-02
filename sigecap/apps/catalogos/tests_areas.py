from io import BytesIO, StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from apps.capacitaciones.models import Capacitacion

from .management.commands.cargar_areas_pif import AREAS_PIF
from .models import AreaFormacion, TipoModalidad


class CargaAreasPifTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.virtual = AreaFormacion.objects.create(
            codigo='PIF-VIR', nombre='Virtualidad y Herramientas Tecnológicas', descripcion='Registro previo',
        )
        cls.course = Capacitacion.objects.create(
            codigo='TEST-VIR', nombre='Curso virtual', area_formacion=cls.virtual,
            tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
            fecha_inicio='2026-01-01', fecha_fin='2026-01-01',
        )
        cls.admin = get_user_model().objects.create_superuser('prueba_areas_admin')
        cls.reader = get_user_model().objects.create_user('prueba_areas_lector', is_staff=True)
        cls.reader.user_permissions.add(Permission.objects.get(
            content_type__app_label='catalogos', codename='view_areaformacion',
        ))

    def load(self, apply=False):
        output = StringIO()
        call_command('cargar_areas_pif', aplicar=apply, stdout=output, stderr=StringIO())
        return output.getvalue()

    def test_preview_and_idempotent_load_preserve_virtual_area(self):
        before = AreaFormacion.objects.values().get(pk=self.virtual.pk)
        self.assertIn('6 áreas faltantes', self.load())
        self.assertEqual(AreaFormacion.objects.count(), 1)
        self.assertIn('Áreas creadas: 6', self.load(apply=True))
        self.assertCountEqual(
            AreaFormacion.objects.exclude(pk=self.virtual.pk).values_list('codigo', 'nombre', 'activo'),
            [(code, name, True) for code, name in AREAS_PIF],
        )
        loaded = list(AreaFormacion.objects.order_by('pk').values())
        self.assertIn('Áreas creadas: 0', self.load(apply=True))
        self.assertEqual(list(AreaFormacion.objects.order_by('pk').values()), loaded)
        self.assertEqual(AreaFormacion.objects.values().get(pk=self.virtual.pk), before)
        self.course.refresh_from_db()
        self.assertEqual(self.course.area_formacion_id, self.virtual.pk)

    def test_conflicting_code_or_name_blocks_all_writes(self):
        for code, name in (('pif-ped', 'Pedagogía'), ('LEGADO', '  PEDAGOGÍA y  Didáctica Universitaria  ')):
            with self.subTest(code=code):
                area = AreaFormacion.objects.create(codigo=code, nombre=name)
                for apply in (False, True):
                    with self.assertRaisesMessage(CommandError, 'conflictos de código o nombre'):
                        self.load(apply=apply)
                self.assertEqual(set(AreaFormacion.objects.values_list('pk', flat=True)), {self.virtual.pk, area.pk})
                area.delete()

    def test_existing_equivalent_is_skipped_without_rewriting_it(self):
        area = AreaFormacion.objects.create(
            codigo='pif-ped', nombre='  PEDAGOGÍA y  Didáctica Universitaria  ', activo=False,
        )
        before = AreaFormacion.objects.values().get(pk=area.pk)
        self.assertIn('Áreas creadas: 5', self.load(apply=True))
        self.assertEqual(AreaFormacion.objects.values().get(pk=area.pk), before)

    def test_active_areas_are_available_in_course_forms_and_filters(self):
        self.load(apply=True)
        self.client.force_login(self.admin)
        for route, args in (
            ('capacitaciones:crear', []),
            ('capacitaciones:editar', [self.course.pk]),
            ('capacitaciones:lista_clasica', []),
            ('capacitaciones:calendario', []),
            ('capacitaciones:sistema_gestion', []),
        ):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=args))
                for _, name in AREAS_PIF:
                    self.assertContains(response, name)
        area = AreaFormacion.objects.get(codigo='PIF-CUR')
        course = Capacitacion.objects.create(
            codigo='TEST-CUR', nombre='Curso curricular', area_formacion=area,
            tipo_modalidad=self.course.tipo_modalidad,
            fecha_inicio='2026-01-01', fecha_fin='2026-01-01',
        )
        response = self.client.get(reverse('capacitaciones:lista_clasica'), {'area': area.pk})
        self.assertEqual(list(response.context['capacitaciones']), [course])

    def test_reader_cannot_write_catalog_and_authorized_admin_can(self):
        self.client.force_login(self.reader)
        payload = {'tipo_catalogo': 'area', 'codigo': 'TEST-AREA', 'nombre': 'Área de prueba'}
        catalog = reverse('catalogos:administracion')
        self.assertEqual(self.client.post(catalog, payload).status_code, 403)
        for action in ('crear', 'editar', 'eliminar'):
            url = reverse('core:catalogo_crud', args=('area', action))
            self.assertEqual(self.client.post(url, {**payload, 'id': self.virtual.pk}).status_code, 403)
        self.assertEqual(AreaFormacion.objects.count(), 1)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(catalog, payload).status_code, 302)
        self.assertTrue(AreaFormacion.objects.filter(codigo='TEST-AREA').exists())

    def test_excel_resolves_existing_name_and_rejects_code_collision(self):
        self.load(apply=True)
        self.client.force_login(self.admin)
        endpoint = reverse('capacitaciones:importar_excel_pif')
        for index, (name, status) in enumerate(((AREAS_PIF[4][1], 200), ('Pedagogía', 400))):
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(['Encabezado'] * 24)
            row = [''] * 24
            title = f'Capacitación importada {index}'
            row[0], row[5], row[7], row[14] = 'Curso', title, '2026-01-01', name
            sheet.append(row)
            data = BytesIO()
            workbook.save(data)
            workbook.close()
            response = self.client.post(endpoint, {'excel_file': SimpleUploadedFile('areas.xlsx', data.getvalue())})
            self.assertEqual(response.status_code, status, response.content)
            if status == 200:
                self.assertEqual(Capacitacion.objects.get(nombre=title).area_formacion.codigo, 'PIF-INC')
            else:
                self.assertIn('PIF-PED', response.json()['message'])
                self.assertFalse(Capacitacion.objects.filter(nombre=title).exists())
        self.assertEqual(AreaFormacion.objects.count(), 7)
