"""
Django settings for SIGECAP project.
Sistema de Gestión de Capacitaciones Docentes y Administrativas.
"""

from datetime import timedelta
from pathlib import Path
import os

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

if os.environ.get('SIGECAP_ENV', '').lower() != 'test':
    try:
        from dotenv import load_dotenv
        load_dotenv(BASE_DIR / '.env')
    except ImportError:
        pass

from .environment import configuration

globals().update(configuration(os.environ, BASE_DIR))


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'axes',

    # Módulos / Apps del Sistema SIGECAP
    'apps.core',
    'apps.catalogos',
    'apps.personas',
    'apps.capacitaciones',
    'apps.costos',
]

MIDDLEWARE = [
    'sigecap.proxy.TrustedProxyMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.auth.middleware.LoginRequiredMiddleware',
    'apps.core.middleware.PrivateResponseMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Último, según la documentación de django-axes: responde a los intentos bloqueados.
    'axes.middleware.AxesMiddleware',
]

ROOT_URLCONF = 'sigecap.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.core.context_processors.global_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'sigecap.wsgi.application'
ASGI_APPLICATION = 'sigecap.asgi.application'


# Password validation
# https://docs.djangoproject.com/en/5.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.0/topics/i18n/

LANGUAGE_CODE = 'es-hn'

TIME_ZONE = 'America/Tegucigalpa'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.0/howto/static-files/

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
    },
}

MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
# https://docs.djangoproject.com/en/5.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Configuración de Seguridad y Hardening HTTP (OWASP / HIG)
SESSION_COOKIE_HTTPONLY = True
# La sesión dura 8 horas como máximo y termina al cerrar el navegador.
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'

# Autenticación: AxesStandaloneBackend va primero para rechazar intentos bloqueados
# antes de comprobar la contraseña.
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# django-axes: limita los intentos de inicio de sesión fallidos.
# 5 fallos para la misma combinación usuario + IP bloquean esa combinación 15 minutos;
# así un atacante no puede bloquear a un usuario legítimo desde otra IP. Un acceso
# correcto reinicia el contador. Axes usa la IP validada por el middleware
# de proxy o la del transporte (ver docs/seguridad.md).
AXES_CLIENT_IP_CALLABLE = 'sigecap.proxy.axes_client_ip'
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_LOCKOUT_PARAMETERS = [['username', 'ip_address']]
AXES_RESET_ON_SUCCESS = True
AXES_SENSITIVE_PARAMETERS = ['password']

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/inicio/'
LOGOUT_REDIRECT_URL = '/login/'


# Registro de eventos (logging)
# - local:      consola, nivel DEBUG para las apps de SIGECAP.
# - production: archivo rotativo (5 MB x 5) + consola desde WARNING (útil en contenedores).
# - test:       silencioso; las pruebas inspeccionan el log con assertLogs.
# Los errores 500 los registra Django en el logger 'django.request' con su traza.
LOG_DIR = Path(os.environ.get('SIGECAP_LOG_DIR', BASE_DIR / 'logs'))

_LOG_FORMATTERS = {
    'detallado': {
        'format': '{asctime} {levelname} {name} pid={process:d} {message}',
        'style': '{',
    },
}

if SIGECAP_ENV == 'production':  # noqa: F821 (definido por configuration())
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _LOG_HANDLERS = {
        'consola': {'class': 'logging.StreamHandler', 'formatter': 'detallado', 'level': 'WARNING'},
        'archivo': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOG_DIR / 'sigecap.log',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
            'encoding': 'utf-8',
            'formatter': 'detallado',
            'level': 'INFO',
        },
    }
    _LOG_DESTINOS, _NIVEL_APPS, _NIVEL_DJANGO = ['consola', 'archivo'], 'INFO', 'WARNING'
elif SIGECAP_ENV == 'test':  # noqa: F821
    _LOG_HANDLERS = {'nulo': {'class': 'logging.NullHandler'}}
    _LOG_DESTINOS, _NIVEL_APPS, _NIVEL_DJANGO = ['nulo'], 'DEBUG', 'WARNING'
else:
    _LOG_HANDLERS = {'consola': {'class': 'logging.StreamHandler', 'formatter': 'detallado'}}
    _LOG_DESTINOS, _NIVEL_APPS, _NIVEL_DJANGO = ['consola'], 'DEBUG', 'INFO'

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': _LOG_FORMATTERS,
    'handlers': _LOG_HANDLERS,
    'loggers': {
        'django': {'handlers': _LOG_DESTINOS, 'level': _NIVEL_DJANGO, 'propagate': False},
        'apps': {'handlers': _LOG_DESTINOS, 'level': _NIVEL_APPS, 'propagate': False},
    },
}
