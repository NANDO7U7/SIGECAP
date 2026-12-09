"""Pruebas en CI contra PostgreSQL real.

Hereda de test_settings (SIGECAP_ENV=test, hashers rápidos, almacenamiento local) y sustituye
solo la base de datos, que test_settings fuerza a SQLite en memoria. Las credenciales llegan
por variables de entorno (en GitHub Actions, desde vars/secrets): nunca se escriben aquí.
"""
import os

from django.core.exceptions import ImproperlyConfigured

from .test_settings import *  # noqa: F403


def _variable(nombre, defecto=None):
    valor = os.environ.get(nombre, defecto)
    if valor is None or not str(valor).strip():
        raise ImproperlyConfigured(f'ci_settings necesita la variable de entorno {nombre}.')
    return valor


DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': _variable('DB_NAME'),
        'USER': _variable('DB_USER'),
        # Vacía si el servicio de CI usa autenticación "trust" (sin secreto configurado).
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': _variable('DB_HOST', 'localhost'),
        'PORT': _variable('DB_PORT', '5432'),
        'TEST': {'NAME': f"test_{_variable('DB_NAME')}"},
    },
}
