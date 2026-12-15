"""Portal del docente: se busca al docente por nombre o código en vez de elegirlo de una lista."""
from django.test import TestCase
from django.urls import reverse

from apps.core.fabricas_pruebas import crear_catalogos, crear_persona, usuario_con_permisos

from .views import MAX_RESULTADOS_BUSQUEDA


class BuscadorPortalDocenteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.ana = crear_persona(cls.catalogos, nombres='Ana', apellidos='Gómez Ruiz', codigo_empleado='DOC-0002')
        cls.andres = crear_persona(cls.catalogos, nombres='Andrés', apellidos='Gómez Paz', codigo_empleado='DOC-0010')
        cls.termino = crear_persona(cls.catalogos, nombres='Beatriz', apellidos='Gómez Luna',
                                    codigo_empleado='DOC-0011', activo=False)
        cls.administrativo = crear_persona(cls.catalogos, nombres='Carlos', apellidos='Gómez Sol',
                                           codigo_empleado='ADM-0001', tipo_personal='Administrativo')
        cls.usuario = usuario_con_permisos('portal_busca', 'personas.view_persona')

    def setUp(self):
        self.client.force_login(self.usuario)

    def abrir(self, **datos):
        response = self.client.get(reverse('personas:portal_docente'), datos)
        self.assertEqual(response.status_code, 200)
        return response

    def test_ya_no_manda_la_lista_de_todos_los_docentes(self):
        response = self.abrir()
        html = response.content.decode()
        self.assertIn('name="buscar"', html)
        self.assertNotIn('<select', html)
        for persona in (self.ana, self.andres, self.termino):
            if persona != response.context['docente']:
                self.assertNotIn(persona.apellidos, html)

    def test_el_codigo_completo_abre_al_docente_directo(self):
        response = self.abrir(buscar='doc-0002')
        self.assertEqual(response.context['docente'], self.ana)
        self.assertEqual(response.context['resultados'], [self.ana])

    def test_varias_coincidencias_se_listan_sin_administrativos(self):
        response = self.abrir(buscar='gómez')
        self.assertEqual(set(response.context['resultados']), {self.ana, self.andres, self.termino})
        html = response.content.decode()
        self.assertIn(f'href="?docente={self.andres.pk}&amp;buscar=g%C3%B3mez"', html)
        self.assertIn('Terminó la formación', html)
        self.assertNotIn('ADM-0001', html)

    def test_cada_palabra_debe_coincidir(self):
        self.assertEqual(self.abrir(buscar='ana gómez').context['docente'], self.ana)

    def test_elegir_un_resultado_mantiene_la_busqueda(self):
        response = self.abrir(buscar='gómez', docente=self.andres.pk)
        self.assertEqual(response.context['docente'], self.andres)
        self.assertEqual(len(response.context['resultados']), 3)
        self.assertContains(response, 'aria-current="true"')

    def test_mensajes_sin_resultados_y_texto_corto(self):
        self.assertContains(self.abrir(buscar='zzz'), 'No encontré ningún docente con «zzz»')
        self.assertContains(self.abrir(buscar='a'), 'Escribe al menos 2 letras')

    def test_una_busqueda_sin_coincidencias_no_abre_a_otro_docente(self):
        """Auditoría PR #12: antes se abría el primero del padrón, con su constancia."""
        for buscar in ('DOC-9999', 'a'):
            with self.subTest(buscar=buscar):
                response = self.abrir(buscar=buscar)
                self.assertIsNone(response.context['docente'])
                self.assertNotContains(response, 'Descargar constancia')
                self.assertNotContains(response, '/constancia-pdf/')
                for persona in (self.ana, self.andres, self.termino):
                    self.assertNotContains(response, persona.apellidos)

    def test_un_codigo_que_no_existe_no_abre_otro_que_lo_contiene(self):
        """Auditoría de las correcciones: «DOC-1000» abría «DOC-10000», la única que lo contiene."""
        otro = crear_persona(self.catalogos, nombres='Diego', apellidos='Vera', codigo_empleado='DOC-10000')
        self.client.force_login(usuario_con_permisos(
            'portal_constancia', 'personas.view_persona', 'capacitaciones.view_participacion'))
        response = self.abrir(buscar='DOC-1000')
        self.assertIsNone(response.context['docente'])
        self.assertEqual(response.context['resultados'], [otro])
        self.assertNotContains(response, '/constancia-pdf/')
        self.assertContains(response, 'Elige un docente de los resultados.')
        # El código exacto sí se abre, aunque haya otras coincidencias.
        exacto = crear_persona(self.catalogos, nombres='Elena', apellidos='Mora', codigo_empleado='DOC-1000')
        response = self.abrir(buscar='doc-1000')
        self.assertEqual(response.context['docente'], exacto)
        self.assertContains(response, f'/personas/{exacto.pk}/constancia-pdf/')

    def test_varias_coincidencias_no_abren_a_ninguno_hasta_elegir(self):
        response = self.abrir(buscar='gómez')
        self.assertIsNone(response.context['docente'])
        self.assertNotContains(response, 'Descargar constancia')
        self.assertContains(response, 'Elige un docente de los resultados.')

    def test_limita_los_resultados(self):
        for n in range(MAX_RESULTADOS_BUSQUEDA + 1):
            crear_persona(self.catalogos, nombres='Repetido', apellidos=f'Muchos {n:02d}')
        response = self.abrir(buscar='Repetido')
        self.assertEqual(len(response.context['resultados']), MAX_RESULTADOS_BUSQUEDA)
        self.assertContains(response, 'Hay más resultados')

    def test_sin_permiso_no_entra(self):
        self.client.force_login(usuario_con_permisos('portal_sin_permiso', 'capacitaciones.view_capacitacion'))
        response = self.client.get(reverse('personas:portal_docente'), {'buscar': 'gómez'})
        self.assertEqual(response.status_code, 403)
