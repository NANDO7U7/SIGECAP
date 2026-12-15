"""Al importar el Excel del PIF, la consola debe poder abrir en el año de lo importado."""
import io

import openpyxl

from .services import excel_pif
from .tests_excel_pif import PLANTILLA_SINTETICA, ExcelPifBase


class ImportarAniosTests(ExcelPifBase):
    def test_respuesta_trae_los_anios_de_lo_importado(self):
        response = self.importar(PLANTILLA_SINTETICA.read_bytes(), nombre=PLANTILLA_SINTETICA.name)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['anios'], [2030])

    def test_ida_y_vuelta_trae_el_anio_del_evento(self):
        self.crear_capacitacion('Evento con año')
        response = self.importar(self.exportar().content)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['anios'], [2026])

    def test_archivo_sin_capacitaciones_explica_que_revisar(self):
        libro = openpyxl.Workbook()
        hoja = libro.active
        hoja.title = 'Registro'
        hoja.append(excel_pif.ENCABEZADOS_REGISTRO)
        salida = io.BytesIO()
        libro.save(salida)

        response = self.importar(salida.getvalue())

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('Registro', response.json()['message'])

    def test_consola_reabre_en_el_anio_importado(self):
        self.client.force_login(self.admin)
        consola = self.client.get('/capacitaciones/')
        self.assertContains(consola, 'searchParams.set("anio", anios[0])')
