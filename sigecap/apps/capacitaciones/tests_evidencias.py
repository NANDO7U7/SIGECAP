import tempfile
from datetime import date
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, TipoModalidad

from .forms import MAX_EVIDENCIA_BYTES
from .models import Capacitacion, Evidencia


class EvidenciaUploadTests(TestCase):
    """Pruebas de validación de archivos en la carga de evidencias."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.user = user_model.objects.create_user('gestor_evidencias')
        cls.user.user_permissions.add(Permission.objects.get(codename='add_evidencia'))
        cls.course = Capacitacion.objects.create(
            codigo='EV-001',
            nombre='Curso de prueba de evidencias',
            area_formacion=AreaFormacion.objects.create(codigo='EV-AREA', nombre='Área Evidencias'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual'),
            fecha_inicio=date(2026, 5, 1),
            fecha_fin=date(2026, 5, 2),
        )
        cls.url = reverse('capacitaciones:cargar_evidencia', args=[cls.course.pk])

    def setUp(self):
        temp_media = tempfile.TemporaryDirectory()
        self.addCleanup(temp_media.cleanup)
        override = override_settings(MEDIA_ROOT=temp_media.name)
        override.enable()
        self.addCleanup(override.disable)
        self.media_root = Path(temp_media.name)
        self.client.force_login(self.user)

    def _subir(self, archivo=None, tipo='Lista de Asistencia'):
        data = {'tipo_evidencia': tipo, 'descripcion': 'Respaldo de prueba'}
        if archivo is not None:
            data['archivo'] = archivo
        return self.client.post(self.url, data)

    def test_archivo_valido_se_guarda_con_uuid_y_mime_verificado(self):
        casos = [
            (
                '../../acta firma.pdf',
                b'%PDF-1.4\n%contenido valido',
                'application/octet-stream',
                'application/pdf',
                r'^evidencias/\d{4}/\d{2}/[0-9a-f-]{36}\.pdf$',
                'acta firma.pdf',
            ),
            (
                'captura.png',
                b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR',
                'text/plain',
                'image/png',
                r'^evidencias/\d{4}/\d{2}/[0-9a-f-]{36}\.png$',
                'captura.png',
            ),
            (
                'foto.jpg',
                b'\xff\xd8\xff\xe0\x00\x10JFIF',
                'application/octet-stream',
                'image/jpeg',
                r'^evidencias/\d{4}/\d{2}/[0-9a-f-]{36}\.jpg$',
                'foto.jpg',
            ),
        ]
        for nombre, contenido, mime_cliente, mime_esperado, patron_ruta, nombre_limpio in casos:
            with self.subTest(nombre=nombre):
                archivo = SimpleUploadedFile(nombre, contenido, content_type=mime_cliente)
                response = self._subir(archivo)
                self.assertEqual(response.status_code, 302)
                ev = Evidencia.objects.order_by('-created_at').first()
                self.assertIsNotNone(ev)
                self.assertEqual(ev.mime_type, mime_esperado)
                self.assertEqual(ev.nombre_original, nombre_limpio)
                self.assertEqual(ev.tamano_bytes, len(contenido))
                self.assertRegex(ev.archivo.name, patron_ruta)
                guardado = self.media_root / ev.archivo.name
                self.assertTrue(guardado.is_file())
                self.assertEqual(guardado.read_bytes(), contenido)

    def test_extension_no_permitida_es_rechazada(self):
        for nombre, contenido in (
            ('script.html', b'<script>alert(1)</script>'),
            ('vector.svg', b'<svg onload="alert(1)"></svg>'),
            ('ejecutable.exe', b'MZ\x90\x00'),
        ):
            with self.subTest(nombre=nombre):
                archivo = SimpleUploadedFile(nombre, contenido, content_type='application/pdf')
                response = self._subir(archivo)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(Evidencia.objects.count(), 0)
                mensajes = [str(m) for m in get_messages(response.wsgi_request)]
                self.assertTrue(any('Extensión no permitida' in m for m in mensajes))

    def test_pdf_falso_sin_cabecera_pdf_es_rechazado(self):
        archivo = SimpleUploadedFile(
            'falso.pdf',
            b'<html><body>No es un PDF real</body></html>',
            content_type='application/pdf',
        )
        response = self._subir(archivo)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Evidencia.objects.count(), 0)
        mensajes = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertTrue(any('firma válida' in m for m in mensajes))

    def test_archivo_mayor_a_10mb_es_rechazado(self):
        contenido_excedido = b'%PDF-' + b'0' * MAX_EVIDENCIA_BYTES
        archivo = SimpleUploadedFile('grande.pdf', contenido_excedido, content_type='application/pdf')
        response = self._subir(archivo)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Evidencia.objects.count(), 0)
        mensajes = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertTrue(any('10 MB' in m for m in mensajes))

    def test_envio_sin_archivo_muestra_error_y_no_crea_registro(self):
        response = self._subir(archivo=None)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Evidencia.objects.count(), 0)
        mensajes = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertTrue(any('archivo' in m.lower() for m in mensajes))
