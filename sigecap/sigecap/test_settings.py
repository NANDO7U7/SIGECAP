"""Isolated test database; never reads or writes the local application database."""
import os

os.environ['SIGECAP_ENV'] = 'test'

from .settings import *  # noqa: F403

PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
# Los catálogos predeterminados (catalogos/0003) se vacían en la base de pruebas.
TEST_RUNNER = 'sigecap.ejecutor_pruebas.EjecutorPruebas'
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}
