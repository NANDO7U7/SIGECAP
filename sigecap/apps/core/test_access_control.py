from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from apps.capacitaciones.models import Capacitacion, Participacion
from apps.catalogos.models import AreaFormacion, TipoModalidad
from apps.personas.models import Persona


class SensitiveRouteAccessControlTests(TestCase):
    """Pruebas de control de acceso y reglas QR en vistas sensibles."""

    @classmethod
    def setUpTestData(cls):
        cls.area = AreaFormacion.objects.create(codigo='AC-AREA', nombre='Área Control')
        cls.modalidad = TipoModalidad.objects.create(tipo='Curso', modalidad='Virtual')
        cls.capacitacion = Capacitacion.objects.create(
            codigo='AC-001',
            nombre='Capacitación Control de Acceso',
            area_formacion=cls.area,
            tipo_modalidad=cls.modalidad,
            fecha_inicio=date(2026, 6, 1),
            fecha_fin=date(2026, 6, 2),
            asistencia_qr_habilitada=True,
        )
        cls.persona = Persona.objects.create(
            codigo_empleado='DOC-9001',
            documento_identidad='0801-1990-00901',
            nombres='Ana',
            apellidos='Martínez',
            email_institucional='ana.martinez@ugb.edu.sv',
        )
        cls.otro_docente = Persona.objects.create(
            codigo_empleado='DOC-9002',
            documento_identidad='0801-1991-00902',
            nombres='Carlos',
            apellidos='López',
            email_institucional='carlos.lopez@ugb.edu.sv',
        )

    def _crear_usuario(self, username, *perm_strings):
        user = get_user_model().objects.create_user(username)
        for perm_str in perm_strings:
            app_label, codename = perm_str.split('.')
            user.user_permissions.add(
                Permission.objects.get(
                    content_type__app_label=app_label,
                    codename=codename,
                )
            )
        return user

    def _rutas_protegidas(self):
        return [
            (
                reverse('capacitaciones:exportar_excel_pif'),
                'capacitaciones.view_capacitacion',
            ),
            (
                reverse('capacitaciones:asistencia_qr', args=[self.capacitacion.pk]),
                'capacitaciones.add_participacion',
            ),
            (
                reverse('capacitaciones:encuesta', args=[self.capacitacion.pk]),
                'capacitaciones.add_encuestasatisfaccion',
            ),
            (reverse('personas:lista'), 'personas.view_persona'),
            (reverse('personas:portal_docente'), 'personas.view_persona'),
            (
                reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]),
                'personas.view_persona',
            ),
            (reverse('personas:ficha', args=[self.persona.pk]), 'personas.view_persona'),
            (
                reverse('personas:matriz_docente'),
                'personas.view_matriculamatrizdocente',
            ),
            (reverse('costos:dashboard'), 'costos.view_gastocapacitacion'),
        ]

    def test_rutas_sensibles_devuelven_403_sin_permisos(self):
        usuario_basico = self._crear_usuario('sin_permisos')
        self.client.force_login(usuario_basico)

        for url, _permiso in self._rutas_protegidas():
            with self.subTest(method='GET', url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

        for name in ('capacitaciones:asistencia_qr', 'capacitaciones:encuesta'):
            url = reverse(name, args=[self.capacitacion.pk])
            with self.subTest(method='POST', url=url):
                response = self.client.post(url, {'identificador': self.persona.codigo_empleado})
                self.assertEqual(response.status_code, 403)

    def test_rutas_sensibles_permiten_acceso_con_permiso_especifico(self):
        for idx, (url, permiso) in enumerate(self._rutas_protegidas()):
            with self.subTest(url=url, permiso=permiso):
                usuario = self._crear_usuario(f'autorizado_{idx}', permiso)
                self.client.force_login(usuario)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)

    def test_asistencia_qr_oculta_select_sin_permiso_de_personas(self):
        usuario_qr = self._crear_usuario('solo_qr', 'capacitaciones.add_participacion')
        url = reverse('capacitaciones:asistencia_qr', args=[self.capacitacion.pk])
        self.client.force_login(usuario_qr)

        get_resp = self.client.get(url)
        self.assertEqual(get_resp.status_code, 200)
        self.assertNotContains(get_resp, '<select')
        self.assertNotContains(get_resp, self.otro_docente.codigo_empleado)

        post_resp = self.client.post(url, {'identificador': self.persona.codigo_empleado})
        self.assertEqual(post_resp.status_code, 200)
        self.assertTrue(
            Participacion.objects.filter(
                capacitacion=self.capacitacion,
                persona=self.persona,
                estado_asistencia='Asistió',
            ).exists()
        )

    def test_asistencia_qr_muestra_select_con_permiso_de_personas(self):
        usuario_completo = self._crear_usuario(
            'qr_con_padron',
            'capacitaciones.add_participacion',
            'personas.view_persona',
        )
        url = reverse('capacitaciones:asistencia_qr', args=[self.capacitacion.pk])
        self.client.force_login(usuario_completo)

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<select')
        self.assertContains(response, self.otro_docente.codigo_empleado)

    def test_asistencia_qr_deshabilitada_rechaza_registro(self):
        self.capacitacion.asistencia_qr_habilitada = False
        self.capacitacion.save(update_fields=['asistencia_qr_habilitada'])

        usuario_qr = self._crear_usuario('qr_deshabilitado', 'capacitaciones.add_participacion')
        url = reverse('capacitaciones:asistencia_qr', args=[self.capacitacion.pk])
        self.client.force_login(usuario_qr)

        get_resp = self.client.get(url)
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'deshabilitado')
        self.assertNotContains(get_resp, '<form method="POST"')

        post_resp = self.client.post(url, {'identificador': self.persona.codigo_empleado})
        self.assertEqual(post_resp.status_code, 403)
        self.assertContains(post_resp, 'deshabilitado', status_code=403)
        self.assertFalse(
            Participacion.objects.filter(
                capacitacion=self.capacitacion,
                persona=self.persona,
            ).exists()
        )
