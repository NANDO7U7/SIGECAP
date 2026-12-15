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
                reverse('capacitaciones:encuesta', args=[self.capacitacion.pk]),
                'capacitaciones.add_encuestasatisfaccion',
            ),
            (reverse('personas:lista'), 'personas.view_persona'),
            (reverse('personas:portal_docente'), 'personas.view_persona'),
            (
                # La constancia lista sus capacitaciones: pide también ver participaciones.
                reverse('personas:descargar_constancia_pdf', args=[self.persona.pk]),
                ('personas.view_persona', 'capacitaciones.view_participacion'),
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

        url = reverse('capacitaciones:encuesta', args=[self.capacitacion.pk])
        with self.subTest(method='POST', url=url):
            self.assertEqual(self.client.post(url, {}).status_code, 403)

    def test_rutas_sensibles_permiten_acceso_con_permiso_especifico(self):
        for idx, (url, permiso) in enumerate(self._rutas_protegidas()):
            with self.subTest(url=url, permiso=permiso):
                permisos = (permiso,) if isinstance(permiso, str) else permiso
                usuario = self._crear_usuario(f'autorizado_{idx}', *permisos)
                self.client.force_login(usuario)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Participacion.objects.filter(
                capacitacion=self.capacitacion,
                persona=self.persona,
            ).exists()
        )


class AsistenciaQrEliminadaTests(TestCase):
    def test_ya_no_existen_las_paginas_de_asistencia_por_qr(self):
        from django.urls import NoReverseMatch
        for nombre in ('capacitaciones:qr_asistencia', 'capacitaciones:asistencia_qr'):
            with self.subTest(nombre=nombre), self.assertRaises(NoReverseMatch):
                reverse(nombre, args=['00000000-0000-0000-0000-000000000000'])
        self.client.force_login(get_user_model().objects.create_superuser('sin_qr'))
        for ruta in ('qr-asistencia', 'asistencia-qr'):
            with self.subTest(ruta=ruta):
                url = f'/capacitaciones/00000000-0000-0000-0000-000000000000/{ruta}/'
                self.assertEqual(self.client.get(url).status_code, 404)
