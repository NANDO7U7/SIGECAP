"""Dashboard y Registrar docente con el diseño sencillo de la maqueta."""
from django.test import TestCase
from django.urls import reverse

from apps.personas.models import CompetenciaMatriz, MatriculaMatrizDocente

from . import test_dashboard


class Base(TestCase):
    # Mismos datos de prueba que el Dashboard, sin repetir sus pruebas.
    setUp, area, course, person = test_dashboard.DashboardTests.setUp, test_dashboard.DashboardTests.area, test_dashboard.DashboardTests.course, test_dashboard.DashboardTests.person


class DashboardSencilloTests(Base):
    def test_barras_por_mes_y_por_area_salen_del_valor_mayor(self):
        grande = self.area('GRANDE', 'Área grande')
        chica = self.area('CHICA', 'Área chica')
        for codigo in ('A1', 'A2'):
            self.course(codigo, area_formacion=grande, mes=3)
        self.course('B1', area_formacion=chica, mes=5)
        response = self.client.get('/')
        meses = response.context['meses']
        self.assertEqual((meses[2]['formaciones'], meses[2]['alto_f'], meses[4]['alto_f'], meses[0]['alto_f']),
                         (2, 100, 50, 0))
        self.assertEqual([(a['nombre'], a['total'], a['ancho']) for a in response.context['areas_barras']],
                         [('Área grande', 2, 100), ('Área chica', 1, 50)])
        html = response.content.decode()
        for fragmento in ('class="cifras"', 'Actividad por mes', 'data-ver-serie="participaciones"',
                          'Capacitaciones por área', 'class="lista-filas"', 'Ver como tabla'):
            self.assertIn(fragmento, html)
        self.assertNotIn('kpi-card', html)


class MatrizSencillaTests(Base):
    def test_celdas_con_etiquetas_de_color_y_avance(self):
        from django.contrib.auth import get_user_model
        admin = get_user_model().objects.create_superuser('matriz_admin')
        self.client.force_login(admin)
        persona = self.person()
        aprobada = CompetenciaMatriz.objects.create(codigo='C1', nombre='Competencia uno', categoria='Cat')
        CompetenciaMatriz.objects.create(codigo='C2', nombre='Competencia dos', categoria='Cat')
        MatriculaMatrizDocente.objects.create(persona=persona, competencia=aprobada, estado='Aprobado')
        html = self.client.get(reverse('personas:matriz_docente')).content.decode()
        self.assertIn('class="etiqueta c-verde"', html)
        self.assertIn('class="celda celda-vacia"', html)
        self.assertIn('50 %', html)
        self.assertIn('class="ventana"', html)
        self.assertNotIn('badge-finalizada', html)


class CalendarioSencilloTests(Base):
    def test_datos_del_calendario_van_escapados_y_con_lo_que_pide_la_lista(self):
        self.course('CAL1', mes=3)
        cap = self.course('CAL2', mes=4)
        cap.nombre = 'Curso </script><script>alert(1)</script>'
        cap.save()
        response = self.client.get(reverse('capacitaciones:calendario'))
        html = response.content.decode()
        self.assertNotIn('</script><script>alert(1)</script>', html)
        self.assertIn('<script id="calendario-eventos" type="application/json">', html)
        evento = next(e for e in response.context['eventos'] if e['id'] == str(cap.pk))
        self.assertEqual((evento['extendedProps']['nombre'], evento['extendedProps']['inicio']),
                         (cap.nombre, cap.fecha_inicio.isoformat()))
        for fragmento in ('data-este-mes', 'class="card filtros"', 'id="modalEvento" class="ventana"', 'Este mes'):
            self.assertIn(fragmento, html)
        # Quien solo consulta no ve el botón de duplicar.
        self.assertNotIn('modalBtnDuplicar', html)


class PortalSencilloTests(Base):
    def test_portal_con_avance_lista_y_competencias(self):
        from django.contrib.auth import get_user_model
        from apps.capacitaciones.models import Participacion
        self.client.force_login(get_user_model().objects.create_superuser('portal_admin'))
        persona = self.person()
        Participacion.objects.create(persona=persona, capacitacion=self.course('PORT1'))
        competencia = CompetenciaMatriz.objects.create(codigo='C1', nombre='Competencia uno', categoria='Cat')
        MatriculaMatrizDocente.objects.create(persona=persona, competencia=competencia, estado='En Curso')
        html = self.client.get(reverse('personas:portal_docente'), {'docente': persona.pk}).content.decode()
        for fragmento in ('class="pila"', 'horas este año', 'Le faltan', 'Sus capacitaciones', 'PORT1',
                          'Responder la encuesta', 'Avance en las competencias del PIF', 'En curso',
                          'Datos personales e institucionales', 'Descargar constancia'):
            self.assertIn(fragmento, html)
        self.assertNotIn('badge-', html)
