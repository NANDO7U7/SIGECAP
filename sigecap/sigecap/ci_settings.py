"""Pruebas en CI contra PostgreSQL real.

Hereda el perfil de pruebas y usa el PostgreSQL efímero del runner en loopback.
Las variables SIGECAP_CI_DB_* son independientes de la configuración de la aplicación.
"""
import os

from django.core.exceptions import ImproperlyConfigured

from .test_settings import *  # noqa: F403


def _variable(nombre):
    valor = os.environ.get(nombre, '')
    if not valor.strip():
        raise ImproperlyConfigured(f'ci_settings necesita la variable de entorno {nombre}.')
    return valor


_db_name = _variable('SIGECAP_CI_DB_NAME')
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': _db_name,
        'USER': _variable('SIGECAP_CI_DB_USER'),
        # Vacía si el servicio de CI usa autenticación "trust" (sin secreto configurado).
        'PASSWORD': os.environ.get('SIGECAP_CI_DB_PASSWORD', ''),
        'HOST': '127.0.0.1',
        'PORT': '5432',
        'TEST': {'NAME': f'test_{_db_name}'},
    },
}
