"""Deployment settings, proxy trust and browser CSRF checks."""

from ipaddress import ip_address
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from sigecap.environment import configuration
from sigecap.proxy import PROXY_CLIENT_IP, PROXY_SCHEME, TrustedProxyMiddleware, axes_client_ip


PROXY = '192.0.2.10'
CLIENT = '203.0.113.10'
ORIGIN = 'https://portal.example.org'


class ProxyConfigurationTests(SimpleTestCase):
    def production(self, **overrides):
        return configuration({
            'SECRET_KEY': secrets.token_urlsafe(64),
            'ALLOWED_HOSTS': 'testserver',
            'DB_ENGINE': 'django.db.backends.sqlite3',
            'DB_NAME': ':memory:',
            **overrides,
        }, Path('.'))

    def test_production_defaults_and_explicit_proxy(self):
        direct = self.production()
        self.assertEqual(direct['SIGECAP_ENV'], 'production')
        self.assertEqual(direct['SECURE_HSTS_SECONDS'], 3600)
        self.assertFalse(direct['USE_X_FORWARDED_HOST'])
        self.assertIsNone(direct['SECURE_PROXY_SSL_HEADER'])
        self.assertFalse(direct['TRUSTED_PROXY_IPS'])
        self.assertEqual(direct['CSRF_TRUSTED_ORIGINS'], [])
        proxied = self.production(TRUSTED_PROXY_IPS=f'{PROXY}, 2001:db8::2')
        self.assertEqual(proxied['TRUSTED_PROXY_IPS'], {ip_address(PROXY), ip_address('2001:db8::2')})
        self.assertEqual(proxied['SECURE_PROXY_SSL_HEADER'], (PROXY_SCHEME, 'https'))

    def test_proxy_list_rejects_ambiguous_values(self):
        for address in ('*', '192.0.2.0/24', 'proxy.example.org', f'{PROXY}:443',
                        f'{PROXY},', '0.0.0.0', '::', '224.0.0.1', 'fe80::1%eth0',
                        f'{PROXY},::ffff:{PROXY}'):
            with self.subTest(address=address), self.assertRaises(ImproperlyConfigured):
                self.production(TRUSTED_PROXY_IPS=address)

    def test_prod_csrf_origins_are_canonical_https(self):
        values = self.production(
            CSRF_TRUSTED_ORIGINS=f' HTTPS://PORTAL.EXAMPLE.ORG:443, {ORIGIN}, https://[2001:0db8::1]:9443',
        )
        self.assertEqual(values['CSRF_TRUSTED_ORIGINS'], [ORIGIN, 'https://[2001:db8::1]:9443'])

    def test_prod_csrf_rejects_non_origins_and_unsafe_values(self):
        for origin in ('http://localhost', 'https://*.example.org', 'https://user@example.org',
                       f'{ORIGIN}/', f'{ORIGIN}?x=1', f'{ORIGIN}#', f'{ORIGIN}:', f'{ORIGIN}:0',
                       f'{ORIGIN}:65536', f'{ORIGIN},', 'https://exa\n mple.org',
                       'https://-portal.example.org', 'https://[fe80::1%25scope]'):
            with self.subTest(origin=origin), self.assertRaises(ImproperlyConfigured):
                self.production(CSRF_TRUSTED_ORIGINS=origin)

    def test_local_origins_stay_on_loopback(self):
        env = {'SIGECAP_ENV': 'local', 'CSRF_TRUSTED_ORIGINS': 'http://localhost:8091,http://[::1]'}
        self.assertEqual(configuration(env, Path('.'))['CSRF_TRUSTED_ORIGINS'],
                         ['http://localhost:8091', 'http://[::1]'])
        with self.assertRaises(ImproperlyConfigured):
            configuration({**env, 'CSRF_TRUSTED_ORIGINS': ORIGIN}, Path('.'))
        with self.assertRaises(ImproperlyConfigured):
            configuration({**env, 'TRUSTED_PROXY_IPS': PROXY}, Path('.'))

    def test_test_profile_ignores_inherited_production_configuration(self):
        values = configuration({
            'SIGECAP_ENV': 'test',
            'USE_POSTGRES': 'invalid',
            'DB_ENGINE': 'django.db.backends.postgresql',
            'DB_NAME': 'external',
            'TRUSTED_PROXY_IPS': PROXY,
            'CSRF_TRUSTED_ORIGINS': ORIGIN,
        }, Path('.'))
        self.assertEqual(values['DATABASES']['default'],
                         {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'})
        self.assertIsNone(values['SECURE_PROXY_SSL_HEADER'])
        self.assertEqual(values['CSRF_TRUSTED_ORIGINS'], [])

    def profile_database(self, module):
        # Import each profile in a fresh process before any Django settings are cached.
        result = subprocess.run(
            [sys.executable, '-c',
             'import json; from django.conf import settings; print(json.dumps(settings.DATABASES["default"]))'],
            cwd=Path(__file__).resolve().parents[2],
            env={
                **os.environ,
                'DJANGO_SETTINGS_MODULE': module,
                'SIGECAP_ENV': 'production',
                'USE_POSTGRES': 'True',
                'DB_ENGINE': 'django.db.backends.postgresql',
                'DB_HOST': 'example.org',
                'DB_PORT': '1234',
                'DB_NAME': 'application_db',
                'SIGECAP_CI_DB_NAME': 'ephemeral_ci',
                'SIGECAP_CI_DB_USER': 'ephemeral_user',
                'SIGECAP_CI_DB_PASSWORD': '',
            },
            text=True, capture_output=True, check=True, timeout=30,
        )
        return json.loads(result.stdout)

    def test_ci_uses_only_its_loopback_service(self):
        database = self.profile_database('sigecap.ci_settings')
        self.assertEqual(database['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual((database['HOST'], database['PORT']), ('127.0.0.1', '5432'))
        self.assertEqual(database['NAME'], 'ephemeral_ci')
        self.assertEqual(database['TEST']['NAME'], 'test_ephemeral_ci')

    def test_browser_profile_uses_shared_in_memory_sqlite(self):
        database = self.profile_database('sigecap.e2e_settings')
        self.assertEqual(database['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(database['NAME'], 'file:sigecap-browser-tests?mode=memory&cache=shared')
        self.assertTrue(database['OPTIONS']['uri'])


@override_settings(
    TRUSTED_PROXY_IPS=frozenset({ip_address(PROXY)}),
    SECURE_PROXY_SSL_HEADER=(PROXY_SCHEME, 'https'),
    SECURE_SSL_REDIRECT=True,
    SECURE_HSTS_SECONDS=3600,
    CSRF_TRUSTED_ORIGINS=[ORIGIN],
    CSRF_COOKIE_SECURE=True,
    SESSION_COOKIE_SECURE=True,
)
class ProxyAndCsrfTests(TestCase):
    peer_headers = {
        'REMOTE_ADDR': PROXY,
        'HTTP_HOST': 'testserver',
        'HTTP_X_FORWARDED_PROTO': 'https',
        'HTTP_X_FORWARDED_FOR': CLIENT,
    }

    def test_trusted_https_reaches_django_and_keeps_host(self):
        response = self.client.get('/login/', **self.peer_headers, HTTP_X_FORWARDED_HOST='portal.example.org')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.wsgi_request.get_host(), 'testserver')
        self.assertEqual(response['Strict-Transport-Security'], 'max-age=3600')
        self.assertTrue(response.cookies['csrftoken']['secure'])
        self.assertTrue(response.cookies['csrftoken']['httponly'])
        self.assertEqual(response.cookies['csrftoken']['samesite'], 'Lax')

    def test_http_redirects_and_direct_https_keeps_transport_scheme(self):
        headers = dict(self.peer_headers, HTTP_X_FORWARDED_PROTO='http')
        self.assertRedirects(self.client.get('/login/', **headers), 'https://testserver/login/',
                             status_code=301, fetch_redirect_response=False)
        headers = dict(self.peer_headers, REMOTE_ADDR=CLIENT)
        self.assertEqual(self.client.get('/login/', **headers).status_code, 301)
        self.assertEqual(self.client.get('/login/', secure=True, **headers).status_code, 200)

    def test_malformed_forwarding_from_trusted_peer_fails_closed(self):
        for changes in ({'HTTP_X_FORWARDED_FOR': ''}, {'HTTP_X_FORWARDED_FOR': 'invalid'},
                        {'HTTP_X_FORWARDED_FOR': f'{CLIENT}, {PROXY}'},
                        {'HTTP_X_FORWARDED_FOR': 'fe80::1%eth0'}, {'HTTP_X_FORWARDED_FOR': '0.0.0.0'},
                        {'HTTP_X_FORWARDED_PROTO': ''}, {'HTTP_X_FORWARDED_PROTO': 'https,http'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.client.get('/login/', **(self.peer_headers | changes)).status_code, 400)

    def test_untrusted_forwarded_and_internal_metadata_are_discarded(self):
        request = RequestFactory().get('/', REMOTE_ADDR=CLIENT, HTTP_X_FORWARDED_FOR=PROXY,
                                       HTTP_X_FORWARDED_PROTO='https', HTTP_FORWARDED='proto=https',
                                       **{PROXY_CLIENT_IP: PROXY, PROXY_SCHEME: 'https'})
        TrustedProxyMiddleware(lambda request: HttpResponse())(request)
        self.assertFalse(request.is_secure())
        self.assertEqual(axes_client_ip(request), CLIENT)
        self.assertNotIn('HTTP_X_FORWARDED_FOR', request.META)
        self.assertNotIn('HTTP_FORWARDED', request.META)

    def test_forwarding_is_ignored_when_proxy_list_is_empty(self):
        with override_settings(TRUSTED_PROXY_IPS=frozenset(), SECURE_PROXY_SSL_HEADER=None):
            self.assertEqual(self.client.get('/login/', **self.peer_headers).status_code, 301)

    def test_real_csrf_requires_token_and_valid_origin(self):
        password = secrets.token_urlsafe(24)
        get_user_model().objects.create_user('browser', password=password)
        client = Client(enforce_csrf_checks=True)
        response = client.get('/login/', **self.peer_headers)
        token = response.cookies['csrftoken'].value
        data = {'username': 'browser', 'password': password}
        self.assertEqual(client.post('/login/', data, HTTP_ORIGIN=ORIGIN, **self.peer_headers).status_code, 403)
        data['csrfmiddlewaretoken'] = token
        self.assertEqual(client.post('/login/', data, HTTP_ORIGIN='https://other.example.org',
                                     **self.peer_headers).status_code, 403)
        self.assertEqual(client.post('/login/', data, HTTP_ORIGIN='http://portal.example.org',
                                     **self.peer_headers).status_code, 403)
        result = client.post('/login/', data, HTTP_ORIGIN=ORIGIN, **self.peer_headers)
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.cookies['sessionid']['secure'])
        self.assertTrue(result.cookies['sessionid']['httponly'])
        self.assertEqual(result.cookies['sessionid']['samesite'], 'Lax')
        rotated = result.cookies['csrftoken'].value
        self.assertNotEqual(rotated, token)
        self.assertEqual(client.post('/logout/', {'csrfmiddlewaretoken': rotated},
                                     HTTP_ORIGIN='https://testserver', **self.peer_headers).status_code, 302)
