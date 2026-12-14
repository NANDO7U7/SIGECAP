"""«Terminó la formación»: suspensión, regreso, historial y qué inscripciones se admiten."""
import json
from datetime import date, timedelta

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.capacitaciones.models import Capacitacion, Participacion
from apps.catalogos.models import Proveedor
from apps.core.fabricas_pruebas import crear_catalogos, crear_persona
from apps.core.models import AuditLog

from .formacion import cambiar_formacion
from .models import CambioFormacion, CompetenciaMatriz, MatriculaMatrizDocente

FIN, REGRESO = CambioFormacion.FIN, CambioFormacion.REGRESO


class FormacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.admin = User.objects.create_user('formacion_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.coordinador = User.objects.create_user('formacion_coord')
        cls.coordinador.groups.add(Group.objects.get(name='Coordinador de capacitación'))
        cls.persona = crear_persona(cls.catalogos)
        cls.hoy = timezone.localdate()

    def setUp(self):
        self.client.force_login(self.admin)
        self.ficha = reverse('personas:ficha', args=[self.persona.pk])
        self.url = reverse('personas:formacion', args=[self.persona.pk])

    def capacitacion(self, codigo, fecha):
        return Capacitacion.objects.create(
            codigo=codigo, nombre=f'Curso {codigo}', area_formacion=self.catalogos['area'],
            tipo_modalidad=self.catalogos['modalidad'], fecha_inicio=fecha, fecha_fin=fecha, horas_duracion=8)

    def suspender(self):
        cambiar_formacion(self.persona.pk, FIN, self.admin)
        self.persona.refresh_from_db()

    def inscrita(self, cap):
        return cap.participaciones.filter(persona=self.persona).exists()

    def test_termina_regresa_y_queda_historial(self):
        self.assertContains(self.client.get(self.ficha), 'Sí, terminó la formación')
        response = self.client.post(self.url, {'tipo': FIN}, follow=True)
        self.assertContains(response, 'quedó suspendido')
        self.assertContains(response, 'Terminó la formación el')
        self.persona.refresh_from_db()
        self.assertFalse(self.persona.activo)
        # Repetirlo no duplica el historial.
        self.assertContains(self.client.post(self.url, {'tipo': FIN}, follow=True), 'ya estaba suspendido')
        response = self.client.post(self.url, {'tipo': REGRESO}, follow=True)
        self.assertContains(response, 'vuelve a estar activo')
        self.assertContains(response, 'Historial de formación')
        self.persona.refresh_from_db()
        self.assertTrue(self.persona.activo)
        self.assertEqual([(c.tipo, c.usuario) for c in self.persona.cambios_formacion.all()],
                         [(REGRESO, self.admin), (FIN, self.admin)])
        self.assertEqual(AuditLog.objects.filter(tabla_afectada='personas', registro_id=str(self.persona.pk)).count(), 2)

    def test_solo_quien_puede_dar_de_baja(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.post(self.url, {'tipo': 'otro'})
        self.client.force_login(self.coordinador)
        self.assertNotContains(self.client.get(self.ficha), self.url)
        self.assertEqual(self.client.post(self.url, {'tipo': FIN}).status_code, 403)
        self.assertFalse(CambioFormacion.objects.exists())

    def test_listas(self):
        otra = crear_persona(self.catalogos)
        self.suspender()
        lista = reverse('personas:lista')
        self.assertEqual(list(self.client.get(lista).context['personas']), [otra])
        self.assertEqual(list(self.client.get(lista, {'estado': 'terminaron'}).context['personas']), [self.persona])
        matriz = self.client.get(reverse('personas:matriz_docente'))
        self.assertEqual([fila['docente'] for fila in matriz.context['matriz_filas']], [otra])

    def test_suspendido_no_entra_en_cursos_nuevos_por_ninguna_via(self):
        previa = self.capacitacion('F1', self.hoy)
        Participacion.objects.create(capacitacion=previa, persona=self.persona)
        self.suspender()
        nueva = self.capacitacion('F2', self.hoy + timedelta(days=1))
        Capacitacion.objects.update(asistencia_qr_habilitada=True)
        inscribir = {'persona_id': str(self.persona.pk)}
        response = self.client.post(reverse('capacitaciones:inscribir', args=[nueva.pk]), inscribir, follow=True)
        self.assertContains(response, 'está suspendido')
        qr = {'identificador': self.persona.codigo_empleado}
        response = self.client.post(reverse('capacitaciones:asistencia_qr', args=[nueva.pk]), qr, follow=True)
        self.assertContains(response, 'está suspendido')
        with self.assertRaisesMessage(ValidationError, 'está suspendido'):
            Participacion(capacitacion=nueva, persona=self.persona).full_clean()  # Django Admin
        self.assertFalse(self.inscrita(nueva))
        # Donde ya estaba inscrito puede registrar su asistencia.
        self.client.post(reverse('capacitaciones:asistencia_qr', args=[previa.pk]), qr)
        self.assertEqual(previa.participaciones.get().estado_asistencia, 'Asistió')

    def test_consola_pif(self):
        Proveedor.objects.create(nombre='No especificado')
        self.suspender()

        def guardar(fecha):
            return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps({
                'nombre_evento': f'Evento {fecha}', 'tipo': self.catalogos['modalidad'].tipo,
                'modalidad': self.catalogos['modalidad'].modalidad, 'area_pif': self.catalogos['area'].nombre,
                'fecha_inicio': fecha.isoformat(), 'horas_totales': 8,
                'asistentes': [{'nombre': self.persona.nombre_completo, 'persona_id': str(self.persona.pk),
                                'puesto': self.persona.cargo_actual or 'Docente'}],
            }), content_type='application/json')

        antes = Capacitacion.objects.count()
        response = guardar(self.hoy + timedelta(days=1))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('está suspendido', response.json()['message'])
        self.assertEqual(Capacitacion.objects.count(), antes)  # no queda el curso a medias
        # Un curso anterior a su salida completa su historial.
        self.assertEqual(guardar(date(2026, 1, 5)).status_code, 200)
        self.assertEqual(self.persona.participaciones.count(), 1)

    def test_al_regresar_se_puede_inscribir(self):
        self.suspender()
        cambiar_formacion(self.persona.pk, REGRESO, self.admin)
        nueva = self.capacitacion('F3', self.hoy + timedelta(days=1))
        self.client.post(reverse('capacitaciones:inscribir', args=[nueva.pk]), {'persona_id': str(self.persona.pk)})
        self.assertTrue(self.inscrita(nueva))

    def test_editar_datos_no_reactiva(self):
        """El formulario abierto antes de la suspensión no la deshace al guardar."""
        from .forms import PersonaForm
        form = PersonaForm({'nombres': 'Nuevo'}, instance=self.persona)
        self.suspender()
        self.persona.activo = True  # copia vieja en memoria
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.persona.refresh_from_db()
        self.assertEqual((self.persona.nombres, self.persona.activo), ('Nuevo', False))

    def test_el_avance_de_un_suspendido_no_cambia(self):
        competencia = CompetenciaMatriz.objects.create(codigo='F-COMP', nombre='Competencia',
                                                       categoria='Formación Integral')
        self.suspender()
        response = self.client.post(reverse('personas:matricular_docente_matriz'), {
            'persona_id': str(self.persona.pk), 'competencia_id': str(competencia.pk), 'estado': 'Aprobado'}, follow=True)
        self.assertContains(response, 'terminó la formación')
        self.assertFalse(MatriculaMatrizDocente.objects.exists())
