"""Rendimiento del padrón de personas: consultas constantes y orden estable."""
from django.test import TestCase
from django.urls import reverse

from apps.capacitaciones.models import Participacion
from apps.core.fabricas_pruebas import (
    crear_capacitaciones, crear_catalogos, crear_persona, usuario_con_permisos,
)
from apps.core.tests_paginacion import enlaces_paginacion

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

    def test_horas_hechas_y_finalizadas_aunque_no_esten_aprobadas(self):
        finalizada, = crear_capacitaciones(1, self.catalogos, con_relaciones=False)
        planificada, retirada = crear_capacitaciones(2, self.catalogos, estado='Planificada', con_relaciones=False)
        persona = crear_persona(self.catalogos)
        pendiente = Participacion.objects.create(capacitacion=finalizada, persona=persona)
        Participacion.objects.filter(pk=pendiente.pk).update(estado_revision='pendiente', horas_completadas=18)
        Participacion.objects.create(capacitacion=planificada, persona=persona)
        cancelada = Participacion.objects.create(capacitacion=retirada, persona=persona)
        Participacion.objects.filter(pk=cancelada.pk).update(estado_asistencia='Cancelado', horas_completadas=5)

        response = self.client.get(self.url)
        fila, = response.context['personas']

        self.assertEqual((fila.total_horas_acumuladas, fila.total_horas_hechas, fila.total_finalizadas), (None, 18, 1))
        self.assertContains(response, '0 h acreditadas')
        self.assertContains(response, '18 h hechas · 3 capacitaciones, 1 finalizada')

    def test_acreditacion_historica_cuenta_como_horas_hechas(self):
        self.crear_personas_con_historial(1)
        response = self.client.get(self.url)
        self.assertEqual(response.context['personas'][0].total_horas_hechas, 8)
        self.assertContains(response, '8 h acreditadas')

    def test_orden_estable_apellidos_nombres_id(self):
        for _ in range(3):
            crear_persona(self.catalogos, nombres='Ana', apellidos='García')
        crear_persona(self.catalogos, nombres='Luis', apellidos='Alvarado')

        personas = list(self.client.get(self.url).context['personas'])

        self.assertEqual(personas[0].apellidos, 'Alvarado')
        homonimos = [p.pk for p in personas if p.apellidos == 'García']
        self.assertEqual(homonimos, sorted(homonimos))


class ListaPersonasPaginacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.otra_facultad = crear_catalogos()['facultad']
        cls.usuario = usuario_con_permisos('lector_padron', 'personas.view_persona')
        for _ in range(30):
            crear_persona(cls.catalogos, tipo_personal='Docente')
        for _ in range(20):
            crear_persona(cls.catalogos, tipo_personal='Administrativo')
        for _ in range(5):
            crear_persona(cls.catalogos, tipo_personal='Docente', facultad=cls.otra_facultad)

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('personas:lista')

    def test_25_por_pagina_y_total(self):
        response = self.client.get(self.url)

        self.assertEqual(len(response.context['personas']), 25)
        self.assertEqual(response.context['page_obj'].paginator.count, 55)
        self.assertContains(response, '1–25</strong>')

    def test_pagina_2_conserva_los_filtros(self):
        filtros = {'tipo': 'Docente', 'q': 'Nombre', 'facultad': str(self.catalogos['facultad'].pk)}

        response = self.client.get(self.url, {**filtros, 'page': '2'})

        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual(len(response.context['personas']), 5)  # 30 docentes de esa facultad
        enlaces = enlaces_paginacion(response.content.decode())
        self.assertTrue(enlaces)
        for enlace in enlaces:
            self.assertEqual(enlace.count('page='), 1, enlace)
            for clave, valor in filtros.items():
                self.assertIn(f'{clave}={valor}', enlace)
        # El formulario de filtros sigue igual: al filtrar se vuelve a la página 1.
        self.assertContains(response, 'name="tipo"')
        self.assertNotContains(response, 'name="page"')

    def test_total_correcto_con_filtros(self):
        response = self.client.get(self.url, {'tipo': 'Docente'})

        self.assertEqual(response.context['page_obj'].paginator.count, 35)
        self.assertEqual(response.context['page_obj'].paginator.count, 35)

    def test_pagina_invalida_y_fuera_de_rango_nunca_404(self):
        for valor, esperada in (('x', 1), ('', 1), ('-5', 1), ('50', 3)):
            with self.subTest(page=valor):
                response = self.client.get(self.url, {'page': valor})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['page_obj'].number, esperada)
