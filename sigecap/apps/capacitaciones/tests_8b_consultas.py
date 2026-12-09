"""Tarea 8b: consultas del calendario, del detalle y de la matriz docente (Bloque 5).

Número de consultas constante al crecer los datos y resultados equivalentes a los anteriores.
"""
import json
from datetime import date

from django.contrib.auth.models import Group, User
from django.db import connection
from django.db.models.signals import post_init
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.fabricas_pruebas import crear_capacitaciones, crear_catalogos, crear_persona
from apps.personas.models import CompetenciaMatriz, MatriculaMatrizDocente

from .models import Capacitacion, EncuestaSatisfaccion, Participacion
from .views import resumen_encuestas


class ConsultasBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('q_admin', is_staff=True)
        cls.user.groups.add(Group.objects.get(name='Administrador'))
        cls.cat = crear_catalogos()

    def setUp(self):
        self.client.force_login(self.user)

    def consultas(self, url):
        self.client.get(url)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(ctx.captured_queries), response


class CalendarioTests(ConsultasBase):
    def test_consultas_constantes_e_inscritos_equivalentes(self):
        url = reverse('capacitaciones:calendario')
        crear_capacitaciones(3, self.cat)
        pocas, _ = self.consultas(url)
        caps = crear_capacitaciones(15, self.cat)
        Participacion.objects.create(capacitacion=caps[0], persona=crear_persona(self.cat),
                                     estado_asistencia='Cancelado')
        muchas, response = self.consultas(url)
        self.assertEqual(pocas, muchas)
        eventos = {e['id']: e['extendedProps']['inscritos'] for e in json.loads(response.context['eventos_json'])}
        for cap in Capacitacion.objects.all():
            self.assertEqual(eventos[str(cap.pk)], cap.total_inscritos)
        self.assertEqual(eventos[str(caps[0].pk)], 1)  # el cancelado no cuenta

    def test_filtro_por_facultad_sigue_funcionando(self):
        caps = crear_capacitaciones(2, self.cat)
        otra = crear_catalogos()
        crear_capacitaciones(1, otra)
        _, response = self.consultas(reverse('capacitaciones:calendario') + f"?facultad={self.cat['facultad'].pk}")
        self.assertEqual({e['id'] for e in json.loads(response.context['eventos_json'])}, {str(c.pk) for c in caps})


class DetalleTests(ConsultasBase):
    def encuestas(self, cap, puntajes):
        for c, d, u, m in puntajes:
            EncuestaSatisfaccion.objects.create(capacitacion=cap, claridad_facilitador=c, dominio_tema=d,
                                                utilidad_practica=u, materiales_recursos=m)

    def test_resumen_equivale_a_las_propiedades_anteriores(self):
        cap = crear_capacitaciones(1, self.cat, con_relaciones=False)[0]
        self.assertEqual(resumen_encuestas(cap.encuestas.all())['promedio'], cap.promedio_satisfaccion)  # None
        casos = [(5, 4, 3, 2), (1, 1, 2, 5), (4, 4, 4, 3), (3, 5, 2, 4), (2, 3, 5, 1), (5, 5, 5, 4)]
        for n in range(1, len(casos) + 1):
            cap.encuestas.all().delete()
            self.encuestas(cap, casos[:n])
            with self.subTest(n=n):
                resumen = resumen_encuestas(cap.encuestas.all())
                self.assertEqual(resumen['promedio'], cap.promedio_satisfaccion)
                self.assertEqual(resumen['total'], n)

    def test_consultas_constantes_con_mas_encuestas(self):
        cap = crear_capacitaciones(1, self.cat)[0]
        url = reverse('capacitaciones:detalle', args=[cap.pk])
        self.encuestas(cap, [(5, 4, 3, 2)] * 2)
        pocas, _ = self.consultas(url)
        self.encuestas(cap, [(3, 3, 3, 3)] * 10)
        muchas, response = self.consultas(url)
        self.assertEqual(pocas, muchas)
        self.assertEqual(response.context['total_encuestas'], 12)
        self.assertEqual(response.context['promedio_global'], cap.promedio_satisfaccion)
        self.assertEqual(response.context['avg_claridad'], round((5 * 2 + 3 * 10) / 12, 1))


class MatrizTests(ConsultasBase):
    def test_solo_carga_las_matriculas_que_muestra(self):
        activa = CompetenciaMatriz.objects.create(codigo='MZ-1', nombre='Activa', orden=1)
        inactiva = CompetenciaMatriz.objects.create(codigo='MZ-2', nombre='Inactiva', orden=2, activo=False)
        docente = crear_persona(self.cat, tipo_personal='Docente')
        visible = MatriculaMatrizDocente.objects.create(persona=docente, competencia=activa, estado='Aprobado')
        MatriculaMatrizDocente.objects.create(persona=docente, competencia=inactiva, estado='Aprobado')
        for _ in range(5):
            MatriculaMatrizDocente.objects.create(persona=crear_persona(self.cat, tipo_personal='Administrativo'),
                                                  competencia=activa)
        cargadas = []

        def contar(sender, instance, **kwargs):
            if sender is MatriculaMatrizDocente:
                cargadas.append(instance.pk)

        post_init.connect(contar)
        try:
            response = self.client.get(reverse('personas:matriz_docente'))
        finally:
            post_init.disconnect(contar)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(cargadas, [visible.pk])
        fila = next(f for f in response.context['matriz_filas'] if f['docente'].pk == docente.pk)
        self.assertEqual(fila['aprobados'], 1)
        self.assertEqual(fila['celdas'][0]['matricula'], visible)

    def test_consultas_constantes(self):
        url = reverse('personas:matriz_docente')
        comp = CompetenciaMatriz.objects.create(codigo='MZ-3', nombre='C', orden=1)
        for _ in range(2):
            MatriculaMatrizDocente.objects.create(persona=crear_persona(self.cat, tipo_personal='Docente'), competencia=comp)
        pocas, _ = self.consultas(url)
        for _ in range(10):
            MatriculaMatrizDocente.objects.create(persona=crear_persona(self.cat, tipo_personal='Docente'), competencia=comp)
        muchas, _ = self.consultas(url)
        self.assertEqual(pocas, muchas)
