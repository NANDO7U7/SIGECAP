"""paginar() y el parcial templates/includes/paginacion.html."""
import re
from html import unescape

from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from .paginacion import POR_PAGINA, paginar


def enlaces_paginacion(html):
    """hrefs del bloque <nav class="paginacion">, ya sin escapar."""
    nav = re.search(r'<nav class="paginacion".*?</nav>', html, re.S)
    return [unescape(href) for href in re.findall(r'href="([^"]*)"', nav.group(0))] if nav else []


class PaginarTests(SimpleTestCase):
    datos = list(range(1, 201))  # 200 elementos → 8 páginas de 25

    def pagina(self, consulta_get):
        return paginar(RequestFactory().get('/lista/', consulta_get), self.datos)

    def test_25_por_pagina(self):
        self.assertEqual(POR_PAGINA, 25)
        pagina = self.pagina({'page': '2'})
        self.assertEqual(pagina.number, 2)
        self.assertEqual(list(pagina.object_list), list(range(26, 51)))

    def test_pagina_invalida_va_a_la_primera(self):
        for valor in ('abc', '', '2.5', '0', '-3', '%00', '1e3'):
            with self.subTest(page=valor):
                self.assertEqual(self.pagina({'page': valor}).number, 1)

    def test_pagina_fuera_de_rango_va_a_la_ultima(self):
        for valor in ('9', '999', '99999999999999999999'):
            with self.subTest(page=valor):
                self.assertEqual(self.pagina({'page': valor}).number, 8)

    def test_lista_vacia_da_una_pagina_vacia(self):
        pagina = paginar(RequestFactory().get('/', {'page': '5'}), [])
        self.assertEqual((pagina.number, list(pagina.object_list)), (1, []))


class ParcialPaginacionTests(SimpleTestCase):
    def render(self, consulta_get, total=200):
        request = RequestFactory().get('/lista/', consulta_get)
        pagina = paginar(request, list(range(total)))
        return render_to_string('includes/paginacion.html', {'pagina': pagina}, request=request)

    def test_numeros_con_elipsis_y_textos(self):
        html = self.render({'page': '8'}, total=400)  # 16 páginas: 1 … 6 7 [8] 9 10 … 16

        self.assertIn('Mostrando <strong style="color: var(--text-primary);">176–200</strong>', html)
        self.assertIn('de <strong style="color: var(--text-primary);">400</strong>', html)
        self.assertEqual(html.count(str(Paginator.ELLIPSIS)), 2)
        numeros = re.findall(r'aria-label="Página (\d+)"', html)
        self.assertEqual(numeros, ['1', '6', '7', '9', '10', '16'])
        self.assertIn('aria-current="page">8<', html)
        self.assertIn('rel="prev"', html)
        self.assertIn('rel="next"', html)

    def test_conserva_todos_los_filtros_sin_duplicar_page(self):
        html = self.render({'q': 'José & Ana', 'estado': 'Finalizada', 'facultad': '7', 'page': '3'})

        enlaces = enlaces_paginacion(html)
        self.assertTrue(enlaces)
        for enlace in enlaces:
            self.assertEqual(enlace.count('page='), 1, enlace)
            self.assertIn('q=Jos%C3%A9+%26+Ana', enlace)
            self.assertIn('estado=Finalizada', enlace)
            self.assertIn('facultad=7', enlace)
        self.assertIn('?q=Jos%C3%A9+%26+Ana&estado=Finalizada&facultad=7&page=4', enlaces)

    def test_primera_y_ultima_pagina_desactivan_anterior_y_siguiente(self):
        primera = self.render({})
        self.assertNotIn('rel="prev"', primera)
        self.assertIn('aria-disabled="true"', primera)
        ultima = self.render({'page': '8'})
        self.assertNotIn('rel="next"', ultima)

    def test_una_sola_pagina_sin_botones_y_sin_resultados_nada(self):
        una = self.render({}, total=10)
        self.assertIn('1–10', una)
        self.assertEqual(enlaces_paginacion(una), [])
        self.assertNotIn('<nav', self.render({}, total=0))
