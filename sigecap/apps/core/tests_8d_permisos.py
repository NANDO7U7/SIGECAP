"""Tarea 8d: el Coordinador no edita capacitaciones guardadas ni borra evidencias, y cada botón
aparece solo a quien puede usarlo."""
import importlib
import json
import shutil
import tempfile
from datetime import date

from django.apps import apps as global_apps
from django.contrib.auth.models import Group, Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion, EncuestaSatisfaccion, Evidencia, Participacion
from apps.capacitaciones.reglas import anotar_eliminable
from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.personas.models import CompetenciaMatriz, MatriculaMatrizDocente, Persona

from .fabricas_pruebas import usuario_con_permisos

migracion = importlib.import_module('apps.core.migrations.0008_coordinador_sin_editar_capacitaciones')
COORDINADOR = 'Coordinador de capacitación'
MEDIA = tempfile.mkdtemp(prefix='sigecap-8d-')


def tearDownModule():
    shutil.rmtree(MEDIA, ignore_errors=True)


def usuario(nombre, *grupos, staff=False):
    user = User.objects.create_user(nombre, is_staff=staff)
    user.groups.set(Group.objects.filter(name__in=grupos))
    return user


def codenames(nombre_grupo):
    return set(Group.objects.get(name=nombre_grupo).permissions.values_list('codename', flat=True))


class MigracionTests(TestCase):
    RETIRADOS = set(migracion.PERMISOS_RETIRADOS)

    def permiso(self, codename):
        return Permission.objects.get(codename=codename)

    def test_retira_solo_tres_permisos_al_coordinador(self):
        actuales = codenames(COORDINADOR)
        self.assertFalse(actuales & self.RETIRADOS)
        self.assertLessEqual({
            'add_capacitacion', 'view_capacitacion', 'add_participacion', 'add_evidencia', 'view_evidencia',
            'add_persona', 'change_persona', 'aprobar_horas', 'add_matriculamatrizdocente',
        }, actuales)
        self.assertLessEqual(self.RETIRADOS, codenames('Administrador'))

    def test_revertir_devuelve_solo_lo_que_el_grupo_tenia(self):
        grupo = Group.objects.get(name=COORDINADOR)
        migracion.devolver_permisos(global_apps, None)
        self.assertLessEqual(self.RETIRADOS, codenames(COORDINADOR))
        base = codenames(COORDINADOR) - self.RETIRADOS
        for previos in (set(), {'change_capacitacion'}, {'delete_evidencia', 'change_evidencia'}, self.RETIRADOS):
            with self.subTest(previos=previos):
                grupo.permissions.set([p for p in grupo.permissions.all() if p.codename in base])
                grupo.permissions.add(*map(self.permiso, previos))
                for _ in range(2):
                    migracion.retirar_permisos(global_apps, None)
                    migracion.retirar_permisos(global_apps, None)  # idempotente
                    self.assertEqual(codenames(COORDINADOR), base)
                    migracion.devolver_permisos(global_apps, None)
                    self.assertEqual(codenames(COORDINADOR), base | previos)

    def test_no_toca_otros_grupos_ni_crea_el_que_falta(self):
        migracion.devolver_permisos(global_apps, None)
        ajeno = Group.objects.create(name='Grupo ajeno 8d')
        ajeno.permissions.add(*map(self.permiso, self.RETIRADOS))
        migracion.retirar_permisos(global_apps, None)
        self.assertEqual(codenames('Grupo ajeno 8d'), self.RETIRADOS)
        Group.objects.filter(name=COORDINADOR).delete()
        migracion.retirar_permisos(global_apps, None)
        migracion.devolver_permisos(global_apps, None)
        self.assertFalse(Group.objects.filter(name=COORDINADOR).exists())


@override_settings(MEDIA_ROOT=MEDIA)
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        Proveedor.objects.create(nombre='No especificado')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        cls.cap = Capacitacion.objects.create(
            codigo='CAP-8D-1', nombre='Original', area_formacion=cls.area, tipo_modalidad=cls.modalidad,
            horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1), estado='Finalizada')
        cls.inscrita = Persona.objects.create(codigo_empleado='8D-1', nombres='Ana', apellidos='Uno')
        cls.libre = Persona.objects.create(codigo_empleado='8D-2', nombres='Eva', apellidos='Dos')
        cls.part = Participacion.objects.create(capacitacion=cls.cap, persona=cls.inscrita)
        cls.ev = Evidencia.objects.create(capacitacion=cls.cap, tipo_evidencia='Otro', nombre_original='acta.pdf',
                                          archivo='evidencias/acta-8d.pdf')
        CompetenciaMatriz.objects.create(codigo='COMP-8D', nombre='Competencia',
                                         categoria=CompetenciaMatriz.CATEGORIAS[0][0])
        cls.coordinadores = (usuario('p_coord', COORDINADOR), usuario('p_coord_staff', COORDINADOR, staff=True))
        cls.admin = usuario('p_admin', 'Administrador', staff=True)
        cls.consulta = usuario('p_consulta', 'Consulta')
        cls.asistencia = usuario('p_asist', 'Registro de asistencia')

    def setUp(self):
        self.client.raise_request_exception = False

    def url(self, nombre, *args):
        return reverse(f'capacitaciones:{nombre}', args=[self.cap.pk, *args])

    def guardar_pif(self, **datos):
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps({
            'nombre_evento': 'Cambiado', 'area_pif': 'Especialidad', 'tipo': 'Taller', 'modalidad': 'Virtual',
            'proveedor': 'No especificado', 'fecha_inicio': '2026-03-01', 'estado': 'Planificada', **datos,
        }), content_type='application/json')


class CoordinadorTests(Base):
    def test_no_edita_ni_borra_lo_guardado(self):
        for user in self.coordinadores:
            self.client.force_login(user)
            intentos = {
                'formulario': lambda: self.client.get(self.url('editar')),
                'guardar formulario': lambda: self.client.post(self.url('editar'), {'nombre': 'Cambiado'}),
                'consola PIF': lambda: self.guardar_pif(id=str(self.cap.pk)),
                'estado': lambda: self.client.post(
                    reverse('core:cambiar_estado_capacitacion', args=[self.cap.pk]), {'nuevo_estado': 'Cancelada'}),
                'retirar': lambda: self.client.post(self.url('eliminar_participante', self.part.pk)),
                'borrar evidencia': lambda: self.client.post(self.url('eliminar_evidencia', self.ev.pk)),
                'borrar capacitación': lambda: self.client.post(self.url('eliminar')),
            }
            for nombre, intento in intentos.items():
                with self.subTest(user=user.username, intento=nombre):
                    self.assertEqual(intento().status_code, 403)
        self.cap.refresh_from_db()
        self.part.refresh_from_db()
        self.assertEqual((self.cap.nombre, self.cap.estado), ('Original', 'Finalizada'))
        self.assertEqual(self.part.estado_asistencia, 'Inscrito')
        self.assertTrue(Evidencia.objects.filter(pk=self.ev.pk).exists())

    def test_con_staff_tampoco_en_django_admin(self):
        self.client.force_login(self.coordinadores[1])
        for modelo, pk in (('capacitacion', self.cap.pk), ('evidencia', self.ev.pk)):
            with self.subTest(modelo=modelo):
                cambio = reverse(f'admin:capacitaciones_{modelo}_change', args=[pk])
                self.assertEqual(self.client.post(cambio, {}).status_code, 403)
                borrado = reverse(f'admin:capacitaciones_{modelo}_delete', args=[pk])
                self.assertEqual(self.client.post(borrado, {'post': 'yes'}).status_code, 403)
        self.assertTrue(Evidencia.objects.filter(pk=self.ev.pk, archivo='evidencias/acta-8d.pdf').exists())

    def test_sigue_registrando_inscribiendo_y_subiendo_evidencias(self):
        self.client.force_login(self.coordinadores[0])
        self.assertEqual(self.client.get(reverse('capacitaciones:crear')).status_code, 200)
        self.assertEqual(self.client.get(self.url('duplicar')).status_code, 200)
        response = self.guardar_pif(nombre_evento='Nueva 8d')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Capacitacion.objects.filter(nombre='Nueva 8d').exists())
        self.client.post(self.url('inscribir'), {'persona_id': str(self.libre.pk)})
        self.assertTrue(self.cap.participaciones.filter(persona=self.libre).exists())
        self.client.post(self.url('cargar_evidencia'), {
            'tipo_evidencia': 'Otro', 'archivo': SimpleUploadedFile('nueva.pdf', b'%PDF-1.4 prueba')})
        self.assertTrue(self.cap.evidencias.filter(nombre_original='nueva.pdf').exists())
        self.assertEqual(self.client.get(reverse('personas:editar', args=[self.libre.pk])).status_code, 200)


class AdministradorTests(Base):
    def test_edita_capacitaciones_y_borra_evidencias_pero_no_gestiona_usuarios(self):
        self.client.force_login(self.admin)
        response = self.guardar_pif(id=str(self.cap.pk))
        self.assertEqual(response.status_code, 200, response.content)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Cambiado')
        self.client.post(self.url('eliminar_evidencia', self.ev.pk))
        self.assertFalse(Evidencia.objects.filter(pk=self.ev.pk).exists())
        self.client.post(reverse('core:usuario_crud', args=['crear']), {
            'username': 'intruso', 'password': 'Clave-de-prueba-8d', 'rol': 'ADMIN'})
        self.assertFalse(User.objects.filter(username='intruso').exists())
        self.assertEqual(self.client.get(reverse('admin:auth_user_changelist')).status_code, 403)


class BotonesTests(Base):
    """Cada acción visible es una que el servidor permite."""

    def enlaces(self):
        return {
            'editar': self.url('editar'), 'duplicar': self.url('duplicar'), 'qr': self.url('qr_asistencia'),
            'eliminar': self.url('eliminar'), 'cargar': self.url('cargar_evidencia'),
            'borrar evidencia': self.url('eliminar_evidencia', self.ev.pk),
            'retirar': self.url('eliminar_participante', self.part.pk), 'inscribir': self.url('inscribir'),
            'encuesta': self.url('encuesta'),
        }

    def visibles(self, user, pagina):
        self.client.force_login(user)
        response = self.client.get(pagina)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        return {nombre for nombre, url in self.enlaces().items() if f'"{url}"' in html}, html

    def test_ficha(self):
        registrar = {'duplicar', 'qr', 'cargar', 'inscribir', 'encuesta'}
        for user, esperados in (
            (self.admin, set(self.enlaces()) - {'eliminar'}), (self.coordinadores[0], registrar), (self.coordinadores[1], registrar),
            (self.asistencia, {'qr', 'encuesta'}), (self.consulta, set()),
        ):
            with self.subTest(user=user.username):
                visibles, html = self.visibles(user, self.url('detalle'))
                self.assertEqual(visibles, esperados)
                self.assertEqual('modalEliminarCapacitacionDetalle' in html, 'eliminar' in esperados)
                self.assertEqual('modalEvidencia' in html, 'cargar' in esperados)
                ficha = reverse('personas:ficha', args=[self.inscrita.pk])
                self.assertEqual(f'"{ficha}"' in html, user != self.asistencia)

    def test_listado(self):
        for user, esperados in (
            (self.admin, {'editar', 'duplicar', 'qr'}), (self.coordinadores[0], {'duplicar', 'qr'}),
            (self.asistencia, {'qr'}), (self.consulta, set()),
        ):
            with self.subTest(user=user.username):
                self.assertEqual(self.visibles(user, reverse('capacitaciones:lista_clasica'))[0], esperados)

    def test_panel_de_administracion(self):
        pagina = reverse('core:panel_administracion') + '?tab=capacitaciones'
        estado = reverse('core:cambiar_estado_capacitacion', args=[self.cap.pk])
        for user, puede in ((self.admin, True), (self.coordinadores[1], False)):
            with self.subTest(user=user.username):
                visibles, html = self.visibles(user, pagina)
                self.assertEqual('editar' in visibles, puede)
                self.assertEqual(f'"{estado}"' in html, puede)
                self.assertNotIn(self.url('eliminar'), html)  # tiene una inscripción

    def test_docentes_y_matriz(self):
        for user, puede in ((self.admin, True), (self.coordinadores[0], True), (self.consulta, False)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                crear = f'"{reverse("personas:crear")}"'
                editar = f'"{reverse("personas:editar", args=[self.libre.pk])}"'
                padron = self.client.get(reverse('personas:lista')).content.decode()
                ficha = self.client.get(reverse('personas:ficha', args=[self.libre.pk])).content.decode()
                matriz = self.client.get(reverse('personas:matriz_docente')).content.decode()
                self.assertIn(self.libre.codigo_empleado, matriz)
                self.assertEqual((crear in padron, editar in ficha, crear in matriz), (puede,) * 3)
                self.assertEqual('onclick="abrirModalMatricula' in matriz, puede)
                self.assertEqual('id="modalMatricula"' in matriz, puede)

    def test_eliminar_solo_se_ofrece_si_el_servidor_lo_permite(self):
        libre = Capacitacion.objects.create(
            codigo='CAP-8D-2', nombre='Sin inscripciones', area_formacion=self.area, tipo_modalidad=self.modalidad,
            horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
        Evidencia.objects.create(capacitacion=libre, tipo_evidencia='Otro', nombre_original='b.pdf', archivo='b.pdf')
        parcial = usuario_con_permisos('p_parcial', 'capacitaciones.view_capacitacion',
                                       'capacitaciones.delete_capacitacion')
        sin_evidencia = Capacitacion.objects.create(
            codigo='CAP-8D-4', nombre='Sin nada', area_formacion=self.area, tipo_modalidad=self.modalidad,
            horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
        # El valor es igual con y sin evidencias: no revela si existen a quien no puede verlas.
        for user, esperado in ((self.admin, True), (parcial, False), (self.coordinadores[0], False)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                ficha = self.client.get(reverse('capacitaciones:detalle', args=[libre.pk])).content.decode()
                self.assertEqual(reverse('capacitaciones:eliminar', args=[libre.pk]) in ficha, esperado)
                consola = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
                datos = {c['id']: c['eliminable'] for c in json.loads(consola.context['capacitaciones_json'])}
                self.assertEqual(datos, {str(libre.pk): esperado, str(sin_evidencia.pk): esperado,
                                         str(self.cap.pk): False})
        self.client.force_login(self.admin)
        panel = self.client.get(reverse('core:panel_administracion') + '?tab=capacitaciones').content.decode()
        self.assertIn(reverse('capacitaciones:eliminar', args=[libre.pk]), panel)
        with self.assertNumQueries(1):
            list(anotar_eliminable(Capacitacion.objects.all(), User(is_active=True, is_superuser=True)))

    def test_registro_de_asistencia_no_recibe_el_padron_ni_las_evidencias(self):
        self.client.force_login(self.asistencia)
        # El padrón ya no va entero en la ficha: llega por el buscador (?docente=), que tampoco le responde.
        html = self.client.get(self.url('detalle'), {'docente': self.libre.codigo_empleado}).content.decode()
        for dato in (self.libre.codigo_empleado, str(self.libre.pk), self.ev.nombre_original):
            self.assertNotIn(dato, html)
        self.assertIn(self.inscrita.codigo_empleado, html)  # los inscritos sí
        self.client.force_login(self.coordinadores[0])
        html = self.client.get(self.url('detalle'), {'docente': self.libre.codigo_empleado}).content.decode()
        self.assertIn(str(self.libre.pk), html)
        self.assertIn(self.ev.nombre_original, html)

    def test_registro_de_asistencia_no_recibe_resumen_de_evidencias_ni_comentarios(self):
        EncuestaSatisfaccion.objects.create(
            capacitacion=self.cap, claridad_facilitador=5, dominio_tema=5, utilidad_practica=5,
            materiales_recursos=5, aspectos_positivos='Comentario privado 8D')
        sin_evidencia = Capacitacion.objects.create(
            codigo='CAP-8D-3', nombre='Sin evidencia', area_formacion=self.area, tipo_modalidad=self.modalidad,
            horas_duracion=8, fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1), estado='Finalizada')
        lista = reverse('capacitaciones:lista_clasica')
        for user, ve in ((self.asistencia, False), (self.consulta, True), (self.coordinadores[0], True)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                ficha = self.client.get(self.url('detalle')).content.decode()
                self.assertEqual('Comentario privado 8D' in ficha, ve)
                self.assertEqual('data-resumen-evidencias' in ficha, ve)
                self.assertIn('Índice de Satisfacción', ficha)  # el promedio sí es común
                response = self.client.get(lista)
                self.assertEqual('<th>Evidencias</th>' in response.content.decode(), ve)
                self.assertEqual(response.context['total_evidencias_pendientes'], int(ve))
                filtrada = self.client.get(lista, {'evidencias_pendientes': '1'}).context['capacitaciones']
                self.assertEqual({c.pk for c in filtrada}, {sin_evidencia.pk} | (set() if ve else {self.cap.pk}))

    def test_confirmacion_qr_enlaza_el_portal_solo_con_permiso(self):
        for user, enlaza in ((self.asistencia, False), (self.coordinadores[0], True)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                html = self.client.post(self.url('asistencia_qr'), {
                    'identificador': self.inscrita.codigo_empleado}).content.decode()
                self.assertIn('Asistencia Registrada', html)
                self.assertEqual('/personas/portal/' in html, enlaza)

    def test_encuesta_nominada_vuelve_a_una_pagina_permitida(self):
        for user, portal in ((self.asistencia, False), (self.coordinadores[0], True)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                url = f"{self.url('encuesta')}?docente={self.inscrita.pk}"
                self.assertEqual('href="/personas/portal/?docente=' in self.client.get(url).content.decode(), portal)
                response = self.client.post(url, {}, follow=True)
                self.assertEqual(response.status_code, 200)

    def test_matriz_distingue_alta_y_modificacion(self):
        comp = CompetenciaMatriz.objects.get(codigo='COMP-8D')
        MatriculaMatrizDocente.objects.create(persona=self.inscrita, competencia=comp, estado='En Curso',
                                              nombre_curso_especialidad='Especialidad 8D')
        for permiso, con_matricula, vacia in (('add', False, True), ('change', True, False)):
            with self.subTest(permiso=permiso):
                self.client.force_login(usuario_con_permisos(
                    f'p_m_{permiso}', 'personas.view_matriculamatrizdocente',
                    f'personas.{permiso}_matriculamatrizdocente'))
                html = self.client.get(reverse('personas:matriz_docente')).content.decode()
                self.assertEqual(f"abrirModalMatricula('{self.inscrita.pk}'" in html, con_matricula)
                self.assertEqual(f"abrirModalMatricula('{self.libre.pk}'" in html, vacia)
                # El formulario lleva lo guardado; el botón de elección libre pide ambos permisos.
                self.assertEqual('data-especialidad="Especialidad 8D"' in html, con_matricula)
                self.assertNotIn("abrirModalMatricula('', '')", html)
                self.assertNotIn(reverse('personas:ficha', args=[self.inscrita.pk]), html)
                self.assertNotIn(f'href="{reverse("personas:lista")}"', html)
                self.assertIn('id="modalMatricula"', html)
        self.client.force_login(self.coordinadores[0])
        html = self.client.get(reverse('personas:matriz_docente')).content.decode()
        self.assertIn("abrirModalMatricula('', '')", html)

    def test_portal(self):
        encuesta, matriz = self.url('encuesta'), f'"{reverse("personas:matriz_docente")}" style='
        for user, responde, ve_matriz in (
            (self.coordinadores[0], True, True), (self.consulta, False, True),
            (usuario_con_permisos('p_padron', 'personas.view_persona'), False, False),
        ):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                html = self.client.get(reverse('personas:portal_docente'), {'docente': self.inscrita.pk}).content.decode()
                self.assertIn(self.cap.nombre, html)
                self.assertEqual((encuesta in html, matriz in html), (responde, ve_matriz))

    def test_perfil_pif(self):
        self.client.force_login(self.coordinadores[0])
        perfil = self.client.get(reverse('capacitaciones:sistema_gestion')).context['current_user_profile']
        self.assertEqual((perfil['can_create'], perfil['can_edit'], perfil['can_delete']), (True, False, False))
        self.assertEqual(perfil['label'], 'Registro UGB · PIF')
