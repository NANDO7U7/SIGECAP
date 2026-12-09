"""Tarea 8b: validación de entradas de la Consola PIF, del login PIF y de las encuestas.

Ninguna entrada mal formada produce un 500 ni modifica datos (hallazgos I, I2, I3; D14).
"""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Facultad, Proveedor, Proyecto, TipoModalidad
from apps.costos.models import GastoCapacitacion
from apps.personas.models import Persona

from .models import Capacitacion, EncuestaSatisfaccion, Participacion

UUID_INEXISTENTE = '00000000-0000-0000-0000-000000000000'


class EntradaBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto')
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.admin = User.objects.create_user('e_admin')
        cls.admin.groups.add(Group.objects.get(name='Administrador'))

    def setUp(self):
        self.client.raise_request_exception = False
        self.cap = Capacitacion.objects.create(
            codigo='CAP-8B-E', nombre='Original', area_formacion=self.area, tipo_modalidad=self.modalidad,
            proyecto=self.proyecto, proveedor=self.proveedor, horas_duracion=8, estado='Finalizada',
            fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 1))

    def post_pif(self, payload, user=None):
        self.client.force_login(user or self.admin)
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def estado_base(self):
        return (Capacitacion.objects.count(), Participacion.objects.count(), Persona.objects.count(),
                Facultad.objects.count(), Proveedor.objects.count(), GastoCapacitacion.objects.count(),
                Capacitacion.objects.values_list('nombre', 'estado', 'fecha_inicio').get(pk=self.cap.pk))


class EntradaPifTests(EntradaBase):
    CASOS = {
        'nombre_int': {'nombre_evento': 123},
        'nombre_null': {'nombre_evento': None},
        'nombre_vacio': {'nombre_evento': '  '},
        'nombre_largo': {'nombre_evento': 'x' * 251},
        'proyecto_int': {'codigo_proyecto': 5},
        'proyecto_largo': {'codigo_proyecto': 'P' * 51},
        'proveedor_lista': {'proveedor': ['x']},
        'contacto_dict': {'contacto': {'a': 1}},
        'localidad_null': {'localidad': None},
        'horario_dict': {'horario': {'a': 1}},
        'comentarios_lista': {'comentarios': [1]},
        'tipo_lista': {'tipo': ['Taller']},
        'modalidad_bool': {'modalidad': True},
        'area_int': {'area_pif': 7},
        'lugar_largo': {'lugar': 'x' * 251},
        'asistente_int': {'asistentes': [1]},
        'asistente_lista': {'asistentes': [['Ana']]},
        'asistente_nombre_int': {'asistentes': [{'nombre': 5}]},
        'asistente_puesto_dict': {'asistentes': [{'nombre': 'Ana Prueba', 'puesto': {}}]},
        'asistente_uuid_malo': {'asistentes': [{'nombre': 'Ana Prueba', 'persona_id': 'xx'}]},
        'asistente_uuid_int': {'asistentes': [{'nombre': 'Ana Prueba', 'persona_id': 5}]},
        'asistente_nombre_largo': {'asistentes': [{'nombre': 'A' * 101}]},
        'unidades_int': {'unidades': [1]},
        'unidades_dict': {'unidades': {'a': 'b'}},
        'unidades_numero': {'unidades': 5},
        'unidad_larga': {'unidades': ['U' * 151]},
        'fecha_mala': {'fecha_inicio': '2026-13-45'},
        'fecha_texto': {'fecha_inicio': 'mañana'},
        'fecha_numero': {'fecha_inicio': 20260101},
        'estado_inventado': {'estado': 'Inventado'},
        'estado_null': {'estado': None},
    }

    def test_entradas_mal_formadas_responden_400_sin_cambios(self):
        for editar in (False, True):
            for nombre, extra in self.CASOS.items():
                payload = {'nombre_evento': 'Original', **({'id': str(self.cap.pk)} if editar else {}), **extra}
                with self.subTest(caso=nombre, editar=editar):
                    antes = self.estado_base()
                    response = self.post_pif(payload)
                    self.assertEqual(response.status_code, 400, response.content)
                    self.assertEqual(response.json()['status'], 'error')
                    self.assertNotIn('Traceback', response.content.decode())
                    self.assertEqual(self.estado_base(), antes)

    def test_asistente_inexistente_responde_404_sin_cambios(self):
        antes = self.estado_base()
        response = self.post_pif({'id': str(self.cap.pk), 'nombre_evento': 'Otro nombre',
                                  'asistentes': [{'nombre': 'Ana Prueba', 'persona_id': UUID_INEXISTENTE}]})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.estado_base(), antes)

    def test_id_mal_formado_responde_400(self):
        for valor in ('zz', ['x'], {'a': 1}, True):
            with self.subTest(valor=valor):
                self.assertEqual(self.post_pif({'id': valor, 'nombre_evento': 'X'}).status_code, 400)

    def test_cuerpo_no_valido(self):
        self.client.force_login(self.admin)
        url = reverse('capacitaciones:guardar_pif')
        self.assertEqual(self.client.post(url, '{"a":', content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post(url, '[1]', content_type='application/json').status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_formatos_validos_de_la_interfaz_se_conservan(self):
        # Cuerpo de formulario, unidades como texto, asistentes como texto JSON, id nulo y horas no numéricas.
        Facultad.objects.create(codigo='FA', nombre='Facultad A')
        Facultad.objects.create(codigo='FB', nombre='Facultad B')
        Persona.objects.create(codigo_empleado='E-ANA', nombres='Ana', apellidos='Prueba', cargo_actual='Docente')
        self.client.force_login(self.admin)
        response = self.client.post(reverse('capacitaciones:guardar_pif'), {
            'nombre_evento': 'Por formulario', 'unidades': 'Facultad A\nFacultad B', 'fecha_inicio': '2026-04-02',
            'asistentes': json.dumps([{'nombre': 'Ana Prueba', 'puesto': 'Docente'}]), 'horas_totales': 'abc',
        })
        self.assertEqual(response.status_code, 200, response.content)
        cap = Capacitacion.objects.get(nombre='Por formulario')
        self.assertEqual((cap.horas_duracion, cap.fecha_inicio, cap.facultades.count()), (8, date(2026, 4, 2), 2))
        response = self.post_pif({'id': None, 'nombre_evento': 'Con id nulo', 'horas_totales': 'Infinity',
                                  'asistentes': 'no es json'})
        self.assertEqual(response.status_code, 200, response.content)

    def test_estado_de_la_interfaz_se_normaliza(self):
        # La interfaz envía «En curso»; se guarda la opción canónica «En Curso».
        response = self.post_pif({'id': str(self.cap.pk), 'nombre_evento': 'Original', 'estado': 'En curso'})
        self.assertEqual(response.status_code, 200, response.content)
        self.cap.refresh_from_db()
        self.assertEqual(self.cap.estado, 'En Curso')


class AuthLoginApiTests(TestCase):
    def test_tipos_no_texto_responden_400(self):
        user = User.objects.create_user('l_user', password='Clave-Prueba-8b!')
        self.client.force_login(user)
        url = reverse('capacitaciones:auth_login')
        for body in ({'username': 5, 'password': 'x'}, {'username': ['a']}, {'username': 'a', 'password': {'a': 1}},
                     {'username': None, 'password': None}):
            with self.subTest(body=body):
                response = self.client.post(url, json.dumps(body), content_type='application/json')
                self.assertIn(response.status_code, (400, 401))
        response = self.client.post(url, json.dumps({'username': 'l_user', 'password': 'Clave-Prueba-8b!'}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 200)


class EncuestaTests(EntradaBase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('enc_user')
        self.user.user_permissions.add(Permission.objects.get(codename='add_encuestasatisfaccion'))
        self.client.force_login(self.user)
        self.url = reverse('capacitaciones:encuesta', args=[self.cap.pk])
        self.participante = Persona.objects.create(codigo_empleado='ENC-1', nombres='Par', apellidos='Ticipante')
        Participacion.objects.create(capacitacion=self.cap, persona=self.participante)
        self.ajeno = Persona.objects.create(codigo_empleado='ENC-2', nombres='Aje', apellidos='No')

    def responder(self, **extra):
        datos = {'claridad_facilitador': 5, 'dominio_tema': 4, 'utilidad_practica': 3, 'materiales_recursos': 2}
        datos.update(extra)
        return self.client.post(self.url, datos)

    def test_identificador_mal_formado_o_ajeno_se_rechaza(self):
        for docente in ('xx', UUID_INEXISTENTE, str(self.ajeno.pk)):
            with self.subTest(docente=docente):
                self.assertEqual(self.client.get(f'{self.url}?docente={docente}').status_code, 302)
                self.assertEqual(self.responder(participante_id=docente).status_code, 302)
        self.assertFalse(EncuestaSatisfaccion.objects.exists())

    def test_calificaciones_fuera_de_rango_se_rechazan(self):
        for valor in ('0', '6', '99', '-1', 'abc', '4.5'):
            with self.subTest(valor=valor):
                self.assertEqual(self.responder(claridad_facilitador=valor).status_code, 200)
        self.assertFalse(EncuestaSatisfaccion.objects.exists())

    def test_anonima_y_de_participante_se_registran(self):
        self.assertEqual(self.responder().status_code, 302)
        self.assertEqual(self.responder(participante_id=str(self.participante.pk)).status_code, 302)
        self.assertEqual(EncuestaSatisfaccion.objects.filter(participante__isnull=True).count(), 1)
        self.assertEqual(EncuestaSatisfaccion.objects.filter(participante=self.participante).count(), 1)
        self.assertEqual(self.client.get(f'{self.url}?docente={self.participante.pk}').status_code, 200)
