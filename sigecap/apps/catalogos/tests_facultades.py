from io import BytesIO, StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.capacitaciones.models import Capacitacion, Participacion
from apps.personas.models import CompetenciaMatriz, MatriculaMatrizDocente, Persona

from .management.commands.cargar_facultades_ugb import FACULTADES_UGB
from .models import AreaFormacion, Facultad, TipoModalidad


def codigos_de_prueba():
    return [(name, f'TEST-{index}') for index, name in enumerate(FACULTADES_UGB, start=1)]


def cargar(*, aplicar=False, codigo=()):
    output, warnings = StringIO(), StringIO()
    call_command('cargar_facultades_ugb', aplicar=aplicar, codigo=codigo, stdout=output, stderr=warnings)
    return output.getvalue(), warnings.getvalue()


class CargaFacultadesTests(TestCase):
    def test_preview_and_idempotent_load_on_empty_catalog(self):
        preview, _ = cargar()
        self.assertIn('7 facultades faltantes', preview)
        self.assertFalse(Facultad.objects.exists())
        self.assertIn('Facultades creadas: 7', cargar(aplicar=True, codigo=codigos_de_prueba())[0])
        before = list(Facultad.objects.order_by('nombre').values())
        self.assertCountEqual([row['nombre'] for row in before], FACULTADES_UGB)
        self.assertTrue(all(row['activo'] for row in before))
        self.assertIn('Facultades creadas: 0', cargar(aplicar=True)[0])
        self.assertEqual(list(Facultad.objects.order_by('nombre').values()), before)

    def test_existing_records_duplicates_and_relationships_are_preserved(self):
        official_name = FACULTADES_UGB[-1]
        existing = Facultad.objects.create(
            codigo='TEST-EXISTENTE', nombre='  FACULTAD de   POSTGRADO  ', activo=False,
            descripcion='Registro histórico',
        )
        Facultad.objects.create(codigo='TEST-OTRO', nombre=official_name)
        Facultad.objects.create(codigo='TEST-PARECIDO', nombre='Facultad de Posgrado')
        Facultad.objects.create(codigo='TEST-SEDE', nombre='Sede de prueba')
        person = Persona.objects.create(
            codigo_empleado='TEST-DOCENTE', nombres='Docente', apellidos='Prueba', facultad=existing,
        )
        area = AreaFormacion.objects.create(codigo='TEST-AREA', nombre='Área')
        course = Capacitacion.objects.create(
            codigo='TEST-CAP', nombre='Curso', area_formacion=area,
            tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
            fecha_inicio='2026-01-01', fecha_fin='2026-01-01',
        )
        course.facultades.add(existing)
        participation = Participacion.objects.create(capacitacion=course, persona=person)
        competence = CompetenciaMatriz.objects.create(
            codigo='TEST-COMP', nombre='Competencia', categoria='Formación Académica',
        )
        enrollment = MatriculaMatrizDocente.objects.create(persona=person, competencia=competence)
        before = {row['id']: row for row in Facultad.objects.values()}

        output, warnings = cargar(aplicar=True, codigo=codigos_de_prueba()[:-1])
        self.assertIn('Facultades creadas: 6', output)
        self.assertIn('inactiva', output)
        self.assertIn('Posibles duplicados históricos', warnings)
        self.assertIn('Facultad de Posgrado', warnings)
        self.assertEqual({row['id']: row for row in Facultad.objects.filter(pk__in=before).values()}, before)
        person.refresh_from_db()
        self.assertEqual(person.facultad_id, existing.pk)
        self.assertEqual(list(course.facultades.all()), [existing])
        self.assertTrue(Participacion.objects.filter(pk=participation.pk, persona=person, capacitacion=course).exists())
        self.assertTrue(MatriculaMatrizDocente.objects.filter(pk=enrollment.pk, persona=person).exists())

    def test_rejects_unconfirmed_or_colliding_codes_without_partial_writes(self):
        Facultad.objects.create(codigo='TEST-7', nombre='Registro anterior')
        with self.assertRaisesMessage(CommandError, 'Faltan códigos institucionales confirmados'):
            cargar(aplicar=True)
        with self.assertRaisesMessage(CommandError, 'ya está asignado'):
            cargar(aplicar=True, codigo=codigos_de_prueba())
        self.assertEqual(list(Facultad.objects.values_list('nombre', flat=True)), ['Registro anterior'])


class IntegracionFacultadesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cargar(aplicar=True, codigo=codigos_de_prueba())
        users = get_user_model()
        cls.admin = users.objects.create_superuser('test_facultades_admin')
        cls.reader = users.objects.create_user('test_facultades_lector', is_staff=True)
        cls.reader.user_permissions.add(Permission.objects.get(
            content_type__app_label='catalogos', codename='view_facultad',
        ))
        cls.faculty = Facultad.objects.get(nombre=FACULTADES_UGB[-1])
        cls.person = Persona.objects.create(
            codigo_empleado='TEST-DOCENTE', nombres='Docente', apellidos='Prueba', facultad=cls.faculty,
        )

    def test_faculties_are_available_in_forms_catalog_and_filters(self):
        self.client.force_login(self.admin)
        for url in (
            reverse('personas:crear'),
            reverse('personas:editar', args=[self.person.pk]),
            reverse('catalogos:administracion'),
            reverse('personas:lista'),
            reverse('personas:matriz_docente'),
            reverse('capacitaciones:lista_clasica'),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                for name in FACULTADES_UGB:
                    self.assertContains(response, name)
        response = self.client.get(reverse('personas:lista'), {'facultad': self.faculty.pk})
        self.assertEqual(list(response.context['personas']), [self.person])

    def test_existing_catalog_permissions_control_activation_and_writes(self):
        edit = reverse('core:catalogo_crud', args=['facultad', 'editar'])
        create = reverse('core:catalogo_crud', args=['facultad', 'crear'])
        delete = reverse('core:catalogo_crud', args=['facultad', 'eliminar'])
        self.client.force_login(self.reader)
        self.assertContains(self.client.get(reverse('catalogos:administracion')), self.faculty.nombre)
        for url in (create, edit, delete, reverse('catalogos:administracion')):
            self.assertEqual(self.client.post(url, {
                'tipo_catalogo': 'facultad', 'id': self.faculty.pk,
                'codigo': 'TEST-LECTOR', 'nombre': 'Escritura no autorizada',
            }).status_code, 403)
        self.faculty.refresh_from_db()
        self.assertTrue(self.faculty.activo)
        self.assertEqual(Facultad.objects.count(), 7)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(edit, {'id': self.faculty.pk}).status_code, 302)
        self.faculty.refresh_from_db()
        self.assertFalse(self.faculty.activo)
        self.assertEqual(self.client.post(edit, {'id': self.faculty.pk, 'activo': 'on'}).status_code, 302)
        self.faculty.refresh_from_db()
        self.assertTrue(self.faculty.activo)

    def test_report_uses_faculty_linked_to_training(self):
        course = Capacitacion.objects.create(
            codigo='TEST-CAP', nombre='Curso',
            area_formacion=AreaFormacion.objects.create(codigo='TEST-AREA', nombre='Área'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual'),
            fecha_inicio='2026-01-01', fecha_fin='2026-01-01',
        )
        course.facultades.add(self.faculty)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        self.addCleanup(workbook.close)
        self.assertEqual(workbook['Registro']['M2'].value, self.faculty.nombre)
