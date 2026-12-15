from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from reportlab.platypus import Paragraph

from apps.catalogos.models import AreaFormacion, Proyecto, Proveedor, TipoModalidad
from apps.core.models import AuditLog
from apps.personas.models import CompetenciaMatriz, MatriculaMatrizDocente, Persona

from .models import Capacitacion, Participacion
from .revision_horas import TABLA_AUDITORIA


class RevisionHorasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.admin = users.objects.create_superuser('test_revision_admin')
        cls.reader = users.objects.create_user('test_revision_lector', is_staff=True)
        cls.reader.user_permissions.add(Permission.objects.get(codename='change_participacion'))
        cls.reviewer = users.objects.create_user('test_revision_delegada', is_staff=True)
        cls.reviewer.user_permissions.add(Permission.objects.get(codename='aprobar_horas'))
        cls.person = Persona.objects.create(
            codigo_empleado='REV-01', nombres='Persona', apellidos='Prueba', meta_horas_anuales=65,
        )
        cls.course = Capacitacion.objects.create(
            codigo='REV-01', nombre='Formación de prueba',
            area_formacion=AreaFormacion.objects.create(codigo='REV-AREA', nombre='Área de prueba'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual'),
            proveedor=Proveedor.objects.create(nombre='Proveedor sintético'),
            proyecto=Proyecto.objects.create(codigo='REV-PROY', nombre='Proyecto sintético'),
            fecha_inicio=date(timezone.now().year, 1, 12), fecha_fin=date(timezone.now().year, 1, 12),
            horas_duracion=20, estado='Finalizada',
        )
        cls.part = Participacion.objects.create(capacitacion=cls.course, persona=cls.person)

    def setUp(self):
        self.client.force_login(self.admin)
        self.endpoint = reverse('capacitaciones:revisar_horas', args=[self.course.pk])

    def action(self, action, part=None, **values):
        part = part or self.part
        part.refresh_from_db()
        payload = {'accion': action, 'participante': part.pk, f'version_{part.pk}': part.version_revision, **values}
        result = self.client.post(self.endpoint, payload)
        part.refresh_from_db()
        return result

    def test_new_enrollment_and_model_do_not_credit_hours(self):
        extra = Persona.objects.create(codigo_empleado='REV-02', nombres='Nuevo', apellidos='Docente')
        with self.assertRaisesMessage(ValidationError, 'sin horas acreditadas'):
            Participacion.objects.create(capacitacion=self.course, persona=extra, horas_acreditadas=20)
        response = self.client.post(reverse('capacitaciones:inscribir', args=[self.course.pk]), {
            'persona_id': extra.pk, 'horas_acreditadas': 20, 'estado_asistencia': 'Aprobó',
        })
        self.assertEqual(response.status_code, 302)
        part = Participacion.objects.get(persona=extra)
        self.assertEqual((part.horas_acreditadas, part.estado_asistencia, extra.horas_anio_actual), (0, 'Inscrito', 0))

    def test_enrollment_validates_score_and_keeps_existing_record_on_repeat(self):
        extra = Persona.objects.create(codigo_empleado='REV-VALIDAR', nombres='Docente', apellidos='Prueba')
        url = reverse('capacitaciones:inscribir', args=[self.course.pk])
        for grade in ('-1', '100.01', 'abc'):
            self.client.post(url, {'persona_id': extra.pk, 'calificacion': grade})
            self.assertFalse(Participacion.objects.filter(capacitacion=self.course, persona=extra).exists())
        self.client.post(url, {'persona_id': extra.pk, 'calificacion': '0'})
        original = Participacion.objects.get(capacitacion=self.course, persona=extra)
        self.client.post(url, {'persona_id': extra.pk, 'calificacion': '95'})
        current = Participacion.objects.get(capacitacion=self.course, persona=extra)
        self.assertEqual((current.pk, current.calificacion, current.horas_acreditadas), (original.pk, 0, 0))

    def test_partial_approval_is_single_and_updates_reports_and_individual_goal(self):
        self.assertEqual(self.person.horas_anio_actual, 0)
        self.action('registrar', horas_completadas=16)
        self.assertEqual((self.part.estado_revision, self.part.horas_reconocidas), ('pendiente', 0))
        old_version = self.part.version_revision
        self.action('aprobar', horas_acreditadas=13)
        self.action('aprobar', horas_acreditadas=13, **{f'version_{self.part.pk}': old_version})
        self.action('aprobar', horas_acreditadas=13)
        self.assertEqual((self.part.horas_acreditadas, self.part.revision_por, self.person.horas_anio_actual),
                         (13, self.admin, 13))
        self.assertEqual(AuditLog.objects.filter(tabla_afectada=TABLA_AUDITORIA).count(), 2)
        self.assertEqual(self.person.meta_horas_anuales, 65)
        self.assertEqual(self.person.porcentaje_meta_anual, 20)
        portal = self.client.get(reverse('personas:portal_docente'), {'docente': self.person.pk})
        self.assertEqual((portal.context['horas_anio'], portal.context['horas_faltantes']), (13, 52))
        self.assertContains(portal, '13 h acreditadas')
        dashboard = self.client.get(reverse('core:dashboard'))
        self.assertEqual((dashboard.context['total_horas'], dashboard.context['total_horas_completadas'],
                          dashboard.context['total_horas_acreditadas']), (20, 16, 13))
        report = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        with BytesIO(report.content) as content:
            wb = load_workbook(content)
            self.addCleanup(wb.close)
            participants = wb['Participantes Normalizados']
            self.assertEqual([participants[c].value for c in ('G2', 'K2', 'L2', 'M2')], [20, 16, 13, 'Aprobado'])
        with patch('apps.personas.views.Paragraph', wraps=Paragraph) as paragraph:
            pdf = self.client.get(reverse('personas:descargar_constancia_pdf', args=[self.person.pk]))
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(any('13 acreditadas' in str(call.args[0]) for call in paragraph.call_args_list))

    def test_limits_rejection_and_correction_are_audited(self):
        for invalid in (-1, 21, '5.5'):
            self.action('registrar', horas_completadas=invalid)
        self.assertIsNone(self.part.horas_completadas)
        self.action('registrar', horas_completadas=12)
        self.action('aprobar', horas_acreditadas=13)
        self.assertEqual(self.part.estado_revision, 'pendiente')
        self.action('rechazar')
        self.assertEqual(self.part.estado_revision, 'pendiente')
        self.action('rechazar', motivo='Asistencia sin respaldo')
        self.assertEqual((self.part.estado_revision, self.person.horas_anio_actual), ('rechazado', 0))
        self.action('corregir', horas_completadas=10, horas_acreditadas=8)
        self.assertEqual(self.part.estado_revision, 'rechazado')
        self.action('corregir', horas_completadas=10, horas_acreditadas=8, motivo='Se verificó el acta')
        self.assertEqual((self.part.estado_revision, self.person.horas_anio_actual), ('aprobado', 8))
        event = AuditLog.objects.filter(tabla_afectada=TABLA_AUDITORIA).first()
        self.assertEqual((event.usuario, event.detalles['operacion'], event.detalles['motivo']),
                         (self.admin, 'corregir', 'Se verificó el acta'))
        self.assertEqual(event.detalles['anterior']['horas_acreditadas'], 0)
        self.assertEqual(event.detalles['nuevo']['horas_acreditadas'], 8)
        history = self.client.get(reverse('capacitaciones:historial_horas', args=[self.course.pk, self.part.pk]))
        self.assertContains(history, 'Se verificó el acta')
        for fragmento in ('id="historial-decisiones" class="historial-cambios"', '<ol class="lista-filas">',
                          'Motivo: Se verificó el acta', 'class="etiqueta c-naranja">Corrección',
                          'class="etiqueta c-rosa">Rechazó', 'class="etiqueta c-azul">Horas'):
            self.assertContains(history, fragmento)
        self.assertNotContains(history, 'pp-timeline')

    def test_batch_requires_confirmation_and_rolls_back_on_invalid_selection(self):
        other = Persona.objects.create(codigo_empleado='REV-03', nombres='Segunda', apellidos='Prueba')
        part = Participacion.objects.create(capacitacion=self.course, persona=other)
        self.action('registrar', horas_completadas=10)
        payload = {'accion': 'aprobar_lote', 'participantes': [self.part.pk, part.pk],
                   f'version_{self.part.pk}': self.part.version_revision, f'version_{part.pk}': part.version_revision}
        self.client.post(self.endpoint, payload)
        self.client.post(self.endpoint, {**payload, 'confirmar_lote': 'si'})
        self.assertFalse(Participacion.objects.filter(Participacion.acreditadas()).exists())
        self.action('registrar', part, horas_completadas=15)
        response = self.client.post(self.endpoint, {
            **payload, 'confirmar_lote': 'si', f'version_{part.pk}': part.version_revision,
        })
        self.assertEqual(response.status_code, 302)
        self.assertCountEqual(
            Participacion.objects.filter(Participacion.acreditadas()).values_list('horas_acreditadas', flat=True),
            [10, 15],
        )

    def test_permission_csrf_and_course_scope(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.action('registrar', horas_completadas=10).status_code, 403)
        self.assertEqual(self.client.get(self.endpoint).status_code, 405)
        self.client.force_login(self.reviewer)
        self.assertEqual(self.action('registrar', horas_completadas=10).status_code, 302)
        self.assertEqual(self.part.revision_por, self.reviewer)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin)
        self.assertEqual(csrf_client.post(self.endpoint, {
            'accion': 'aprobar', 'participante': self.part.pk, 'horas_acreditadas': 8,
        }).status_code, 403)
        self.client.post(self.endpoint, {'accion': 'aprobar', 'participante': self.person.pk, 'horas_acreditadas': 8})
        self.part.refresh_from_db()
        self.assertEqual(self.part.estado_revision, 'pendiente')

    def test_pif_keeps_participations_and_blocks_reductions_and_withdrawals(self):
        self.action('registrar', horas_completadas=18)
        self.action('aprobar', horas_acreditadas=15)
        previous = Participacion.objects.values().get(pk=self.part.pk)
        payload = {
            'id': str(self.course.pk), 'nombre_evento': 'Formación editada',
            'horas_totales': 20, 'area_pif': self.course.area_formacion.nombre,
            'codigo_proyecto': self.course.proyecto.codigo, 'proveedor': self.course.proveedor.nombre,
            'fecha_inicio': self.course.fecha_inicio.isoformat(), 'estado': 'Finalizada', 'asistentes': [],
        }
        new_person = Persona.objects.create(
            codigo_empleado='REV-PIF', nombres='Persona', apellidos='PIF', cargo_actual='Docente',
        )
        payload['asistentes'] = [{
            'persona_id': str(new_person.pk), 'nombre': new_person.nombre_completo, 'puesto': 'Docente',
        }]
        url = reverse('capacitaciones:guardar_pif')
        self.assertEqual(self.client.post(url, payload, content_type='application/json').status_code, 200)
        new_part = Participacion.objects.get(capacitacion=self.course, persona=new_person)
        self.assertEqual((new_part.estado_asistencia, new_part.horas_acreditadas), ('Inscrito', 0))
        self.assertEqual(self.client.post(url, {**payload, 'horas_totales': 14},
                                          content_type='application/json').status_code, 400)
        self.course.refresh_from_db()
        self.assertEqual(self.course.horas_duracion, 20)
        self.client.post(reverse('capacitaciones:eliminar_participante', args=[self.course.pk, self.part.pk]))
        self.assertEqual(Participacion.objects.values().get(pk=self.part.pk), previous)
        self.assertEqual(self.client.post(reverse('capacitaciones:eliminar_pif', args=[self.course.pk])).status_code, 409)

    def test_qr_excel_and_matrix_do_not_credit(self):
        qr = self.client.post(reverse('capacitaciones:asistencia_qr', args=[self.course.pk]),
                              {'identificador': self.person.codigo_empleado})
        self.assertContains(qr, 'La acreditación requiere revisión administrativa')
        self.part.refresh_from_db()
        self.assertEqual((self.part.estado_asistencia, self.part.horas_acreditadas), ('Asistió', 0))
        workbook = Workbook()
        workbook.active.append(['Columna'] * 24)
        row = [''] * 24
        row[0], row[5], row[7], row[9] = 'Taller', 'Curso de Excel', '2026-01-12', 20
        row[10], row[13], row[14] = self.person.nombre_completo, self.course.proyecto.codigo, self.course.area_formacion.nombre
        workbook.active.append(row)
        data = BytesIO()
        workbook.save(data)
        workbook.close()
        response = self.client.post(reverse('capacitaciones:importar_excel_pif'),
                                    {'excel_file': SimpleUploadedFile('formacion.xlsx', data.getvalue())})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Participacion.objects.get(capacitacion__nombre='Curso de Excel').horas_acreditadas, 0)
        competence = CompetenciaMatriz.objects.create(codigo='REV-COMP', nombre='Competencia')
        self.client.post(reverse('personas:matricular_docente_matriz'),
                         {'persona_id': self.person.pk, 'competencia_id': competence.pk, 'estado': 'Aprobado'})
        self.assertTrue(MatriculaMatrizDocente.objects.filter(persona=self.person, estado='Aprobado').exists())
        self.assertEqual(self.person.horas_anio_actual, 0)

    def test_admin_change_cannot_supply_review_fields(self):
        admin_url = reverse('admin:capacitaciones_participacion_change', args=[self.part.pk])
        form = self.client.get(admin_url).context['adminform'].form
        for field in ('estado_asistencia', 'estado_revision', 'horas_acreditadas', 'horas_completadas', 'revision_por'):
            self.assertNotIn(field, form.fields)
        self.client.post(admin_url, {'observaciones': 'Nota existente', 'horas_acreditadas': 18,
                                     'estado_revision': 'aprobado', 'estado_asistencia': 'Aprobó'})
        self.part.refresh_from_db()
        self.assertEqual((self.part.observaciones, self.part.horas_acreditadas, self.part.estado_revision),
                         ('Nota existente', 0, 'inscrito'))


class MigracionRevisionHorasTests(TransactionTestCase):
    def test_migration_leaves_legacy_rows_and_permissions_intact(self):
        old = [('capacitaciones', '0003_capacitacion_asistencia_qr_habilitada')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        try:
            apps = executor.loader.project_state(old).apps
            Areas, Types = apps.get_model('catalogos', 'AreaFormacion'), apps.get_model('catalogos', 'TipoModalidad')
            Courses, People = apps.get_model('capacitaciones', 'Capacitacion'), apps.get_model('personas', 'Persona')
            Legacy = apps.get_model('capacitaciones', 'Participacion')
            course = Courses.objects.create(
                codigo='LEGACY', nombre='Formación histórica', horas_duracion=30,
                area_formacion=Areas.objects.create(codigo='LEGACY', nombre='Área histórica'),
                tipo_modalidad=Types.objects.create(tipo='Taller', modalidad='Virtual'),
                fecha_inicio='2026-01-01', fecha_fin='2026-01-01',
            )
            for index in range(9):
                person = People.objects.create(codigo_empleado=f'LEG-{index}', nombres='Persona', apellidos='Histórica')
                Legacy.objects.create(capacitacion=course, persona=person,
                                      estado_asistencia='Aprobó' if index < 8 else 'Inscrito',
                                      horas_acreditadas=30 if index < 8 else 0)
            fields = [field.attname for field in Legacy._meta.concrete_fields]
            previous = list(Legacy.objects.order_by('pk').values_list(*fields))
        finally:
            MigrationExecutor(connection).migrate(latest)

        self.assertEqual(list(Participacion.objects.order_by('pk').values_list(*fields)), previous)
        historical = Participacion.objects.filter(Participacion.acreditadas())
        self.assertEqual(historical.count(), 8)
        self.assertEqual(sum(part.horas_reconocidas for part in historical), 240)
        self.assertTrue(all(part.estado_horas == 'Acreditación histórica' and part.revision_en is None
                            and part.revision_por is None for part in historical))
        self.assertEqual(Participacion.objects.get(estado_asistencia='Inscrito').horas_reconocidas, 0)
