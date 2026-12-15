from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class MaquetaTests(TestCase):
    def test_pide_iniciar_sesion(self):
        response = self.client.get(reverse('maqueta'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_muestra_la_maqueta_con_sesion(self):
        self.client.force_login(get_user_model().objects.create_user('maqueta_lector'))
        response = self.client.get(reverse('maqueta'))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response['Content-Type'].startswith('text/html'))
        self.assertIn(b'SIGECAP', b''.join(response.streaming_content))
