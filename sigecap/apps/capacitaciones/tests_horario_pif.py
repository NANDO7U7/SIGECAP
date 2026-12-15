"""Horario en el PIF: la columna «Horario» del Excel y de la Consola PIF."""
import io
import json
from datetime import date, time

import openpyxl
from django.test import SimpleTestCase
from django.urls import reverse

from . import horario
from .models import Capacitacion
from .services import excel_pif
from .tests_excel_pif import ExcelPifBase, fila_registro, libro_registro


class InterpretarTextoPifTests(SimpleTestCase):
    def test_textos_con_horario(self):
        casos = {
            'Diaria, de 8:00 a 16:00, 8 horas por sesión': (time(8, 0), 'Diaria', 8),
            'Semanal 13:30 - 17:30': (time(13, 30), 'Semanal', 4),
            'semanal, 6:00 pm a 8:00 pm': (time(18, 0), 'Semanal', 2),
            'Diario desde las 07:00, 4 h por sesión': (time(7, 0), 'Diaria', 4),
            'Sesiones diarias a las 9:00': (time(9, 0), 'Diaria', 8),  # sin fin ni horas: hasta 8
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(horario.interpretar_texto_pif(texto, 20), esperado)

    def test_horas_por_sesion_no_pasan_de_las_totales(self):
        self.assertEqual(horario.interpretar_texto_pif('Diaria 8:00 a 16:00', 3), (time(8, 0), 'Diaria', 3))

    def test_textos_sin_horario_completo(self):
        for texto in ['08:00-10:00', 'Martes 6:00 pm a 7:30 pm', 'Diaria', 'Semanal de 8:30 a 10:00',
                      'Diaria 20:00 a 23:00, 6 horas por sesión', 'Semanal 9:00, 20 horas por sesión',
                      'Diaria 13:00 pm a 15:00', '', None]:
            with self.subTest(texto=texto):
                self.assertIsNone(horario.interpretar_texto_pif(texto, 20))

    def test_textos_que_el_horario_no_puede_guardar_no_se_interpretan(self):
        """Auditoría PR #9: «lunes y miércoles» acababa en una sesión cada siete días."""
        for texto in ['Semanal, lunes y miércoles de 8:00 a 12:00', 'Semanal los sábados 8:00 a 12:00',
                      'Diaria 8:00 a 10:00 y 14:00 a 16:00', 'Semanal, 2 veces por semana, 8:00 a 10:00',
                      'Semanal o diaria según el grupo, 8:00 a 10:00', 'Quincenal y semanal 9:00 a 11:00',
                      'Diaria en días alternos, 8:00 a 12:00']:
            with self.subTest(texto=texto):
                self.assertIsNone(horario.interpretar_texto_pif(texto, 20))

    def test_dias_abreviados_y_horas_que_se_contradicen_no_se_interpretan(self):
        """Auditoría de las correcciones: «lun. y mié.» y un rango distinto de las horas por sesión."""
        for texto in ['Semanal, lun. y mié., de 8:00 a 12:00', 'Semanal mie 8:00 a 12:00',
                      'Diaria, de 8:00 a 10:00, 4 horas por sesión', 'Diaria los lunes 8:00 a 12:00']:
            with self.subTest(texto=texto):
                self.assertIsNone(horario.interpretar_texto_pif(texto, 20, dia_inicio=0))

    def test_un_solo_dia_semanal_que_coincide_con_el_inicio_se_interpreta(self):
        """Auditoría de las correcciones: «Semanal los lunes» con inicio en lunes funcionaba antes."""
        lunes, martes = 0, 1
        for texto in ['Semanal los lunes de 8:00 a 12:00', 'Semanal, lun. 8:00 a 12:00']:
            with self.subTest(texto=texto):
                self.assertEqual(horario.interpretar_texto_pif(texto, 12, dia_inicio=lunes),
                                 (time(8, 0), 'Semanal', 4))
                self.assertIsNone(horario.interpretar_texto_pif(texto, 12, dia_inicio=martes))
                self.assertIsNone(horario.interpretar_texto_pif(texto, 12))  # sin fecha de inicio
        self.assertEqual(horario.interpretar_texto_pif('Diaria, de 8:00 a 12:00, 4 horas por sesión', 12),
                         (time(8, 0), 'Diaria', 4))  # rango y horas que coinciden

    def test_texto_que_se_exporta_se_vuelve_a_leer(self):
        for frecuencia, inicio, por_sesion, horas in [('Diaria', time(8, 0), 8, 20), ('Semanal', time(13, 30), 4, 6),
                                                      ('Semanal', time(9, 0), 8, 2)]:
            texto = horario.texto_pif(frecuencia, inicio, por_sesion, horas)
            with self.subTest(texto=texto):
                self.assertEqual(horario.interpretar_texto_pif(texto, horas),
                                 (inicio, frecuencia, min(por_sesion, horas)))
        self.assertEqual(horario.texto_pif('Diaria', time(8, 0), 8, 20), 'Diaria, de 8:00 a 16:00, 8 horas por sesión')


class ExcelHorarioTests(ExcelPifBase):
    def test_importa_el_horario_y_calcula_la_fecha_de_fin(self):
        fila = fila_registro('Excel con horario')
        fila[7] = '2026-03-05'  # jueves
        fila[8] = 'Diaria, de 8:00 a 12:00'
        fila[9] = 16
        fila[22] = 'Grupo A'
        response = self.importar(libro_registro([fila]))
        self.assertEqual(response.status_code, 200, response.content)
        cap = Capacitacion.objects.get(nombre='Excel con horario')
        self.assertEqual((cap.hora_inicio, cap.frecuencia, cap.horas_por_sesion), (time(8, 0), 'Diaria', 4))
        self.assertEqual(cap.fecha_fin, date(2026, 3, 10))  # jueves, viernes, lunes y martes
        self.assertEqual(cap.observaciones, 'Grupo A')

    def test_horario_sin_frecuencia_se_guarda_como_antes(self):
        fila = fila_registro('Excel horario libre')
        fila[8] = '08:00-10:00'
        fila[22] = 'Grupo B'
        self.assertEqual(self.importar(libro_registro([fila])).status_code, 200)
        cap = Capacitacion.objects.get(nombre='Excel horario libre')
        self.assertFalse(cap.tiene_horario)
        self.assertEqual(cap.fecha_fin, cap.fecha_inicio)
        self.assertEqual(cap.observaciones, 'Grupo B | Horario: 08:00-10:00')

    def test_un_horario_con_dias_concretos_se_conserva_entero(self):
        fila = fila_registro('Excel lunes y miércoles')
        fila[8] = 'Semanal, lunes y miércoles de 8:00 a 12:00'
        fila[22] = 'Grupo C'
        self.assertEqual(self.importar(libro_registro([fila])).status_code, 200)
        cap = Capacitacion.objects.get(nombre='Excel lunes y miércoles')
        self.assertFalse(cap.tiene_horario)
        self.assertEqual(cap.observaciones, 'Grupo C | Horario: Semanal, lunes y miércoles de 8:00 a 12:00')

    def test_semanal_los_lunes_con_inicio_en_lunes_calcula_la_fecha_de_fin(self):
        fila = fila_registro('Excel los lunes')
        fila[7] = '2026-03-02'  # lunes
        fila[8] = 'Semanal los lunes de 8:00 a 12:00'
        fila[9] = 12
        self.assertEqual(self.importar(libro_registro([fila])).status_code, 200)
        cap = Capacitacion.objects.get(nombre='Excel los lunes')
        self.assertEqual((cap.frecuencia, cap.horas_por_sesion, cap.fecha_fin), ('Semanal', 4, date(2026, 3, 16)))

    def test_exporta_el_horario_y_la_ida_y_vuelta_lo_conserva(self):
        cap = self.crear_capacitacion('Evento con horario', horas_duracion=20, fecha_inicio=date(2026, 3, 2),
                                      fecha_fin=date(2026, 3, 16), hora_inicio=time(8, 0),
                                      frecuencia='Semanal', horas_por_sesion=8)
        contenido = self.exportar().content
        hoja = openpyxl.load_workbook(io.BytesIO(contenido))['Registro']
        self.assertEqual(hoja.max_column, len(excel_pif.ENCABEZADOS_REGISTRO))  # mismas 24 columnas
        self.assertEqual(hoja.cell(row=2, column=9).value, 'Semanal, de 8:00 a 16:00, 8 horas por sesión')

        self.assertEqual(self.importar(contenido).status_code, 200)
        nueva = Capacitacion.objects.exclude(pk=cap.pk).get()
        self.assertEqual((nueva.hora_inicio, nueva.frecuencia, nueva.horas_por_sesion, nueva.fecha_fin),
                         (time(8, 0), 'Semanal', 8, date(2026, 3, 16)))

    def test_capacitacion_sin_horario_exporta_lo_de_siempre(self):
        self.crear_capacitacion('Evento antiguo', observaciones='Nota | Horario: 08:00-10:00')
        hoja = openpyxl.load_workbook(io.BytesIO(self.exportar().content))['Registro']
        self.assertEqual(hoja.cell(row=2, column=9).value, '08:00-10:00')
        self.assertEqual(hoja.cell(row=2, column=23).value, 'Nota')


class ConsolaHorarioTests(ExcelPifBase):
    def guardar(self, **extra):
        self.client.force_login(self.admin)
        payload = {'nombre_evento': 'Consola', 'area_pif': 'Especialidad', 'codigo_proyecto': 'IGA004',
                   'proveedor': 'No especificado', 'fecha_inicio': '2026-03-02', 'estado': 'Planificada',
                   'horas_totales': 12, **extra}
        return self.client.post(reverse('capacitaciones:guardar_pif'), json.dumps(payload),
                                content_type='application/json')

    def test_crear_y_editar_con_horario(self):
        respuesta = self.guardar(horario='Semanal, de 13:00 a 17:00', comentarios='Aula 3')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cap = Capacitacion.objects.get(nombre='Consola')
        self.assertEqual((cap.frecuencia, cap.horas_por_sesion, cap.fecha_fin), ('Semanal', 4, date(2026, 3, 16)))
        self.assertEqual(cap.observaciones, 'Aula 3')

        consola = self.client.get(reverse('capacitaciones:sistema_gestion'), {'anio': 'todos'})
        datos = json.loads(consola.context['capacitaciones_json'])
        self.assertEqual(datos[0]['horario'], 'Semanal, de 13:00 a 17:00, 4 horas por sesión')
        self.assertEqual(datos[0]['comentarios'], 'Aula 3')

        # Un texto sin frecuencia quita el horario y la fecha de fin vuelve a ser la de inicio.
        respuesta = self.guardar(id=str(cap.pk), horario='13:00-17:00', comentarios='Aula 3')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        cap.refresh_from_db()
        self.assertFalse(cap.tiene_horario)
        self.assertEqual(cap.fecha_fin, date(2026, 3, 2))
        self.assertEqual(cap.observaciones, 'Aula 3 | Horario: 13:00-17:00')
