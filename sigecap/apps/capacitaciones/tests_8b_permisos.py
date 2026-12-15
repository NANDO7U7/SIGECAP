"""Tarea 8b: permisos de altas indirectas (hallazgos A y B).

Inscribir a alguien nuevo exige add_participacion, también desde la Consola PIF y el Excel.
La denegación revierte toda la operación.
"""
import json
from datetime import date

from django.contrib.auth.models import Group, Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.personas.models import Persona

from .models import Capacitacion, Participacion
from .tests_excel_pif import CONTENT_TYPE_XLSX, fila_registro, libro_registro


def usuario(nombre, *permisos, grupo=None):
    user = User.objects.create_user(nombre)
    for permiso in permisos:
        app, codename = permiso.split('.')
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    if grupo:
        user.groups.add(Group.objects.get(name=grupo))
    return user


class AltasIndirectasBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.persona = Persona.objects.create(codigo_empleado='EMP-8B-1', nombres='Ana', apellidos='Prueba', cargo_actual='Docente')
        cls.inscrita = Persona.objects.create(codigo_empleado='EMP-8B-2', nombres='Luis', apellidos='Inscrito', cargo_actual='Docente')

    def setUp(self):
        self.cap = Capacitacion.objects.create(
            codigo='CAP-8B-P', nombre='Original', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proyecto=self.proyecto, proveedor=self.proveedor, horas_duracion=8,
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))
        Participacion.objects.create(capacitacion=self.cap, persona=self.inscrita)

    def guardar(self, user, asistentes, nombre='Renombrado'):
        self.client.force_login(user)
        payload = {'id': str(self.cap.pk), 'nombre_evento': nombre, 'asistentes': asistentes}
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    @staticmethod
    def asistente(persona):
        return {'nombre': persona.nombre_completo, 'persona_id': str(persona.pk), 'puesto': persona.cargo_actual}


class ParticipacionDesdePifTests(AltasIndirectasBase):
    def test_sin_add_participacion_no_inscribe_y_revierte_todo(self):
        editor = usuario('p_editor', 'capacitaciones.change_capacitacion')
        response = self.guardar(editor, [self.asistente(self.inscrita), self.asistente(self.persona)])
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Participacion.objects.filter(capacitacion=self.cap, persona=self.persona).exists())
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.nombre, 'Original')

    def test_participacion_existente_no_exige_permiso_de_alta(self):
        editor = usuario('p_editor2', 'capacitaciones.change_capacitacion')
        response = self.guardar(editor, [self.asistente(self.inscrita)])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Participacion.objects.filter(capacitacion=self.cap).count(), 1)

    def test_con_add_participacion_inscribe(self):
        for nombre, user in (
            ('individual', usuario('p_alta', 'capacitaciones.change_capacitacion', 'capacitaciones.add_participacion')),
            ('coordinador que además edita', usuario('p_coord', 'capacitaciones.change_capacitacion',
                                                     grupo='Coordinador de capacitación')),
        ):
            with self.subTest(nombre):
                Participacion.objects.filter(persona=self.persona).delete()
                response = self.guardar(user, [self.asistente(self.persona)])
                self.assertEqual(response.status_code, 200, response.content)
                self.assertTrue(Participacion.objects.filter(capacitacion=self.cap, persona=self.persona).exists())


class ParticipacionDesdeExcelTests(AltasIndirectasBase):
    def importar(self, user):
        fila = fila_registro('Evento 8b')
        fila[10] = self.persona.nombre_completo
        self.client.force_login(user)
        archivo = SimpleUploadedFile('p.xlsx', libro_registro([fila]), content_type=CONTENT_TYPE_XLSX)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'), {'excel_file': archivo})

    def test_sin_add_participacion_la_importacion_se_deniega_y_revierte(self):
        user = usuario('x_import', 'capacitaciones.add_capacitacion', 'personas.add_persona')
        response = self.importar(user)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Capacitacion.objects.filter(nombre='Evento 8b').exists())
        self.assertFalse(Participacion.objects.filter(persona=self.persona).exists())

    def test_con_add_participacion_importa_e_inscribe(self):
        user = usuario('x_import2', 'capacitaciones.add_capacitacion', 'personas.add_persona',
                       'capacitaciones.add_participacion')
        response = self.importar(user)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Participacion.objects.filter(capacitacion__nombre='Evento 8b', persona=self.persona).exists())
