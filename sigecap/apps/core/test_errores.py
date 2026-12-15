"""Los errores nunca exponen detalles internos al usuario y siempre quedan en el log."""
import io
import json
from datetime import date
from unittest.mock import patch

import openpyxl
from django.contrib.auth.models import Permission, User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion
from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.costos.models import GastoCapacitacion

from .views import registrar_log

SECRETO = 'detalle-interno: tabla capacitaciones columna codigo SELECT *'
LOGGER_CAPACITACIONES = 'apps.capacitaciones.views'


def mensajes(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


class ImportarExcelErroresTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user('importador')
        cls.usuario.user_permissions.add(Permission.objects.get(codename='add_capacitacion'))

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('capacitaciones:importar_excel_pif')

    def subir(self, contenido=b'PK\x03\x04 contenido'):
        archivo = SimpleUploadedFile('plantilla.xlsx', contenido)
        return self.client.post(self.url, {'excel_file': archivo})

    @staticmethod
    def libro_valido():
        # Debe superar la validación del contenedor OOXML para llegar a openpyxl.load_workbook.
        salida = io.BytesIO()
        openpyxl.Workbook().save(salida)
        return salida.getvalue()

    def test_error_simulado_muestra_mensaje_generico_y_queda_en_el_log(self):
        contenido = self.libro_valido()
        with patch('openpyxl.load_workbook', side_effect=RuntimeError(SECRETO)), \
                self.assertLogs(LOGGER_CAPACITACIONES, level='ERROR') as log:
            response = self.subir(contenido)

        self.assertEqual(response.status_code, 500)
        cuerpo = response.json()
        self.assertEqual(cuerpo['status'], 'error')
        self.assertIn('El error quedó registrado', cuerpo['message'])
        self.assertNotIn(SECRETO, response.content.decode())
        # logger.exception: nivel ERROR, con la traza y el detalle real solo en el log.
        registro = log.records[0]
        self.assertEqual(registro.levelname, 'ERROR')
        self.assertIsNotNone(registro.exc_info)
        self.assertIs(registro.exc_info[0], RuntimeError)
        self.assertIn(SECRETO, '\n'.join(log.output))

    def test_archivo_que_no_es_excel_responde_400_con_mensaje_neutro(self):
        with self.assertLogs(LOGGER_CAPACITACIONES, level='WARNING') as log:
            response = self.subir(b'esto no es un zip')
        self.assertEqual(response.status_code, 400)
        self.assertIn('plantilla PIF', response.json()['message'])
        self.assertEqual(log.records[0].levelname, 'WARNING')


class FormulariosErroresTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('admin_errores')
        cls.area = AreaFormacion.objects.create(codigo='A-ERR', nombre='Área Errores')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual')

    def setUp(self):
        self.client.force_login(self.admin)

    def datos_capacitacion(self, **extra):
        return {
            'codigo': 'CAP-ERR-1', 'nombre': 'Curso', 'area_formacion': self.area.pk,
            'tipo_modalidad': self.modalidad.pk, 'horas_duracion': '8',
            'fecha_inicio': '2026-03-02', 'fecha_fin': '2026-03-03', **extra,
        }

    def test_integridad_al_crear_muestra_mensaje_neutro_y_registra_aviso(self):
        with patch.object(Capacitacion.objects, 'create', side_effect=IntegrityError(SECRETO)), \
                self.assertLogs(LOGGER_CAPACITACIONES, level='WARNING') as log:
            response = self.client.post(reverse('capacitaciones:crear'), self.datos_capacitacion())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mensajes(response), ['Revise los datos ingresados: hay valores no válidos o duplicados.'])
        self.assertNotContains(response, SECRETO)
        self.assertIn(SECRETO, '\n'.join(log.output))

    def test_horas_no_numericas_dan_mensaje_de_validacion(self):
        response = self.client.post(reverse('capacitaciones:crear'), self.datos_capacitacion(horas_duracion='abc'))
        self.assertEqual(mensajes(response), ['Las horas y el cupo deben ser números enteros.'])
        self.assertFalse(Capacitacion.objects.exists())

    def test_error_inesperado_se_propaga_como_500_y_django_lo_registra(self):
        self.client.raise_request_exception = False
        with patch.object(Capacitacion.objects, 'create', side_effect=RuntimeError(SECRETO)), \
                self.assertLogs('django.request', level='ERROR') as log:
            response = self.client.post(reverse('capacitaciones:crear'), self.datos_capacitacion())

        self.assertEqual(response.status_code, 500)
        self.assertNotIn(SECRETO, response.content.decode())
        self.assertIsNotNone(log.records[0].exc_info)

    def test_encuesta_con_calificacion_no_numerica_no_produce_500(self):
        cap = Capacitacion.objects.create(
            codigo='CAP-ENC', nombre='Curso', area_formacion=self.area, tipo_modalidad=self.modalidad,
            fecha_inicio=date(2026, 3, 2), fecha_fin=date(2026, 3, 3),
        )
        response = self.client.post(reverse('capacitaciones:encuesta', args=[cap.pk]), {'claridad_facilitador': 'x'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mensajes(response), ['Las calificaciones deben ser números enteros.'])

    def test_contrasena_debil_muestra_mensajes_de_validacion_sin_repr(self):
        response = self.client.post(
            reverse('core:usuario_crud', args=['crear']), {'username': 'nuevo', 'password': '123', 'rol': 'CONSULTA'},
        )
        [mensaje] = mensajes(response)
        self.assertNotIn("['", mensaje)
        self.assertFalse(User.objects.filter(username='nuevo').exists())

    def test_catalogo_duplicado_muestra_mensaje_neutro(self):
        with self.assertLogs('apps.core.views', level='WARNING'):
            response = self.client.post(
                reverse('core:catalogo_crud', args=['area', 'crear']), {'codigo': 'A-ERR', 'nombre': 'Otra'},
            )
        self.assertIn('ya existe', mensajes(response)[0])
        self.assertNotIn('UNIQUE', mensajes(response)[0])


class GuardarPifMontosTests(TestCase):
    # Tarea 8b, decisión D1: antes este caso fijaba el contrato «NaN, Infinity y texto se tratan
    # como cero» (200). Fernando aprobó rechazarlos con 400 sin modificar nada; la prueba se
    # conserva con el contrato nuevo y además comprueba que no se crea la capacitación.
    def test_montos_nan_infinito_y_texto_se_rechazan_sin_cambios(self):
        admin = User.objects.create_superuser('admin_pif')
        AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        Proyecto.objects.create(codigo='IGA004', nombre='Proyecto', presupuesto_asignado=100)
        Proveedor.objects.create(nombre='Proveedor UGB')
        self.client.force_login(admin)
        payload = {
            'nombre_evento': 'Evento', 'area_pif': 'Especialidad', 'codigo_proyecto': 'IGA004',
            'proveedor': 'Proveedor UGB', 'fecha_inicio': '2026-03-02',
            'costo_publicado': 'NaN', 'inv_honorarios': 'Infinity', 'inv_materiales': 'abc',
            'viaticos_alimentacion': 0, 'gastos_transporte': 0, 'gastos_alojamiento': 0,
            'asistentes': 'no es json',
        }
        response = self.client.post(
            reverse('capacitaciones:guardar_pif'), json.dumps(payload), content_type='application/json',
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertNotIn('Traceback', response.content.decode())
        self.assertFalse(GastoCapacitacion.objects.exists())
        self.assertFalse(Capacitacion.objects.filter(nombre='Evento').exists())


class RegistrarLogTests(TestCase):
    def test_fallo_de_bitacora_no_interrumpe_y_queda_registrado(self):
        request = RequestFactory().post('/')
        request.user = User.objects.create_user('auditor')
        with patch('apps.core.views.AuditLog.objects.create', side_effect=DatabaseError(SECRETO)), \
                self.assertLogs('apps.core.views', level='ERROR') as log:
            registrar_log(request, 'DELETE', 'capacitaciones', 'abc')
        self.assertIsNotNone(log.records[0].exc_info)
        self.assertIn(SECRETO, '\n'.join(log.output))
