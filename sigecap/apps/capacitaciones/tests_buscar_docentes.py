"""Buscador para agregar docentes a una capacitación sin cargar todo el padrón."""
from datetime import date

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from apps.core.fabricas_pruebas import crear_catalogos, crear_persona

from .models import Capacitacion, Participacion
from .views import MAX_RESULTADOS_DOCENTE


class BuscarDocentesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.admin = User.objects.create_user('buscar_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))
        cls.cap = Capacitacion.objects.create(
            codigo='CAP-BUS-1', nombre='Curso búsqueda', area_formacion=cls.catalogos['area'],
            tipo_modalidad=cls.catalogos['modalidad'], fecha_inicio=date(2026, 3, 2),
            fecha_fin=date(2026, 3, 2), horas_duracion=8)
        cls.ana = crear_persona(cls.catalogos, nombres='Ana María', apellidos='Rivas López', codigo_empleado='DOC-0101')
        cls.inscrita = crear_persona(cls.catalogos, nombres='Ana', apellidos='Rivas Inscrita')
        Participacion.objects.create(capacitacion=cls.cap, persona=cls.inscrita)
        cls.inactiva = crear_persona(cls.catalogos, nombres='Ana', apellidos='Rivas Inactiva', activo=False)
        cls.otro = crear_persona(cls.catalogos, nombres='Pedro', apellidos='Zelaya')

    def setUp(self):
        self.client.force_login(self.admin)
        self.url = reverse('capacitaciones:buscar_docentes', args=[self.cap.pk])
        self.detalle = reverse('capacitaciones:detalle', args=[self.cap.pk])

    def buscar(self, texto):
        return self.client.get(self.url, {'docente': texto})

    def test_busca_por_varias_palabras_y_por_codigo(self):
        self.assertContains(self.buscar('ana rivas'), 'Ana María Rivas López')
        self.assertContains(self.buscar('doc-0101'), f'value="{self.ana.pk}"')
        self.assertNotContains(self.buscar('ana rivas'), 'Zelaya')

    def test_no_muestra_inscritos_ni_inactivos(self):
        respuesta = self.buscar('rivas')
        self.assertContains(respuesta, f'value="{self.ana.pk}"')
        self.assertNotContains(respuesta, f'value="{self.inscrita.pk}"')
        self.assertNotContains(respuesta, f'value="{self.inactiva.pk}"')

    def test_pide_al_menos_dos_letras(self):
        self.assertContains(self.buscar('a'), 'Escribe al menos 2 letras')
        self.assertContains(self.buscar('qqqq'), 'No hay nadie activo')

    def test_con_muchas_personas_solo_manda_las_primeras(self):
        for n in range(MAX_RESULTADOS_DOCENTE + 5):
            crear_persona(self.catalogos, nombres='Lote', apellidos=f'Masivo {n:03d}')
        respuesta = self.buscar('masivo')
        self.assertEqual(len(respuesta.context['resultados_docentes']), MAX_RESULTADOS_DOCENTE)
        self.assertContains(respuesta, 'Escribe más letras')

    def test_la_ficha_ya_no_carga_todo_el_padron(self):
        ficha = self.client.get(self.detalle)
        self.assertNotContains(ficha, 'Selecciona del padrón')
        self.assertNotContains(ficha, 'Zelaya')
        self.assertContains(ficha, 'data-docente-search')
        # Sin JavaScript, el buscador recarga la ficha con los resultados.
        self.assertContains(self.client.get(self.detalle, {'docente': 'zelaya'}), f'value="{self.otro.pk}"')

    def test_agregar_desde_el_resultado_inscribe(self):
        self.client.post(reverse('capacitaciones:inscribir', args=[self.cap.pk]), {'persona_id': str(self.otro.pk)})
        self.assertTrue(self.cap.participaciones.filter(persona=self.otro).exists())

    def test_sin_permiso_de_padron_no_busca(self):
        consulta = User.objects.create_user('buscar_consulta')
        consulta.groups.add(Group.objects.get(name='Consulta'))
        self.client.force_login(consulta)
        self.assertEqual(self.buscar('rivas').status_code, 403)
