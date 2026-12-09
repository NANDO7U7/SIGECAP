"""Comprueba el despliegue simulado y permite solo los avisos HSTS acordados."""

import logging
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

import django
from django.core.checks import ERROR, WARNING, run_checks


AVISOS_PERMITIDOS = {"security.W005", "security.W021"}


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sigecap"))
    with TemporaryDirectory(prefix="sigecap-deploy-") as log_dir:
        os.environ.update(
            DJANGO_SETTINGS_MODULE="sigecap.settings",
            SIGECAP_ENV="production",
            DEBUG="False",
            ALLOWED_HOSTS="sigecap.example.org",
            SECRET_KEY=secrets.token_urlsafe(64),
            USE_POSTGRES="False",
            DB_ENGINE="django.db.backends.sqlite3",
            DB_NAME=":memory:",
            TRUSTED_PROXY_IPS="",
            CSRF_TRUSTED_ORIGINS="",
            SIGECAP_LOG_DIR=log_dir,
        )
        try:
            django.setup()
            hallazgos = run_checks(include_deployment_checks=True)
        finally:
            # En Windows hay que cerrar el archivo antes de borrar el directorio temporal.
            logging.shutdown()

    fallo = False
    if not hallazgos:
        print("Despliegue simulado OK. Sin hallazgos.")
    for hallazgo in hallazgos:
        print(hallazgo)
        if hallazgo.level >= ERROR or (
            hallazgo.level >= WARNING and hallazgo.id not in AVISOS_PERMITIDOS
        ):
            fallo = True
    return int(fallo)


if __name__ == "__main__":
    sys.exit(main())
