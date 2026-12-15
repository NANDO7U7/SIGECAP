"""Inicio por tareas: qué se ofrece a cada rol y qué aparece en pendientes."""
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.capacitaciones.models import Capacitacion, Participacion

from .fabricas_pruebas import crear_capacitaciones, crear_catalogos, crear_persona, usuario_con_permisos
from .inicio import MAX_PENDIENTES

PERMISOS_SIN_EVIDENCIAS = ('capacitaciones.view_capacitacion', 'capacitaciones.view_participacion',
                           'capacitaciones.add_participacion', 'capacitaciones.add_encuestasatisfaccion')


class InicioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.catalogos = crear_catalogos()
        cls.usuarios = {}
        for rol in ('Administrador', 'Coordinador de capacitación', 'Consulta', 'Consulta financiera'):
            cls.usuarios[rol] = User.objects.create_user(f'inicio_{len(cls.usuarios)}')
            cls.usuarios[rol].groups.add(Group.objects.get(name=rol))
        # Los permisos que tenía el rol Registro de asistencia, ya eliminado: alguien que ve
        # capacitaciones pero no evidencias.
        cls.usuarios['Sin evidencias'] = usuario_con_permisos('inicio_limitado', *PERMISOS_SIN_EVIDENCIAS)

    def abrir(self, usuario, url='core:inicio', **datos):
        self.client.force_login(usuario)
        response = self.client.get(reverse(url), datos)
        self.assertEqual(response.status_code, 200)
        return response

    def capacitacion(self, nombre, estado='Finalizada', dias=-1):
        fecha = timezone.localdate() + timedelta(days=dias)
        return Capacitacion.objects.create(
            codigo=nombre, nombre=nombre, area_formacion=self.catalogos['area'], estado=estado,
            tipo_modalidad=self.catalogos['modalidad'], fecha_inicio=fecha, fecha_fin=fecha)

    def test_tareas_por_rol(self):
        edicion = ['Registrar capacitación', 'Inscribir docentes', 'Subir evidencias', 'Sacar reporte']
        esperadas = {
            'Administrador': edicion,
            'Coordinador de capacitación': edicion,
            'Sin evidencias': ['Ver capacitaciones', 'Ver calendario', 'Sacar reporte'],
            'Consulta': ['Ver capacitaciones', 'Ver docentes', 'Ver calendario', 'Sacar reporte'],
            'Consulta financiera': ['Ver costos'],
        }
        for rol, titulos in esperadas.items():
            with self.subTest(rol=rol):
                self.assertEqual([t['titulo'] for t in self.abrir(self.usuarios[rol]).context['tareas']], titulos)
        self.assertContains(self.abrir(User.objects.create_user('sin_rol')), 'todavía no tiene permisos')

    def test_pendientes(self):
        completa = crear_capacitaciones(1, self.catalogos)[0]
        falta_todo = self.capacitacion('T1')
        proxima = self.capacitacion('T2', 'Planificada', 5)
        self.capacitacion('T3', 'Cancelada')
        solo_evidencia = self.capacitacion('T4', dias=-3)
        Participacion.objects.create(capacitacion=solo_evidencia, persona=crear_persona(self.catalogos))
        Participacion.objects.create(capacitacion=falta_todo, persona=crear_persona(self.catalogos),
                                     estado_asistencia='Cancelado')
        response = self.abrir(self.usuarios['Administrador'])
        self.assertEqual([(c.pk, c.falta) for c in response.context['pendientes']], [
            (proxima.pk, 'participantes'), (falta_todo.pk, 'participantes y evidencias'),
            (solo_evidencia.pk, 'evidencias')])
        self.assertNotContains(response, completa.nombre)
        # Sin permiso de ver evidencias no se revela que faltan.
        response = self.abrir(self.usuarios['Sin evidencias'])
        self.assertEqual([c.falta for c in response.context['pendientes']], ['participantes', 'participantes'])
        self.assertNotContains(response, 'evidencias')
        self.assertIsNone(self.abrir(self.usuarios['Consulta financiera']).context['total_pendientes'])

    def test_pendientes_muestra_unas_pocas_sin_consultas_por_fila(self):
        self.client.force_login(self.usuarios['Administrador'])
        self.capacitacion('U0')
        self.client.get(reverse('core:inicio'))
        with self.assertNumQueries(6):
            self.client.get(reverse('core:inicio'))
        for n in range(1, MAX_PENDIENTES + 3):
            self.capacitacion(f'U{n}')
        with self.assertNumQueries(6):
            response = self.client.get(reverse('core:inicio'))
        self.assertEqual((len(response.context['pendientes']), response.context['total_pendientes']),
                         (MAX_PENDIENTES, MAX_PENDIENTES + 3))

    def test_lista_abierta_desde_una_tarea(self):
        pasada, proxima = self.capacitacion('P1'), self.capacitacion('P2', 'Planificada', 5)
        self.capacitacion('P3', 'Cancelada')
        admin = self.usuarios['Administrador']
        for tarea, esperadas, titulo, ancla in (
            ('inscribir', [proxima, pasada], '¿A cuál inscribes docentes?', '#participantes-panel'),
            ('evidencias', [pasada], '¿De cuál son las evidencias?', '#evidencias'),
        ):
            with self.subTest(tarea=tarea):
                response = self.abrir(admin, 'capacitaciones:lista_clasica', tarea=tarea)
                self.assertEqual(list(response.context['capacitaciones']), esperadas)
                self.assertContains(response, titulo)
                self.assertContains(response, reverse('capacitaciones:detalle', args=[pasada.pk]) + ancla)
                self.assertContains(response, f'name="tarea" value="{tarea}"')
        # Sin el permiso, o con otro valor, es la lista completa.
        for usuario, tarea in ((self.usuarios['Consulta'], 'evidencias'), (admin, 'otra')):
            response = self.abrir(usuario, 'capacitaciones:lista_clasica', tarea=tarea)
            self.assertEqual((len(response.context['capacitaciones']), response.context['tarea']), (3, ''))

    def test_menu_marca_la_seccion(self):
        admin = self.usuarios['Administrador']
        for url, texto in (('core:inicio', 'Inicio'), ('core:dashboard', 'Dashboard'), ('personas:lista', 'Docentes'),
                           ('capacitaciones:lista_clasica', 'Capacitaciones'), ('capacitaciones:crear', 'Capacitaciones'),
                           ('capacitaciones:calendario', 'Más'), ('costos:dashboard', 'Más')):
            with self.subTest(url=url):
                self.assertContains(self.abrir(admin, url), f'aria-current="page">{texto}</a>', count=2)

    def test_lista_vacia_ajusta_las_columnas(self):
        for permisos, columnas in (([], 9), (['capacitaciones.view_evidencia'], 10)):
            usuario = usuario_con_permisos(f'col_{columnas}', 'capacitaciones.view_capacitacion', *permisos)
            self.assertContains(self.abrir(usuario, 'capacitaciones:lista_clasica'), f'colspan="{columnas}"')
