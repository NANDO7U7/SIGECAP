"""Filtros por id mal formados: se ignoran (200 con la lista sin ese filtro), nunca 400 ni 500."""
import uuid

from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Facultad

from .fabricas_pruebas import crear_capacitaciones, crear_catalogos, crear_persona, usuario_con_permisos
from .filtros import filtros_por_id, id_valido
from .tests_paginacion import enlaces_paginacion

INVALIDOS = ('abc', '999999', '1 OR 1=1', "'; DROP TABLE x;--", '%00', 'g' * 32, '  ')
INEXISTENTE = str(uuid.UUID(int=1))


class IdValidoTests(SimpleTestCase):
    def test_uuid_valido_se_normaliza(self):
        valor = uuid.uuid4()
        self.assertEqual(id_valido(AreaFormacion, str(valor)), str(valor))
        self.assertEqual(id_valido(AreaFormacion, valor.hex.upper()), str(valor))
        self.assertEqual(id_valido(AreaFormacion, f' {valor} '), str(valor))

    def test_invalidos_y_vacios_dan_cadena_vacia(self):
        for valor in (*INVALIDOS, '', None):
            with self.subTest(valor=valor):
                self.assertEqual(id_valido(AreaFormacion, valor), '')

    def test_filtros_por_id_quita_los_invalidos_de_la_querystring(self):
        valido = str(uuid.uuid4())
        request = RequestFactory().get('/', {'area': 'abc', 'facultad': valido, 'q': 'x', 'page': '2'})

        valores, parametros = filtros_por_id(request, area=AreaFormacion, facultad=Facultad)

        self.assertEqual(valores, {'area': '', 'facultad': valido})
        self.assertNotIn('area', parametros)
        self.assertEqual((parametros['facultad'], parametros['q'], parametros['page']), (valido, 'x', '2'))
        self.assertEqual(request.GET['area'], 'abc')  # request.GET no se modifica


class FiltrosIdListaCapacitacionesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.otros = crear_catalogos()
        cls.usuario = usuario_con_permisos('lector_filtros', 'capacitaciones.view_capacitacion')
        crear_capacitaciones(26, cls.catalogos, con_relaciones=False)  # 2 páginas
        cls.de_otra_area = crear_capacitaciones(4, cls.otros, con_relaciones=False)

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('capacitaciones:lista_clasica')

    def test_area_o_facultad_invalida_se_ignora(self):
        for parametro in ('area', 'facultad'):
            for valor in INVALIDOS:
                with self.subTest(parametro=parametro, valor=valor):
                    response = self.client.get(self.url, {parametro: valor, 'estado': 'Finalizada'})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.context['page_obj'].paginator.count, 30)
                    self.assertEqual(response.context[f'{parametro}_filtro'], '')

    def test_el_filtro_ignorado_no_se_reenvia_en_la_paginacion(self):
        response = self.client.get(self.url, {'area': 'abc', 'facultad': '999999', 'estado': 'Finalizada'})

        enlaces = enlaces_paginacion(response.content.decode())
        self.assertTrue(enlaces)
        for enlace in enlaces:
            self.assertNotIn('area=', enlace)
            self.assertNotIn('facultad=', enlace)
            self.assertIn('estado=Finalizada', enlace)

    def test_id_bien_formado_pero_inexistente_filtra_y_da_lista_vacia(self):
        response = self.client.get(self.url, {'area': INEXISTENTE})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_obj'].paginator.count, 0)
        self.assertContains(response, 'No se encontraron capacitaciones')

    def test_filtro_valido_sigue_funcionando_y_se_conserva(self):
        area = self.otros['area']
        response = self.client.get(self.url, {'area': str(area.pk)})

        self.assertEqual({c.pk for c in response.context['capacitaciones']}, {c.pk for c in self.de_otra_area})
        self.assertContains(response, f'<option value="{area.pk}" selected>', html=False)


class FiltrosIdOtrasVistasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.usuario = usuario_con_permisos(
            'lector_vistas', 'capacitaciones.view_capacitacion', 'personas.view_persona',
            'personas.view_matriculamatrizdocente')
        crear_capacitaciones(3, cls.catalogos, con_relaciones=False)
        for _ in range(3):
            crear_persona(cls.catalogos)

    def setUp(self):
        self.client.force_login(self.usuario)

    def test_padron_con_facultad_invalida_o_inexistente(self):
        url = reverse('personas:lista')
        for valor, esperado in (('abc', 3), ('999999', 3), (INEXISTENTE, 0)):
            with self.subTest(facultad=valor):
                response = self.client.get(url, {'facultad': valor})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['page_obj'].paginator.count, esperado)

    def test_calendario_con_area_y_facultad_invalidas(self):
        url = reverse('capacitaciones:calendario')
        for consulta, esperado in (({'area': 'abc'}, 3), ({'facultad': 'abc'}, 3),
                                   ({'area': '999999', 'facultad': 'x'}, 3), ({'area': INEXISTENTE}, 0)):
            with self.subTest(**consulta):
                response = self.client.get(url, consulta)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['total_eventos'], esperado)

    def test_matriz_docente_con_facultad_invalida(self):
        response = self.client.get(reverse('personas:matriz_docente'), {'facultad': 'abc'})
        self.assertEqual(response.status_code, 200)

    def test_consola_pif_ignora_parametros_de_id(self):
        # La consola no filtra por id en el servidor; parámetros ajenos no deben romperla.
        response = self.client.get(reverse('capacitaciones:sistema_gestion'), {'area': 'abc', 'facultad': '1'})
        self.assertEqual(response.status_code, 200)
