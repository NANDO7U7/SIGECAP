"""Evidencias: solo Administración y Coordinación las suben; la descarga pide sesión y permiso."""
import tempfile
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.catalogos.models import AreaFormacion, TipoModalidad

from .models import Capacitacion, Evidencia

ROLES = ('Administrador', 'Coordinador de capacitación', 'Consulta', 'Consulta financiera')
PDF = b'%PDF-1.4\n%prueba de descarga'


class EvidenciasSegurasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for indice, rol in enumerate(ROLES):
            usuario = get_user_model().objects.create_user(f'ev_rol_{indice}')
            usuario.groups.add(Group.objects.get(name=rol))
            cls.usuarios[rol] = usuario
        cls.curso = Capacitacion.objects.create(
            codigo='EVS-001', nombre='Curso con evidencias',
            area_formacion=AreaFormacion.objects.create(codigo='EVS-A', nombre='Área EVS'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual'),
            fecha_inicio=date(2026, 5, 1), fecha_fin=date(2026, 5, 2),
        )

    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ajuste = override_settings(MEDIA_ROOT=carpeta.name, EVIDENCIAS_X_ACCEL='')
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def evidencia(self):
        ev = Evidencia(capacitacion=self.curso, tipo_evidencia='Otro', nombre_original='acta "final".pdf',
                       tamano_bytes=len(PDF), mime_type='application/pdf')
        ev.archivo.save('acta.pdf', ContentFile(PDF), save=False)
        ev.save()
        return ev

    def url(self, ev):
        return reverse('capacitaciones:descargar_evidencia', args=[self.curso.pk, ev.pk])

    def test_solo_administracion_y_coordinacion_suben_evidencias(self):
        url = reverse('capacitaciones:cargar_evidencia', args=[self.curso.pk])
        pueden = {'Administrador', 'Coordinador de capacitación'}
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.client.force_login(usuario)
                respuesta = self.client.post(url, {
                    'tipo_evidencia': 'Otro', 'descripcion': rol,
                    'archivo': SimpleUploadedFile('a.pdf', PDF, content_type='application/pdf'),
                })
                self.assertEqual(respuesta.status_code, 302 if rol in pueden else 403)
                self.assertEqual(Evidencia.objects.filter(descripcion=rol).exists(), rol in pueden)

    def test_descarga_pide_sesion_y_permiso(self):
        ev = self.evidencia()
        respuesta = self.client.get(self.url(ev))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('/login/', respuesta['Location'])
        ven = {'Administrador', 'Coordinador de capacitación', 'Consulta'}
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.client.force_login(usuario)
                respuesta = self.client.get(self.url(ev))
                self.assertEqual(respuesta.status_code, 200 if rol in ven else 403)
                if rol in ven:
                    self.assertEqual(b''.join(respuesta.streaming_content), PDF)
                    self.assertEqual(respuesta['Content-Type'], 'application/pdf')
                    self.assertTrue(respuesta['Content-Disposition'].startswith('attachment'))
                    self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')

    def test_evidencia_de_otra_capacitacion_no_se_descarga(self):
        ev = self.evidencia()
        otra = Capacitacion.objects.create(
            codigo='EVS-002', nombre='Otra', area_formacion=self.curso.area_formacion,
            tipo_modalidad=self.curso.tipo_modalidad, fecha_inicio=date(2026, 5, 1), fecha_fin=date(2026, 5, 2))
        self.client.force_login(self.usuarios['Administrador'])
        url = reverse('capacitaciones:descargar_evidencia', args=[otra.pk, ev.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(self.url(ev)).status_code, 405)

    def test_en_produccion_nginx_entrega_el_archivo(self):
        ev = self.evidencia()
        self.client.force_login(self.usuarios['Administrador'])
        with self.settings(EVIDENCIAS_X_ACCEL='/evidencias-protegidas/'):
            respuesta = self.client.get(self.url(ev))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['X-Accel-Redirect'], '/evidencias-protegidas/' + ev.archivo.name)
        self.assertEqual(respuesta.content, b'')

    def test_la_ficha_enlaza_la_descarga_y_media_no_se_publica(self):
        ev = self.evidencia()
        self.client.force_login(self.usuarios['Administrador'])
        ficha = self.client.get(reverse('capacitaciones:detalle', args=[self.curso.pk]))
        self.assertContains(ficha, f'href="{self.url(ev)}"')
        self.assertNotContains(ficha, '/media/')
        self.assertEqual(self.client.get('/media/' + ev.archivo.name).status_code, 404)


class SinAsistenciaQrEnAdminTests(TestCase):
    """Auditoría PR #9: Django Admin seguía ofreciendo «Registro de Asistencia por QR Habilitado»."""

    def test_el_formulario_de_capacitacion_ya_no_ofrece_el_qr(self):
        admin = get_user_model().objects.create_superuser('admin_sin_qr')
        curso = Capacitacion.objects.create(
            codigo='QR-001', nombre='Curso sin QR',
            area_formacion=AreaFormacion.objects.create(codigo='QR-A', nombre='Área QR'),
            tipo_modalidad=TipoModalidad.objects.create(tipo='Taller', modalidad='Virtual QR'),
            fecha_inicio=date(2026, 5, 1), fecha_fin=date(2026, 5, 2),
        )
        self.client.force_login(admin)
        for url in (reverse('admin:capacitaciones_capacitacion_add'),
                    reverse('admin:capacitaciones_capacitacion_change', args=[curso.pk])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, 'asistencia_qr_habilitada')
                self.assertContains(response, 'name="nombre"')
