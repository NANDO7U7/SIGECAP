"""Rendimiento del listado de capacitaciones y de la Consola PIF.

El número de consultas SQL debe ser el mismo con 5 y con 60 capacitaciones: si crece,
hay un N+1 (una consulta por fila) en la vista, el serializador o la plantilla.
"""
import json

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.capacitaciones.views import CAMPOS_MONTOS_PIF
from apps.core.fabricas_pruebas import (
    crear_capacitaciones, crear_catalogos, crear_persona, usuario_con_permisos,
)
from apps.core.tests_paginacion import enlaces_paginacion

from .models import Evidencia, Participacion

# Consultas por petición, constantes (sesión + usuario + permisos + datos de la página).
# La consola incluye la consulta de años disponibles para el selector ?anio=.
CONSULTAS_LISTA = 9
CONSULTAS_CONSOLA_CON_MONTOS = 13  # con facultades y proyectos para el formulario
CONSULTAS_CONSOLA_SIN_MONTOS = 11


class ConsultasConstantesMixin:
    def contar_consultas(self, url):
        with CaptureQueriesContext(connection) as consultas:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(consultas.captured_queries)

    def assertConsultasConstantes(self, url, esperadas):
        crear_capacitaciones(5, self.catalogos)
        with self.assertNumQueries(esperadas):
            self.assertEqual(self.client.get(url).status_code, 200)
        crear_capacitaciones(55, self.catalogos)
        with self.assertNumQueries(esperadas):
            self.assertEqual(self.client.get(url).status_code, 200)


class ListaCapacitacionesConsultasTests(ConsultasConstantesMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.usuario = usuario_con_permisos('lector_lista', 'capacitaciones.view_capacitacion', 'capacitaciones.view_evidencia')

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('capacitaciones:lista_clasica')

    def test_consultas_no_crecen_con_el_numero_de_capacitaciones(self):
        self.assertConsultasConstantes(self.url, CONSULTAS_LISTA)

    def test_consultas_constantes_tambien_con_filtros(self):
        url = (f'{self.url}?q=Capacitaci&estado=Finalizada&area={self.catalogos["area"].pk}'
               f'&facultad={self.catalogos["facultad"].pk}&page=2')
        self.assertConsultasConstantes(url, CONSULTAS_LISTA)

    def test_inscritos_excluye_cancelados_y_cuenta_evidencias(self):
        cap, = crear_capacitaciones(1, self.catalogos)
        cancelada = Participacion.objects.create(capacitacion=cap, persona=crear_persona(self.catalogos))
        Participacion.objects.filter(pk=cancelada.pk).update(estado_asistencia='Cancelado')
        Evidencia.objects.create(capacitacion=cap, tipo_evidencia='Otro', nombre_original='b.pdf',
                                 archivo='evidencias/b.pdf')

        response = self.client.get(self.url)

        fila, = response.context['capacitaciones']
        self.assertEqual((fila.num_inscritos, fila.num_evidencias), (1, 2))
        self.assertContains(response, f'1 / {cap.cupo_maximo}')
        self.assertContains(response, '2 Archivos')

    def test_evidencias_pendientes_filtra_y_cuenta_solo_finalizadas_sin_evidencias(self):
        crear_capacitaciones(2, self.catalogos)  # finalizadas con evidencia
        sin_evidencia = crear_capacitaciones(3, self.catalogos, con_relaciones=False)
        crear_capacitaciones(1, self.catalogos, estado='Planificada', con_relaciones=False)

        response = self.client.get(self.url, {'evidencias_pendientes': '1'})

        self.assertEqual(response.context['total_evidencias_pendientes'], 3)
        self.assertEqual({c.pk for c in response.context['capacitaciones']},
                         {c.pk for c in sin_evidencia})
        self.assertContains(response, 'title="Falta cargar actas, listas o diplomas"', count=3)

    def test_orden_estable_por_fecha_descendente_y_id(self):
        crear_capacitaciones(4, self.catalogos)
        mismas_fechas = crear_capacitaciones(3, self.catalogos)  # repiten fechas de las 3 primeras

        capacitaciones = list(self.client.get(self.url).context['capacitaciones'])

        claves = [(c.fecha_inicio, c.pk) for c in capacitaciones]
        self.assertEqual(claves, sorted(claves, key=lambda clave: (-clave[0].toordinal(), clave[1])))
        self.assertEqual(len(capacitaciones), 7)
        self.assertTrue(all(c in capacitaciones for c in mismas_fechas))


class ConsolaPifConsultasTests(ConsultasConstantesMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.lector = usuario_con_permisos('lector_consola', 'capacitaciones.view_capacitacion', 'capacitaciones.view_evidencia')
        cls.financiero = usuario_con_permisos(
            'financiero_consola', 'capacitaciones.view_capacitacion', 'costos.view_gastocapacitacion')

    def setUp(self):
        self.url = reverse('capacitaciones:sistema_gestion')

    def test_consultas_no_crecen_con_montos(self):
        self.client.force_login(self.financiero)
        self.assertConsultasConstantes(self.url, CONSULTAS_CONSOLA_CON_MONTOS)

    def test_consultas_no_crecen_sin_montos_y_no_se_cargan_gastos(self):
        self.client.force_login(self.lector)
        self.assertConsultasConstantes(self.url, CONSULTAS_CONSOLA_SIN_MONTOS)
        with CaptureQueriesContext(connection) as consultas:
            self.client.get(self.url)
        self.assertFalse(any('gastos_capacitaciones' in q['sql'] for q in consultas.captured_queries))

    def test_serializa_participantes_facultades_y_montos(self):
        self.client.force_login(self.financiero)
        cap, = crear_capacitaciones(1, self.catalogos)

        datos = json.loads(self.client.get(self.url).context['capacitaciones_json'])

        fila, = [d for d in datos if d['id'] == str(cap.pk)]
        self.assertEqual(len(fila['asistentes']), 1)
        self.assertEqual(fila['unidades'], [self.catalogos['facultad'].nombre])
        self.assertEqual(fila['inv_materiales'], 10.0)


class ListaCapacitacionesPaginacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.usuario = usuario_con_permisos('lector_paginas', 'capacitaciones.view_capacitacion', 'capacitaciones.view_evidencia')
        cls.finalizadas = crear_capacitaciones(30, cls.catalogos, con_relaciones=False, nombre='Taller')
        crear_capacitaciones(30, cls.catalogos, estado='Planificada', con_relaciones=False, nombre='Taller')

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('capacitaciones:lista_clasica')

    def test_25_por_pagina_y_ultima_parcial(self):
        primera = self.client.get(self.url)
        ultima = self.client.get(self.url, {'page': '3'})

        self.assertEqual(len(primera.context['capacitaciones']), 25)
        self.assertEqual(len(ultima.context['capacitaciones']), 10)
        self.assertContains(ultima, '51–60</strong>')
        self.assertContains(primera, 'Registros Encontrados (60)')

    def test_las_paginas_no_repiten_ni_pierden_filas(self):
        vistas = [c.pk for n in (1, 2, 3)
                  for c in self.client.get(self.url, {'page': str(n)}).context['capacitaciones']]
        self.assertEqual(len(vistas), 60)
        self.assertEqual(len(set(vistas)), 60)

    def test_pagina_2_conserva_los_filtros(self):
        filtros = {'q': 'Taller', 'estado': 'Finalizada', 'area': str(self.catalogos['area'].pk)}

        response = self.client.get(self.url, {**filtros, 'page': '2'})

        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual({c.estado for c in response.context['capacitaciones']}, {'Finalizada'})
        enlaces = enlaces_paginacion(response.content.decode())
        self.assertTrue(enlaces)
        for enlace in enlaces:
            self.assertEqual(enlace.count('page='), 1, enlace)
            for clave, valor in filtros.items():
                self.assertIn(f'{clave}={valor}', enlace)

    def test_total_correcto_con_filtros(self):
        response = self.client.get(self.url, {'estado': 'Finalizada'})

        self.assertEqual(response.context['page_obj'].paginator.count, 30)
        self.assertContains(response, 'Registros Encontrados (30)')
        self.assertContains(response, '1–25</strong>')

    def test_pagina_invalida_y_fuera_de_rango_nunca_404(self):
        for valor, esperada in (('abc', 1), ('0', 1), ('-1', 1), ('999', 3)):
            with self.subTest(page=valor):
                response = self.client.get(self.url, {'page': valor})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['page_obj'].number, esperada)

    def test_enlaces_de_pendientes_y_limpiar_apuntan_al_listado(self):
        crear_capacitaciones(1, self.catalogos, con_relaciones=False)  # finalizada sin evidencias
        response = self.client.get(self.url, {'estado': 'Finalizada'})
        self.assertContains(response, f'href="{self.url}?evidencias_pendientes=1"')
        self.assertContains(response, f'href="{self.url}" class="btn btn-outline btn-icon" title="Limpiar filtros"')


class ConsolaPifFiltroAnioTests(ConsultasConstantesMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.lector = usuario_con_permisos('lector_anio', 'capacitaciones.view_capacitacion', 'capacitaciones.view_evidencia')
        cls.financiero = usuario_con_permisos(
            'financiero_anio', 'capacitaciones.view_capacitacion', 'costos.view_gastocapacitacion')
        cls.actual = timezone.localdate().year
        cls.de_este_anio = crear_capacitaciones(3, cls.catalogos)
        cls.del_anterior = crear_capacitaciones(2, cls.catalogos, anio=cls.actual - 1)
        cls.de_hace_dos = crear_capacitaciones(1, cls.catalogos, anio=cls.actual - 2)

    def setUp(self):
        self.url = reverse('capacitaciones:sistema_gestion')
        self.client.force_login(self.lector)

    def ids_serializados(self, **consulta):
        response = self.client.get(self.url, consulta)
        self.assertEqual(response.status_code, 200)
        return response, {fila['id'] for fila in json.loads(response.context['capacitaciones_json'])}

    def test_por_defecto_solo_el_anio_actual(self):
        response, ids = self.ids_serializados()

        self.assertEqual(ids, {str(c.pk) for c in self.de_este_anio})
        self.assertEqual(response.context['anio_seleccionado'], self.actual)
        self.assertEqual(response.context['total_eventos'], 3)

    def test_filtro_de_anio_devuelve_solo_ese_anio(self):
        response, ids = self.ids_serializados(anio=str(self.actual - 1))

        self.assertEqual(ids, {str(c.pk) for c in self.del_anterior})
        self.assertContains(response, f'<option value="{self.actual - 1}" selected>{self.actual - 1}</option>',
                            html=True)

    def test_todos_devuelve_todas(self):
        response, ids = self.ids_serializados(anio='todos')

        self.assertEqual(len(ids), 6)
        self.assertIsNone(response.context['anio_seleccionado'])
        self.assertContains(response, '<option value="todos" selected>Todos</option>', html=True)

    def test_selector_lista_los_anios_con_datos_de_mas_reciente_a_mas_antiguo(self):
        response, _ = self.ids_serializados()

        self.assertEqual(response.context['anios_disponibles'],
                         [self.actual, self.actual - 1, self.actual - 2])

    def test_anio_invalido_o_fuera_de_rango_usa_el_actual_sin_error(self):
        for valor in ('abc', '', '2026.5', '0', '-1', '99999', '10000'):
            with self.subTest(anio=valor):
                response, ids = self.ids_serializados(anio=valor)
                self.assertEqual(response.context['anio_seleccionado'], self.actual)
                self.assertEqual(ids, {str(c.pk) for c in self.de_este_anio})

    def test_anio_sin_datos_devuelve_lista_vacia_y_aparece_en_el_selector(self):
        response, ids = self.ids_serializados(anio='1999')

        self.assertEqual(ids, set())
        self.assertIn(1999, response.context['anios_disponibles'])

    def test_sin_permiso_de_costos_no_hay_montos_en_ningun_anio(self):
        for consulta in ({}, {'anio': str(self.actual - 1)}, {'anio': 'todos'}):
            with self.subTest(**consulta):
                response = self.client.get(self.url, consulta)
                filas = json.loads(response.context['capacitaciones_json'])
                self.assertTrue(filas)
                self.assertFalse(any(campo in fila for fila in filas for campo in CAMPOS_MONTOS_PIF))
                self.assertEqual(json.loads(response.context['proyectos_json']), {})

    def test_con_permiso_de_costos_los_montos_siguen_llegando(self):
        self.client.force_login(self.financiero)

        response = self.client.get(self.url, {'anio': str(self.actual - 1)})

        filas = json.loads(response.context['capacitaciones_json'])
        self.assertEqual(len(filas), 2)
        self.assertTrue(all(fila['inv_materiales'] == 10.0 for fila in filas))

    def test_consultas_constantes_con_todos(self):
        self.assertConsultasConstantes(f'{self.url}?anio=todos', CONSULTAS_CONSOLA_SIN_MONTOS)
