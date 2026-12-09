"""Rendimiento del padrón de personas: consultas constantes y orden estable."""
from django.test import TestCase
from django.urls import reverse

from apps.capacitaciones.models import Participacion
from apps.core.fabricas_pruebas import (
    crear_capacitaciones, crear_catalogos, crear_persona, usuario_con_permisos,
)

CONSULTAS_LISTA_PERSONAS = 7


class ListaPersonasConsultasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.usuario = usuario_con_permisos('lector_personas', 'personas.view_persona')

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('personas:lista')

    def crear_personas_con_historial(self, total):
        capacitacion, = crear_capacitaciones(1, self.catalogos, con_relaciones=False)
        for _ in range(total):
            persona = crear_persona(self.catalogos)
            participacion = Participacion.objects.create(capacitacion=capacitacion, persona=persona)
            # Acreditación histórica: suma horas en total_horas_acumuladas.
            Participacion.objects.filter(pk=participacion.pk).update(
                estado_revision=None, estado_asistencia='Aprobó', horas_acreditadas=8)

    def test_consultas_no_crecen_con_el_numero_de_personas(self):
        self.crear_personas_con_historial(5)
        with self.assertNumQueries(CONSULTAS_LISTA_PERSONAS):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.crear_personas_con_historial(55)
        with self.assertNumQueries(CONSULTAS_LISTA_PERSONAS):
            self.assertEqual(self.client.get(self.url, {'tipo': 'Docente', 'q': 'Nombre'}).status_code, 200)

    def test_anotaciones_de_cursos_y_horas(self):
        self.crear_personas_con_historial(1)

        persona, = self.client.get(self.url).context['personas']

        self.assertEqual((persona.total_cursos, persona.total_aprobados, persona.total_horas_acumuladas),
                         (1, 1, 8))

    def test_orden_estable_apellidos_nombres_id(self):
        for _ in range(3):
            crear_persona(self.catalogos, nombres='Ana', apellidos='García')
        crear_persona(self.catalogos, nombres='Luis', apellidos='Alvarado')

        personas = list(self.client.get(self.url).context['personas'])

        self.assertEqual(personas[0].apellidos, 'Alvarado')
        homonimos = [p.pk for p in personas if p.apellidos == 'García']
        self.assertEqual(homonimos, sorted(homonimos))
