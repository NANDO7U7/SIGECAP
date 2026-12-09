"""django-axes limita los intentos de inicio de sesión (formulario y API de la consola PIF)."""
import json
import secrets
from datetime import timedelta

from axes.models import AccessAttempt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

IP_A, IP_B = '203.0.113.10', '203.0.113.20'


class LimiteIntentosLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = secrets.token_urlsafe(24)
        cls.user = get_user_model().objects.create_user('victima', password=cls.password)

    def login(self, password, ip=IP_A):
        return self.client.post(reverse('login'), {'username': self.user.username, 'password': password},
                                REMOTE_ADDR=ip)

    def fallar(self, veces, ip=IP_A):
        """Los fallos 1-4 devuelven el formulario con error; el 5.º ya responde 429 (bloqueo)."""
        for _ in range(veces):
            response = self.login('incorrecta', ip)
        return response

    def test_configuracion(self):
        self.assertEqual(settings.AXES_FAILURE_LIMIT, 5)
        self.assertEqual(settings.AXES_COOLOFF_TIME, timedelta(minutes=15))
        self.assertEqual(settings.AUTHENTICATION_BACKENDS[0], 'axes.backends.AxesStandaloneBackend')

    def test_bloquea_tras_cinco_fallos_aunque_la_contrasena_sea_correcta(self):
        self.assertEqual(self.fallar(4).status_code, 200)
        self.assertEqual(self.fallar(1).status_code, 429)  # el quinto fallo activa el bloqueo
        response = self.login(self.password)
        self.assertEqual(response.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_el_bloqueo_es_por_usuario_e_ip(self):
        self.assertEqual(self.fallar(5, IP_A).status_code, 429)
        self.assertEqual(self.login(self.password, IP_A).status_code, 429)
        # La misma cuenta desde otra IP sigue pudiendo entrar: no hay bloqueo de cuentas ajenas.
        self.assertEqual(self.login(self.password, IP_B).status_code, 302)

    def test_un_acceso_correcto_reinicia_el_contador(self):
        self.assertEqual(self.fallar(4).status_code, 200)
        self.assertEqual(self.login(self.password).status_code, 302)
        self.client.post(reverse('logout'))
        self.assertEqual(self.fallar(4).status_code, 200)  # sin el reinicio, aquí habría bloqueo
        self.assertEqual(self.login(self.password).status_code, 302)

    def test_el_bloqueo_expira_tras_el_enfriamiento(self):
        self.assertEqual(self.fallar(5).status_code, 429)
        self.assertEqual(self.login(self.password).status_code, 429)
        AccessAttempt.objects.update(attempt_time=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self.login(self.password).status_code, 302)

    def test_no_guarda_la_contrasena_en_el_registro_de_intentos(self):
        self.fallar(1)
        intento = AccessAttempt.objects.get()
        self.assertNotIn('incorrecta', intento.post_data)


class LimiteIntentosApiLoginTests(TestCase):
    """auth_login_api (cambio de cuenta desde la consola PIF) también queda limitada."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.operador = User.objects.create_user('operador')
        cls.password = secrets.token_urlsafe(24)
        cls.objetivo = User.objects.create_user('objetivo', password=cls.password)

    def api_login(self, password):
        return self.client.post(
            reverse('capacitaciones:auth_login'),
            json.dumps({'username': self.objetivo.username, 'password': password}),
            content_type='application/json', REMOTE_ADDR=IP_A,
        )

    def test_bloquea_la_api_tras_cinco_fallos(self):
        self.client.force_login(self.operador)
        for _ in range(4):
            self.assertEqual(self.api_login('incorrecta').status_code, 401)
        self.assertEqual(self.api_login('incorrecta').status_code, 429)
        response = self.api_login(self.password)
        self.assertEqual(response.status_code, 429)
        self.assertNotEqual(self.client.session.get('_auth_user_id'), str(self.objetivo.pk))
