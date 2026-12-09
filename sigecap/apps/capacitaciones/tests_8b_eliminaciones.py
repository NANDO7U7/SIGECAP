"""Tarea 8b: eliminaciones, archivos, transacciones y bitácora (C, C2, E, E2-E6; D6, D7, D9, D11)."""
import shutil
import tempfile
from datetime import date
from unittest import mock

from django.contrib.auth.models import Group, Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.core.models import AuditLog
from apps.costos.models import GastoCapacitacion
from apps.personas.models import Persona

from .models import Capacitacion, EncuestaSatisfaccion, Evidencia, Participacion

MEDIA = tempfile.mkdtemp(prefix='sigecap-8b-')


def tearDownModule():
    shutil.rmtree(MEDIA, ignore_errors=True)


def usuario(nombre, *permisos, grupo=None, staff=False):
    user = User.objects.create_user(nombre, is_staff=staff)
    for permiso in permisos:
        app, codename = permiso.split('.')
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    if grupo:
        user.groups.add(Group.objects.get(name=grupo))
    return user


@override_settings(MEDIA_ROOT=MEDIA)
class EliminacionBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.admin = usuario('d_admin', grupo='Administrador')

    def setUp(self):
        self.client.raise_request_exception = False
        self.cap = self.nueva_capacitacion('CAP-8B-D1')

    def nueva_capacitacion(self, codigo):
        return Capacitacion.objects.create(
            codigo=codigo, nombre=f'Curso {codigo}', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proyecto=self.proyecto, proveedor=self.proveedor, horas_duracion=8,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))

    def evidencia(self, cap=None):
        ev = Evidencia.objects.create(capacitacion=cap or self.cap, tipo_evidencia='Otro', nombre_original='acta.pdf',
                                      archivo=SimpleUploadedFile('acta.pdf', b'%PDF-1.4 prueba'))
        return ev, ev.archivo.storage, ev.archivo.name

    def dependientes(self):
        GastoCapacitacion.objects.create(capacitacion=self.cap, rubro='Otro', monto_planificado=5, monto_ejecutado=5)
        EncuestaSatisfaccion.objects.create(capacitacion=self.cap, claridad_facilitador=5, dominio_tema=5,
                                            utilidad_practica=5, materiales_recursos=5)
        return self.evidencia()


class EliminarEvidenciaTests(EliminacionBase):
    def url(self, ev, cap=None):
        return reverse('capacitaciones:eliminar_evidencia', args=[(cap or self.cap).pk, ev.pk])

    def test_change_capacitacion_sin_delete_evidencia_no_basta(self):
        ev, storage, nombre = self.evidencia()
        self.client.force_login(usuario('d_change', 'capacitaciones.change_capacitacion',
                                        'capacitaciones.change_evidencia'))
        self.assertEqual(self.client.post(self.url(ev)).status_code, 403)
        self.assertTrue(Evidencia.objects.filter(pk=ev.pk).exists())
        self.assertTrue(storage.exists(nombre))
        self.client.force_login(usuario('d_delete', 'capacitaciones.delete_evidencia'))
        self.assertEqual(self.client.post(self.url(ev)).status_code, 403)

    def test_borra_registro_bitacora_y_archivo_tras_el_commit(self):
        for nombre_usuario, user in (('individual', usuario('d_ok', 'capacitaciones.change_capacitacion',
                                                             'capacitaciones.delete_evidencia')),
                                     ('coordinador', usuario('d_coord', grupo='Coordinador de capacitación'))):
            with self.subTest(nombre_usuario):
                ev, storage, nombre = self.evidencia()
                self.client.force_login(user)
                with self.captureOnCommitCallbacks() as callbacks:
                    response = self.client.post(self.url(ev))
                self.assertEqual(response.status_code, 302)
                self.assertFalse(Evidencia.objects.filter(pk=ev.pk).exists())
                self.assertTrue(storage.exists(nombre))  # todavía no se confirmó la transacción
                for callback in callbacks:
                    callback()
                self.assertFalse(storage.exists(nombre))
                self.assertEqual(AuditLog.objects.filter(accion='DELETE', tabla_afectada='evidencias',
                                                         registro_id=str(ev.pk)).count(), 1)

    def test_fallo_en_la_transaccion_conserva_registro_y_archivo(self):
        ev, storage, nombre = self.evidencia()
        self.client.force_login(self.admin)
        with mock.patch('apps.core.views.registrar_log', side_effect=RuntimeError('fallo simulado')), \
                self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertEqual(self.client.post(self.url(ev)).status_code, 500)
        self.assertEqual(callbacks, [])
        self.assertTrue(Evidencia.objects.filter(pk=ev.pk).exists())
        self.assertTrue(storage.exists(nombre))

    def test_fallo_del_almacenamiento_tras_el_commit_se_registra(self):
        ev, storage, nombre = self.evidencia()
        self.client.force_login(self.admin)
        with mock.patch('django.core.files.storage.FileSystemStorage.delete', side_effect=OSError('disco')), \
                self.assertLogs('apps.capacitaciones.archivos', level='ERROR') as log, \
                self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(self.url(ev)).status_code, 302)
        self.assertFalse(Evidencia.objects.filter(pk=ev.pk).exists())
        self.assertIn(nombre, '\n'.join(log.output))

    def test_evidencia_de_otra_capacitacion_404_y_get_no_borra(self):
        otra = self.nueva_capacitacion('CAP-8B-D2')
        ev, _, _ = self.evidencia(otra)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.url(ev, self.cap)).status_code, 404)
        self.assertEqual(self.client.get(self.url(ev, otra)).status_code, 302)
        self.assertTrue(Evidencia.objects.filter(pk=ev.pk).exists())


class EliminarCapacitacionTests(EliminacionBase):
    def web(self, user):
        self.client.force_login(user)
        return self.client.post(reverse('capacitaciones:eliminar', args=[self.cap.pk]))

    def api(self, user):
        self.client.force_login(user)
        return self.client.post(reverse('capacitaciones:eliminar_pif', args=[self.cap.pk]))

    def intactos(self):
        return (Capacitacion.objects.filter(pk=self.cap.pk).exists(), GastoCapacitacion.objects.count(),
                EncuestaSatisfaccion.objects.count(), Evidencia.objects.count(), AuditLog.objects.count())

    def test_sin_permisos_de_lo_que_cae_en_cascada_se_rechaza_todo(self):
        _, storage, nombre = self.dependientes()
        antes = self.intactos()
        parcial = usuario('d_parcial', 'capacitaciones.delete_capacitacion', 'capacitaciones.view_capacitacion',
                          'costos.delete_gastocapacitacion', 'capacitaciones.delete_evidencia')
        for user in (usuario('d_solo', 'capacitaciones.delete_capacitacion', 'capacitaciones.view_capacitacion'),
                     parcial):
            with self.subTest(user=user.username):
                response = self.web(user)
                self.assertEqual(response.status_code, 302)
                self.assertRedirects(response, reverse('capacitaciones:detalle', args=[self.cap.pk]),
                                     fetch_redirect_response=False)
                self.assertEqual(self.api(user).status_code, 403)
                self.assertEqual(self.intactos(), antes)
        self.assertTrue(storage.exists(nombre))

    def test_con_todos_los_permisos_borra_registra_y_programa_archivos(self):
        for via in ('web', 'api'):
            with self.subTest(via=via):
                _, storage, nombre = self.dependientes()
                with self.captureOnCommitCallbacks(execute=True):
                    response = getattr(self, via)(self.admin)
                self.assertIn(response.status_code, (200, 302))
                self.assertEqual(self.intactos()[:4], (False, 0, 0, 0))
                self.assertFalse(storage.exists(nombre))
                self.assertEqual(AuditLog.objects.filter(accion='DELETE', tabla_afectada='capacitaciones',
                                                         registro_id=str(self.cap.pk)).count(), 1)
                self.cap = self.nueva_capacitacion(f'CAP-8B-{via}')

    def test_con_inscripciones_se_conserva_sin_bitacora(self):
        Participacion.objects.create(capacitacion=self.cap,
                                     persona=Persona.objects.create(codigo_empleado='D-P1', nombres='A', apellidos='B'))
        self.assertEqual(self.web(self.admin).status_code, 302)
        self.assertEqual(self.api(self.admin).status_code, 409)
        self.assertTrue(Capacitacion.objects.filter(pk=self.cap.pk).exists())
        self.assertFalse(AuditLog.objects.filter(accion='DELETE').exists())

    def test_fallo_al_borrar_no_deja_bitacora_falsa(self):
        for via in ('web', 'api'):
            with self.subTest(via=via), mock.patch.object(Capacitacion, 'delete',
                                                         side_effect=ProtectedError('simulado', set())):
                getattr(self, via)(self.admin)
                self.assertTrue(Capacitacion.objects.filter(pk=self.cap.pk).exists())
                self.assertFalse(AuditLog.objects.filter(accion='DELETE').exists())

    def test_django_admin_exige_los_permisos_de_lo_que_cae_en_cascada(self):
        self.dependientes()
        staff = usuario('d_staff', 'capacitaciones.delete_capacitacion', 'capacitaciones.view_capacitacion',
                        staff=True)
        self.client.force_login(staff)
        url = reverse('admin:capacitaciones_capacitacion_delete', args=[self.cap.pk])
        self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code, 403)
        changelist = reverse('admin:capacitaciones_capacitacion_changelist')
        self.client.post(changelist, {'action': 'delete_selected', '_selected_action': [self.cap.pk], 'post': 'yes'})
        self.assertEqual(self.intactos()[:4], (True, 1, 1, 1))


class EliminacionesCatalogoYUsuarioTests(EliminacionBase):
    def setUp(self):
        super().setUp()
        self.superusuario = User.objects.create_superuser('d_super')
        self.client.force_login(self.superusuario)

    def test_borrado_protegido_no_deja_bitacora(self):
        self.client.post(reverse('core:catalogo_crud', args=['area', 'eliminar']), {'id': self.area.pk})
        self.assertTrue(AreaFormacion.objects.filter(pk=self.area.pk).exists())
        self.assertFalse(AuditLog.objects.filter(accion='DELETE').exists())

    def test_borrado_exitoso_deja_una_bitacora(self):
        facultad = Facultad.objects.create(codigo='F-8B', nombre='Facultad 8b')
        self.client.post(reverse('core:catalogo_crud', args=['facultad', 'eliminar']), {'id': facultad.pk})
        self.assertFalse(Facultad.objects.filter(pk=facultad.pk).exists())
        self.assertEqual(AuditLog.objects.filter(accion='DELETE', tabla_afectada='facultades',
                                                 registro_id=str(facultad.pk)).count(), 1)
        otro = User.objects.create_user('d_borrable')
        self.client.post(reverse('core:usuario_crud', args=['eliminar']), {'user_id': otro.pk})
        self.assertEqual(AuditLog.objects.filter(accion='DELETE', tabla_afectada='auth_user',
                                                 registro_id=str(otro.pk)).count(), 1)

    def test_fallo_al_borrar_usuario_no_deja_bitacora(self):
        otro = User.objects.create_user('d_no_borrable')
        with mock.patch.object(User, 'delete', side_effect=ProtectedError('simulado', set())):
            self.client.post(reverse('core:usuario_crud', args=['eliminar']), {'user_id': otro.pk})
        self.assertTrue(User.objects.filter(pk=otro.pk).exists())
        self.assertFalse(AuditLog.objects.filter(accion='DELETE').exists())


class RetiroYAprobacionTests(EliminacionBase):
    """D7: retirar exige change_capacitacion (excepción institucional). D11: aprobar horas exige staff."""

    def setUp(self):
        super().setUp()
        self.persona = Persona.objects.create(codigo_empleado='D-R1', nombres='Re', apellidos='Tiro')
        self.part = Participacion.objects.create(capacitacion=self.cap, persona=self.persona)

    def test_retiro_con_change_capacitacion_sin_change_participacion(self):
        user = usuario('d_retiro', 'capacitaciones.change_capacitacion')
        self.assertFalse(user.has_perm('capacitaciones.change_participacion'))
        self.client.force_login(user)
        url = reverse('capacitaciones:eliminar_participante', args=[self.cap.pk, self.part.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        self.part.refresh_from_db()
        self.assertEqual(self.part.estado_asistencia, 'Cancelado')
        self.assertTrue(Participacion.objects.filter(pk=self.part.pk).exists())  # historial conservado

    def test_retiro_sin_change_capacitacion_o_de_otra_capacitacion(self):
        self.client.force_login(usuario('d_sin', 'capacitaciones.change_participacion'))
        url = reverse('capacitaciones:eliminar_participante', args=[self.cap.pk, self.part.pk])
        self.assertEqual(self.client.post(url).status_code, 403)
        otra = self.nueva_capacitacion('CAP-8B-OTRA')
        self.client.force_login(self.admin)
        ajena = reverse('capacitaciones:eliminar_participante', args=[otra.pk, self.part.pk])
        self.assertEqual(self.client.post(ajena).status_code, 404)
        self.part.refresh_from_db()
        self.assertEqual(self.part.estado_asistencia, 'Inscrito')

    def test_aprobar_horas_exige_staff_al_coordinador(self):
        url = reverse('capacitaciones:revisar_horas', args=[self.cap.pk])
        datos = {'accion': 'x', 'participante': str(self.part.pk)}
        self.client.force_login(usuario('d_coord_ns', grupo='Coordinador de capacitación'))
        self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.client.force_login(usuario('d_coord_st', grupo='Coordinador de capacitación', staff=True))
        self.assertEqual(self.client.post(url, datos).status_code, 302)
