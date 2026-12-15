"""django-axes limita los intentos de inicio de sesión (formulario y API de la consola PIF)."""
import json
import secrets
from datetime import timedelta
from ipaddress import ip_address

from axes.models import AccessAttempt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

IP_A, IP_B = '203.0.113.10', '203.0.113.20'


class LimiteIntentosLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = secrets.token_urlsafe(24)
        cls.user = get_user_model().objects.create_user('victima', password=cls.password)

    def login(self, password, ip=IP_A, **headers):
        return self.client.post(reverse('login'), {'username': self.user.username, 'password': password},
                                REMOTE_ADDR=ip, **headers)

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
        otro = get_user_model().objects.create_user('otra-cuenta', password=self.password)
        response = self.client.post(reverse('login'), {'username': otro.username, 'password': self.password},
                                    REMOTE_ADDR=IP_A)
        self.assertEqual(response.status_code, 302)
        self.client.post(reverse('logout'))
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
        password = secrets.token_urlsafe(24)
        with self.assertLogs('axes', level='WARNING') as captured:
            self.assertEqual(self.login(password).status_code, 200)
        intento = AccessAttempt.objects.get()
        self.assertNotIn(password, intento.post_data)
        self.assertNotIn(password, '\n'.join(captured.output))

    @override_settings(TRUSTED_PROXY_IPS=frozenset({ip_address('192.0.2.10')}))
    def test_axes_uses_verified_client_for_trusted_proxy(self):
        proxy = '192.0.2.10'
        forwarded = {'HTTP_X_FORWARDED_PROTO': 'https', 'HTTP_X_FORWARDED_FOR': IP_A}
        for expected in (200, 200, 200, 200, 429):
            self.assertEqual(self.login('incorrecta', proxy, **forwarded).status_code, expected)
        self.assertEqual(AccessAttempt.objects.get().ip_address, IP_A)
        self.assertEqual(self.login(self.password, proxy, **forwarded).status_code, 429)
        forwarded['HTTP_X_FORWARDED_FOR'] = IP_B
        self.assertEqual(self.login(self.password, proxy, **forwarded).status_code, 302)

    @override_settings(TRUSTED_PROXY_IPS=frozenset({ip_address('192.0.2.10')}))
    def test_changing_forwarded_ip_from_untrusted_peer_does_not_reset_axes(self):
        for attempt, expected in enumerate((200, 200, 200, 200, 429)):
            response = self.login('incorrecta', IP_A, HTTP_X_FORWARDED_FOR=f'198.51.100.{attempt + 1}')
            self.assertEqual(response.status_code, expected)
        self.assertEqual(AccessAttempt.objects.get().ip_address, IP_A)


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
