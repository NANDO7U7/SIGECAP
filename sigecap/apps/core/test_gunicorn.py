"""Gunicorn's real parser and WSGI adapter using the versioned deployment config."""

from ipaddress import ip_address
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.core.handlers.wsgi import WSGIRequest
from django.http import JsonResponse
from django.middleware.security import SecurityMiddleware
from django.test import SimpleTestCase, override_settings

from sigecap.proxy import PROXY_SCHEME, TrustedProxyMiddleware, axes_client_ip


DEPLOY_CONFIG = Path(__file__).resolve().parents[2] / 'gunicorn.conf.py'
PROXY = '192.0.2.10'
CLIENT = '203.0.113.10'


@skipUnless(os.name == 'posix', 'Gunicorn requires a POSIX system')
@override_settings(SECURE_SSL_REDIRECT=True, SECURE_HSTS_SECONDS=3600)
class GunicornTransportTests(SimpleTestCase):
    def load_config(self, *options, env_args=''):
        from gunicorn.app.wsgiapp import WSGIApplication

        command = ['gunicorn', '--config', str(DEPLOY_CONFIG), *options, 'sigecap.wsgi:application']
        with patch('sys.argv', command), patch.dict(os.environ, {'GUNICORN_CMD_ARGS': env_args}):
            return WSGIApplication().cfg

    def setUp(self):
        self.cfg = self.load_config()
        # Check the resolved settings before running the parser with them.
        self.assertEqual(self.cfg.secure_scheme_headers, {})
        self.assertEqual(self.cfg.forwarded_allow_ips, [])
        self.assertEqual(self.cfg.proxy_protocol, 'off')
        self.cfg.on_starting(SimpleNamespace(cfg=self.cfg))

    def request(self, address, forwarded_proto):
        from gunicorn.http import RequestParser
        from gunicorn.http.wsgi import create

        message = (
            'GET /login/ HTTP/1.1\r\n'
            'Host: testserver\r\n'
            f'X-Forwarded-Proto: {forwarded_proto}\r\n'
            f'X-Forwarded-For: {CLIENT}\r\n\r\n'
        )
        peer = (address, 50000) if address else ''
        parsed = next(RequestParser(self.cfg, [message.encode('ascii')], peer))
        _, environ = create(parsed, None, peer, ('testserver', 8000), self.cfg)
        return WSGIRequest(environ)

    def handle(self, request):
        def endpoint(request):
            return JsonResponse({'scheme': request.scheme, 'ip': axes_client_ip(request)})

        return TrustedProxyMiddleware(SecurityMiddleware(endpoint))(request)

    def test_startup_rejects_overrides_of_the_transport_contract(self):
        for options, env in (
            (('--forwarded-allow-ips=127.0.0.1',), ''),
            ((), '--forwarded-allow-ips=127.0.0.1'),
            (('--proxy-protocol=auto',), ''),
            (('--header-map=dangerous',), ''),
            (('--bind=unix:/tmp/sigecap-test.sock',), ''),
        ):
            with self.subTest(options=options, env=env):
                cfg = self.load_config(*options, env_args=env)
                with self.assertRaisesRegex(RuntimeError, 'SIGECAP requiere'):
                    cfg.on_starting(SimpleNamespace(cfg=cfg))

    @override_settings(TRUSTED_PROXY_IPS=frozenset(), SECURE_PROXY_SSL_HEADER=None)
    def test_loopback_http_with_proxy_disabled_still_redirects(self):
        for address in ('127.0.0.1', '::1'):
            with self.subTest(address=address):
                request = self.request(address, 'https')
                self.assertEqual(request.scheme, 'http')
                response = self.handle(request)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(response['Location'], 'https://testserver/login/')
                self.assertEqual(axes_client_ip(request), address)

    @override_settings(TRUSTED_PROXY_IPS=frozenset({ip_address(PROXY)}),
                       SECURE_PROXY_SSL_HEADER=(PROXY_SCHEME, 'https'))
    def test_enabled_proxy_still_requires_the_authorized_peer(self):
        for address in ('127.0.0.1', '::1', ''):
            with self.subTest(address=address):
                request = self.request(address, 'https')
                self.assertEqual(self.handle(request).status_code, 301)
                self.assertEqual(axes_client_ip(request), address or None)

    @override_settings(TRUSTED_PROXY_IPS=frozenset({ip_address(PROXY)}),
                       SECURE_PROXY_SSL_HEADER=(PROXY_SCHEME, 'https'))
    def test_django_accepts_https_and_client_ip_only_after_validation(self):
        request = self.request(PROXY, 'https')
        self.assertEqual(request.scheme, 'http')
        response = self.handle(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'scheme': 'https', 'ip': CLIENT})
        self.assertEqual(response['Strict-Transport-Security'], 'max-age=3600')
        self.assertEqual(self.handle(self.request(PROXY, 'http')).status_code, 301)
        self.assertEqual(self.handle(self.request(PROXY, 'https,http')).status_code, 400)

    @override_settings(TRUSTED_PROXY_IPS=frozenset({ip_address(PROXY)}),
                       SECURE_PROXY_SSL_HEADER=(PROXY_SCHEME, 'https'))
    def test_direct_tls_listener_does_not_downgrade_the_transport(self):
        self.cfg = self.load_config('--certfile=transport-test.pem')
        request = self.request('127.0.0.1', 'http')
        self.assertEqual(request.scheme, 'https')
        response = self.handle(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {'scheme': 'https', 'ip': '127.0.0.1'})
