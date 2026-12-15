"""Revisión en un solo lugar: aprobó, no aprobó o pendiente, con la nota y las horas en el mismo formulario."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.catalogos.models import AreaFormacion, Proyecto, Proveedor, TipoModalidad
from apps.core.models import AuditLog
from apps.personas.models import Persona

from .models import Capacitacion, Participacion
from .revision_horas import TABLA_AUDITORIA


class ResultadoParticipanteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test_resultado_admin')
        cls.person = Persona.objects.create(codigo_empleado='RES-01', nombres='Ana', apellidos='Prueba')
        cls.course = Capacitacion.objects.create(
            codigo='RES-01', nombre='Formación de prueba',
            area_formacion=AreaFormacion.objects.create(codigo='RES-AREA', nombre='Área de prueba'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual'),
            proveedor=Proveedor.objects.create(nombre='Proveedor sintético'),
            proyecto=Proyecto.objects.create(codigo='RES-PROY', nombre='Proyecto sintético'),
            fecha_inicio=date(timezone.now().year, 1, 12), fecha_fin=date(timezone.now().year, 1, 12),
            horas_duracion=24, estado='Finalizada',
        )
        cls.part = Participacion.objects.create(capacitacion=cls.course, persona=cls.person)

    def setUp(self):
        self.client.force_login(self.admin)
        self.endpoint = reverse('capacitaciones:revisar_horas', args=[self.course.pk])

    def guardar(self, **values):
        self.part.refresh_from_db()
        payload = {'accion': 'resultado', 'participante': self.part.pk,
                   f'version_{self.part.pk}': self.part.version_revision, **values}
        response = self.client.post(self.endpoint, payload, follow=True)
        self.part.refresh_from_db()
        return [str(m) for m in response.context['messages']]

    def test_aprobo_guarda_nota_y_horas_de_una_vez(self):
        self.guardar(resultado='aprobo', calificacion='92.5', horas_completadas='24', horas_acreditadas='20')
        self.assertEqual(self.part.estado_revision, Participacion.Revision.APROBADO)
        self.assertEqual((self.part.calificacion, self.part.horas_completadas, self.part.horas_reconocidas),
                         (Decimal('92.50'), 24, 20))
        log = AuditLog.objects.get(tabla_afectada=TABLA_AUDITORIA, registro_id=str(self.part.pk))
        self.assertEqual((log.detalles['operacion'], log.detalles['nuevo']['calificacion']), ('resultado', '92.50'))

    def test_horas_acreditadas_vacias_acreditan_las_completadas(self):
        self.guardar(resultado='aprobo', horas_completadas='18', horas_acreditadas='')
        self.assertEqual((self.part.horas_reconocidas, self.part.calificacion), (18, None))

    def test_no_aprobo_pide_motivo_y_no_acredita(self):
        mensajes = self.guardar(resultado='no_aprobo', calificacion='40', horas_completadas='10')
        self.assertIn('Indica el motivo por el que no aprobó.', mensajes)
        self.assertEqual(self.part.estado_revision, Participacion.Revision.INSCRITO)
        self.guardar(resultado='no_aprobo', calificacion='40', horas_completadas='10', motivo='Nota menor a 60')
        self.assertEqual(self.part.estado_revision, Participacion.Revision.RECHAZADO)
        self.assertEqual((self.part.horas_reconocidas, self.part.calificacion), (0, Decimal('40.00')))

    def test_pendiente_guarda_las_horas_que_lleva_sin_acreditar(self):
        self.guardar(resultado='pendiente', calificacion='70', horas_completadas='18', horas_acreditadas='18')
        self.assertEqual(self.part.estado_revision, Participacion.Revision.PENDIENTE)
        self.assertEqual((self.part.horas_completadas, self.part.horas_reconocidas, self.part.horas_acreditadas,
                          self.part.calificacion), (18, 0, 0, Decimal('70.00')))
        self.assertEqual(self.part.estado_horas, 'Pendiente de aprobación')
        log = AuditLog.objects.get(tabla_afectada=TABLA_AUDITORIA, registro_id=str(self.part.pk))
        self.assertEqual((log.detalles['operacion'], log.detalles['nuevo']['estado']), ('resultado', 'Pendiente de aprobación'))
        html = self.client.get(reverse('capacitaciones:detalle', args=[self.course.pk])).content.decode()
        self.assertIn('value="pendiente" checked', html)
        historial = self.client.get(reverse('capacitaciones:historial_horas', args=[self.course.pk, self.part.pk]))
        self.assertContains(historial, 'Lo dejó pendiente')

    def test_pendiente_sin_horas_queda_en_cero_y_luego_se_puede_aprobar(self):
        self.guardar(resultado='pendiente')
        self.assertEqual((self.part.estado_revision, self.part.horas_completadas), (Participacion.Revision.PENDIENTE, 0))
        self.guardar(resultado='aprobo', horas_completadas='24')
        self.assertEqual((self.part.estado_revision, self.part.horas_reconocidas), (Participacion.Revision.APROBADO, 24))

    def test_volver_a_pendiente_un_resultado_guardado_pide_motivo(self):
        self.guardar(resultado='aprobo', horas_completadas='24')
        mensajes = self.guardar(resultado='pendiente', horas_completadas='18')
        self.assertIn('Indica el motivo al cambiar un resultado ya guardado.', mensajes)
        self.assertEqual(self.part.estado_revision, Participacion.Revision.APROBADO)
        self.guardar(resultado='pendiente', horas_completadas='18', motivo='Le faltan 6 horas')
        self.assertEqual((self.part.estado_revision, self.part.horas_reconocidas), (Participacion.Revision.PENDIENTE, 0))

    def test_sin_marcar_resultado_o_con_datos_fuera_de_rango_no_guarda(self):
        casos = [
            ({'horas_completadas': '24'}, 'Marca si aprobó, no aprobó o queda pendiente.'),
            ({'resultado': 'pendiente', 'horas_completadas': '30'}, 'Las horas deben estar entre 0 y 24.'),
            ({'resultado': 'aprobo', 'calificacion': '101', 'horas_completadas': '24'}, 'La nota debe ser un número entre 0 y 100.'),
            ({'resultado': 'aprobo', 'calificacion': 'abc', 'horas_completadas': '24'}, 'La nota debe ser un número entre 0 y 100.'),
            ({'resultado': 'aprobo', 'horas_completadas': '30'}, 'Las horas deben estar entre 0 y 24.'),
            ({'resultado': 'aprobo', 'horas_completadas': '0'}, 'Para marcar que aprobó, las horas acreditadas deben ser mayores que 0.'),
            ({'resultado': 'aprobo', 'horas_completadas': '10', 'horas_acreditadas': '12'}, 'Las horas deben estar entre 0 y 10.'),
        ]
        for datos, mensaje in casos:
            with self.subTest(datos=datos):
                self.assertIn(mensaje, self.guardar(**datos))
                self.assertEqual(self.part.estado_revision, Participacion.Revision.INSCRITO)
                self.assertIsNone(self.part.calificacion)

    def test_cambiar_un_resultado_guardado_pide_motivo(self):
        self.guardar(resultado='aprobo', calificacion='80', horas_completadas='24')
        mensajes = self.guardar(resultado='aprobo', calificacion='85', horas_completadas='24')
        self.assertIn('Indica el motivo al cambiar un resultado ya guardado.', mensajes)
        self.assertEqual(self.part.calificacion, Decimal('80.00'))
        self.guardar(resultado='aprobo', calificacion='85', horas_completadas='24', motivo='Se revisó el examen')
        self.assertEqual(self.part.calificacion, Decimal('85.00'))
        self.guardar(resultado='no_aprobo', horas_completadas='24', motivo='Faltó el trabajo final')
        self.assertEqual((self.part.estado_revision, self.part.horas_reconocidas), (Participacion.Revision.RECHAZADO, 0))
        self.assertEqual(AuditLog.objects.filter(tabla_afectada=TABLA_AUDITORIA).count(), 3)

    def test_la_ficha_muestra_un_solo_formulario_con_aprobo_nota_y_horas(self):
        html = self.client.get(reverse('capacitaciones:detalle', args=[self.course.pk])).content.decode()
        self.assertEqual(html.count('data-resultado-form'), 1)
        for fragmento in ('value="aprobo"', 'value="no_aprobo"', 'value="pendiente"', 'name="calificacion"', 'name="horas_completadas"',
                          'name="horas_acreditadas"', 'value="resultado"', 'Más opciones'):
            self.assertIn(fragmento, html)
        self.assertNotIn('Registrar completadas', html)
