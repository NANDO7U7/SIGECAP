"""La constancia PDF trata todo dato de la base como texto literal, nunca como marcado."""
import base64
import re
import zlib
from datetime import date

from django.contrib.auth.models import Permission, User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion, Participacion
from apps.catalogos.models import AreaFormacion, Facultad, TipoModalidad

from .models import Persona
from .views import nombre_archivo_seguro, texto_pdf

HOSTIL = '<b>X</b> & <script>'


def contenido_pdf(data):
    """Decodifica los streams de ReportLab (ASCII85 + FlateDecode) y los concatena."""
    partes = []
    for stream in re.findall(rb'stream\r?\n(.*?)endstream', data, re.S):
        try:
            crudo = base64.a85decode(stream.strip().removesuffix(b'~>'))
            partes.append(zlib.decompress(crudo))
        except (ValueError, zlib.error):
            partes.append(stream)
    return b'\n'.join(partes).decode('latin-1')


def texto_visible_pdf(data):
    """Reconstruye el texto visible: ReportLab parte cada línea en varios fragmentos `(..) Tj`."""
    lineas = []
    for literal, salto in re.findall(r'\(((?:\\.|[^\\)])*)\)\s*Tj|(T\*|ET)', contenido_pdf(data)):
        if salto:
            lineas.append('\n')
            continue
        literal = re.sub(r'\\([0-7]{1,3})', lambda m: chr(int(m.group(1), 8)), literal)
        lineas.append(re.sub(r'\\(.)', r'\1', literal))
    return ''.join(lineas)


class TextoPdfTests(SimpleTestCase):
    def test_escapa_metacaracteres_del_marcado(self):
        self.assertEqual(texto_pdf(HOSTIL), '&lt;b&gt;X&lt;/b&gt; &amp; &lt;script&gt;')

    def test_convierte_valores_no_textuales(self):
        self.assertEqual(texto_pdf(None), 'None')
        self.assertEqual(texto_pdf(8), '8')

    def test_nombre_de_archivo_sin_comillas_ni_saltos(self):
        self.assertEqual(nombre_archivo_seguro('Pérez "x"\r\nY'), 'Pérez_x_Y')
        self.assertEqual(nombre_archivo_seguro('"<>"'), 'docente')


class ConstanciaPdfEscapeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        facultad = Facultad.objects.create(codigo='FHOS', nombre=f'Facultad {HOSTIL}')
        area = AreaFormacion.objects.create(codigo='A-HOS', nombre=f'Área {HOSTIL}')
        modalidad = TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual')
        cls.persona = Persona.objects.create(
            codigo_empleado='EMP-<1>&', documento_identidad='DNI-<2>&',
            nombres=HOSTIL, apellidos='Prueba "con" comillas', facultad=facultad,
        )
        capacitacion = Capacitacion.objects.create(
            codigo='CAP-<b>', nombre=HOSTIL, area_formacion=area, tipo_modalidad=modalidad,
            fecha_inicio=date(2026, 3, 2), fecha_fin=date(2026, 3, 3), horas_duracion=8,
        )
        part = Participacion.objects.create(capacitacion=capacitacion, persona=cls.persona)
        # Acreditación histórica (datos migrados): save() no permite nacer ya acreditada.
        Participacion.objects.filter(pk=part.pk).update(
            estado_asistencia='Aprobó', estado_revision=None, horas_acreditadas=8,
        )
        cls.usuario = User.objects.create_user('lector_constancias')
        cls.usuario.user_permissions.add(Permission.objects.get(codename='view_persona'),
                                         Permission.objects.get(codename='view_participacion'))

    def test_pdf_se_genera_y_muestra_los_datos_literalmente(self):
        self.client.force_login(self.usuario)
        response = self.client.get(reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        data = b''.join(response.streaming_content) if response.streaming else response.content
        self.assertTrue(data.startswith(b'%PDF'))

        texto = texto_visible_pdf(data)
        # El nombre de la persona va en mayúsculas en el cuerpo; el del curso, tal cual en la tabla.
        for token in ('<B>X</B>', '<SCRIPT>', '<b>X</b>', '<script>', 'CAP-<b>', 'EMP-<1>&', 'DNI-<2>&'):
            with self.subTest(token=token):
                self.assertIn(token, texto)
        # Las entidades se decodifican: no deben aparecer escapadas dos veces.
        self.assertNotIn('&amp;', texto)
        self.assertNotIn('&lt;', texto)

    def test_cabecera_de_descarga_no_se_puede_romper(self):
        self.client.force_login(self.usuario)
        response = self.client.get(reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]))
        disposition = response['Content-Disposition']
        self.assertEqual(disposition.count('"'), 2)
        self.assertIn('Prueba_con_comillas.pdf', disposition)
