"""Auditoría de los PR #9 a #14, lote 2: ver a una persona no basta para ver su trayectoria.

El portal, la ficha y la constancia solo pedían personas.view_persona y mostraban sus capacitaciones
con notas y horas (permiso capacitaciones.view_participacion) y su avance en la Matriz (permiso
personas.view_matriculamatrizdocente). Los roles estándar tienen los tres; el hueco quedaba para
cuentas con permisos sueltos asignados en Django Admin.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion, Participacion
from apps.core.fabricas_pruebas import crear_catalogos, crear_persona, usuario_con_permisos

from .models import CompetenciaMatriz, MatriculaMatrizDocente

CURSO, COMPETENCIA = 'Curso con nota secreta', 'Competencia del avance'


class PermisosTrayectoriaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        catalogos = crear_catalogos()
        cls.persona = crear_persona(catalogos, codigo_empleado='DOC-7001')
        curso = Capacitacion.objects.create(
            codigo='CAP-TRAY-1', nombre=CURSO, area_formacion=catalogos['area'],
            tipo_modalidad=catalogos['modalidad'], horas_duracion=10,
            fecha_inicio=date(2026, 2, 2), fecha_fin=date(2026, 2, 3))
        part = Participacion.objects.create(capacitacion=curso, persona=cls.persona)
        # Acreditación histórica: save() no permite que una inscripción nazca acreditada.
        Participacion.objects.filter(pk=part.pk).update(
            estado_asistencia='Aprobó', estado_revision=None, horas_acreditadas=10, calificacion=Decimal('87.50'))
        competencia = CompetenciaMatriz.objects.create(codigo='TRAY-C', nombre=COMPETENCIA,
                                                       categoria='Formación Integral')
        MatriculaMatrizDocente.objects.create(persona=cls.persona, competencia=competencia, estado='Aprobado')
        cls.solo_padron = usuario_con_permisos('solo_padron', 'personas.view_persona')
        cls.con_participaciones = usuario_con_permisos(
            'con_participaciones', 'personas.view_persona', 'capacitaciones.view_participacion')
        cls.consulta = User.objects.create_user('consulta_tray')
        cls.consulta.groups.add(Group.objects.get(name='Consulta'))

    def paginas(self, usuario):
        self.client.force_login(usuario)
        return {
            'portal': self.client.get(reverse('personas:portal_docente'), {'docente': self.persona.pk}),
            'ficha': self.client.get(reverse('personas:ficha', args=[self.persona.pk])),
        }

    def test_solo_con_view_persona_no_ve_capacitaciones_notas_ni_matriz(self):
        for nombre, response in self.paginas(self.solo_padron).items():
            with self.subTest(pagina=nombre):
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, self.persona.apellidos)  # la persona sí se ve
                for oculto in (CURSO, 'Nota 87', COMPETENCIA, 'Descargar constancia', 'horas este año'):
                    self.assertNotContains(response, oculto)
        constancia = self.client.get(reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]))
        self.assertEqual(constancia.status_code, 403)

    def test_con_view_participacion_ve_sus_capacitaciones_pero_no_la_matriz(self):
        for nombre, response in self.paginas(self.con_participaciones).items():
            with self.subTest(pagina=nombre):
                self.assertContains(response, CURSO)
                self.assertContains(response, 'Nota 87')
                self.assertContains(response, 'Descargar constancia')
                self.assertNotContains(response, COMPETENCIA)
        constancia = self.client.get(reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]))
        self.assertEqual(constancia.status_code, 200)

    def test_el_rol_consulta_lo_sigue_viendo_todo(self):
        for nombre, response in self.paginas(self.consulta).items():
            with self.subTest(pagina=nombre):
                for visible in (CURSO, 'Nota 87', COMPETENCIA, 'Descargar constancia'):
                    self.assertContains(response, visible)
        constancia = self.client.get(reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]))
        self.assertEqual(constancia.status_code, 200)
