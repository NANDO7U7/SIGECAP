"""Seguridad y compatibilidad del Excel PIF (services/excel_pif.py)."""
import io
from datetime import date
from decimal import Decimal

import openpyxl
from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, Proveedor, Proyecto, TipoModalidad
from apps.costos.models import GastoCapacitacion
from apps.personas.models import Persona

from .models import Capacitacion, Participacion
from .services import excel_pif

PLANTILLA_SINTETICA = settings.BASE_DIR.parent / 'docs' / 'plantillas' / 'plantilla_formaciones_sintetica.xlsx'
CONTENT_TYPE_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def permisos(*codenames):
    return [Permission.objects.get(content_type__app_label=app, codename=codename)
            for app, codename in (c.split('.') for c in codenames)]


def libro_a_bytes(libro):
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


def libro_registro(filas):
    """Libro mínimo con la hoja «Registro»: encabezado oficial + filas de 24 columnas."""
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = 'Registro'
    hoja.append(excel_pif.ENCABEZADOS_REGISTRO)
    for fila in filas:
        hoja.append(fila)
    return libro_a_bytes(libro)


def fila_registro(nombre='Evento Excel', **montos):
    fila = [''] * len(excel_pif.ENCABEZADOS_REGISTRO)
    fila[0] = 'Taller'
    fila[1] = 'No especificado'
    fila[4] = 'Virtual'
    fila[5] = nombre
    fila[7] = '2026-03-15'
    fila[9] = 8
    fila[13] = 'IGA004'
    fila[14] = 'Especialidad'
    for columna, valor in montos.items():
        fila[int(columna.removeprefix('col'))] = valor
    return fila


class ExcelPifBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Catálogos existentes: la importación no necesita crear ninguno.
        cls.modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.area = AreaFormacion.objects.create(codigo='PIF-ESP', nombre='Especialidad')
        cls.proyecto = Proyecto.objects.create(codigo='IGA004', nombre='Proyecto IGA004',
                                               presupuesto_asignado=Decimal('2000.00'))
        cls.proveedor = Proveedor.objects.create(nombre='No especificado')
        cls.admin = User.objects.create_superuser('admin_excel')
        cls.importador = User.objects.create_user('importador_excel')
        cls.importador.user_permissions.add(*permisos('capacitaciones.add_capacitacion'))
        cls.lector = User.objects.create_user('lector_excel')
        cls.lector.user_permissions.add(*permisos('capacitaciones.view_capacitacion'))

    def importar(self, contenido, nombre='plantilla.xlsx', usuario=None):
        self.client.force_login(usuario or self.admin)
        archivo = SimpleUploadedFile(nombre, contenido, content_type=CONTENT_TYPE_XLSX)
        return self.client.post(reverse('capacitaciones:importar_excel_pif'), {'excel_file': archivo})

    def exportar(self, usuario=None):
        self.client.force_login(usuario or self.admin)
        response = self.client.get(reverse('capacitaciones:exportar_excel_pif'))
        self.assertEqual(response.status_code, 200)
        return response

    def crear_capacitacion(self, nombre='Capacitación base', **extra):
        datos = dict(
            codigo=f'CAP-T-{Capacitacion.objects.count() + 1:03d}', nombre=nombre,
            tipo_modalidad=self.modalidad, area_formacion=self.area, proyecto=self.proyecto,
            proveedor=self.proveedor, horas_duracion=12, fecha_inicio=date(2026, 3, 15),
            fecha_fin=date(2026, 3, 15), estado='Finalizada',
        )
        datos.update(extra)
        return Capacitacion.objects.create(**datos)


class CompatibilidadExcelPifTests(ExcelPifBase):
    def test_ida_y_vuelta_exportar_e_importar_sin_errores(self):
        cap = self.crear_capacitacion('Evento ida y vuelta')
        persona = Persona.objects.create(nombres='Ana', apellidos='Ruiz', codigo_empleado='EMP-RT-1',
                                         cargo_actual='Docente')
        Participacion.objects.create(capacitacion=cap, persona=persona)
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Materiales y Didácticos',
                                         monto_planificado=Decimal('45.50'),
                                         monto_ejecutado=Decimal('45.50'), estado='Ejecutado')

        exportado = self.exportar().content
        response = self.importar(exportado)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['imported_count'], 1)
        nueva = Capacitacion.objects.exclude(pk=cap.pk).get()
        self.assertEqual(nueva.nombre, 'Evento ida y vuelta')
        self.assertEqual(nueva.horas_duracion, 12)
        self.assertEqual(str(nueva.fecha_inicio), '2026-03-15')
        self.assertTrue(nueva.participaciones.filter(persona__nombres='Ana').exists())
        self.assertEqual(nueva.gastos.get(rubro='Materiales y Didácticos').monto_ejecutado, Decimal('45.50'))

    def test_plantilla_sintetica_se_importa(self):
        response = self.importar(PLANTILLA_SINTETICA.read_bytes(), nombre=PLANTILLA_SINTETICA.name)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertGreater(response.json()['imported_count'], 0)
        self.assertEqual(Capacitacion.objects.count(), response.json()['imported_count'])

    def test_exportar_sin_permiso_de_montos_conserva_las_7_columnas_vacias(self):
        cap = self.crear_capacitacion('Evento con gasto')
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Inscripción / Honorarios',
                                         monto_planificado=Decimal('300'), monto_ejecutado=Decimal('300'),
                                         estado='Ejecutado')

        hoja = openpyxl.load_workbook(io.BytesIO(self.exportar(self.lector).content))['Registro']

        encabezado = [celda.value for celda in hoja[1]]
        self.assertEqual(encabezado, excel_pif.ENCABEZADOS_REGISTRO)
        self.assertEqual(len(encabezado), 24)
        self.assertTrue(encabezado[15].startswith('COSTO PUBLICADO'))
        self.assertEqual(encabezado[21], 'TOTAL (USD)')
        self.assertEqual(encabezado[22], 'Comentarios/Observaciones')
        fila = [celda.value for celda in hoja[2]]
        self.assertEqual(fila[5], 'Evento con gasto')
        self.assertEqual(fila[15:22], [None] * 7)
        self.assertEqual(fila[23], 'Finalizada')

    def test_exportar_con_permiso_de_montos_los_escribe_en_su_columna(self):
        cap = self.crear_capacitacion('Evento con gasto')
        GastoCapacitacion.objects.create(capacitacion=cap, rubro='Inscripción / Honorarios',
                                         monto_planificado=Decimal('300'), monto_ejecutado=Decimal('300'),
                                         estado='Ejecutado')

        hoja = openpyxl.load_workbook(io.BytesIO(self.exportar().content))['Registro']

        fila = [celda.value for celda in hoja[2]]
        self.assertEqual(fila[16], 300)   # honorarios
        self.assertEqual(fila[21], 300)   # total

    def test_importar_montos_sin_permiso_de_costos_se_deniega_y_revierte(self):
        response = self.importar(libro_registro([fila_registro(col16=150)]), usuario=self.importador)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Capacitacion.objects.exists())
