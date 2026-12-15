"""Validate environment configuration without opening any database."""
from ipaddress import IPv6Address
from pathlib import Path
import re
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key

from .proxy import PROXY_SCHEME, parse_ip


LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '[::1]')
DNS_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


def configured_list(env, name):
    raw = env.get(name, '')
    if not raw.strip():
        return []
    values = [item.strip() for item in raw.split(',')]
    if not all(values):
        raise ImproperlyConfigured(f'{name} contiene entradas vacías.')
    return values


def csrf_origins(env, local):
    origins = []
    for origin in configured_list(env, 'CSRF_TRUSTED_ORIGINS'):
        try:
            origins.append(canonical_origin(origin, local))
        except ValueError:
            raise ImproperlyConfigured(
                'CSRF_TRUSTED_ORIGINS requiere orígenes explícitos sin ruta, '
                'credenciales ni comodines (HTTPS en producción; loopback en local).'
            ) from None
    return list(dict.fromkeys(origins))


def canonical_origin(origin, local):
    if not origin.isascii() or any(not char.isprintable() or char.isspace() for char in origin):
        raise ValueError
    if any(char in origin for char in '*?#@\\'):
        raise ValueError
    parsed = urlsplit(origin)
    if parsed.scheme not in (('http', 'https') if local else ('https',)) or parsed.path:
        raise ValueError
    host = parsed.hostname or ''
    canonical_host = host
    if parsed.netloc.startswith('['):
        if '%' in host:
            raise ValueError
        canonical_host = f'[{IPv6Address(host)}]'
        host = f'[{host}]'
    elif len(host) > 253 or not all(DNS_LABEL.fullmatch(label) for label in host.split('.')):
        raise ValueError
    port = parsed.port
    if parsed.netloc.lower() != (host if port is None else f'{host}:{port}') or port == 0:
        raise ValueError
    if local and canonical_host not in LOOPBACK_HOSTS:
        raise ValueError
    default_port = 443 if parsed.scheme == 'https' else 80
    authority = canonical_host if port in (None, default_port) else f'{canonical_host}:{port}'
    return f'{parsed.scheme}://{authority}'


def trusted_proxy_ips(env, local):
    addresses = set()
    for token in configured_list(env, 'TRUSTED_PROXY_IPS'):
        address = parse_ip(token)
        if local or address is None or address.is_unspecified or address.is_multicast or address in addresses:
            raise ImproperlyConfigured(
                'TRUSTED_PROXY_IPS solo admite IP individuales, únicas y unicast en producción.'
            )
        addresses.add(address)
    return frozenset(addresses)


def configuration(env, base_dir):
    mode = env.get('SIGECAP_ENV', 'production').lower()
    if mode not in {'local', 'test', 'production'}:
        raise ImproperlyConfigured('SIGECAP_ENV debe ser local, test o production.')
    local = mode == 'local'
    testing = mode == 'test'

    def required(name):
        value = env.get(name, '')
        if not value.strip():
            raise ImproperlyConfigured(f'Falta la variable de entorno {name}.')
        return value

    def boolean(name, default):
        value = env.get(name, str(default)).lower()
        if value not in {'true', 'false', '1', '0'}:
            raise ImproperlyConfigured(f'{name} debe ser True o False.')
        return value in {'true', '1'}

    debug = False if testing else boolean('DEBUG', local)
    if not local and debug:
        raise ImproperlyConfigured('DEBUG solo puede habilitarse en el perfil local.')
    secret = get_random_secret_key() if testing else env.get('SECRET_KEY', '')
    if not secret and local:
        secret = get_random_secret_key()
    if len(secret) < 50 or len(set(secret)) < 5 or secret.startswith('django-insecure-'):
        raise ImproperlyConfigured('Configura SECRET_KEY con una clave aleatoria de al menos 50 caracteres.')

    hosts = ['testserver', *LOOPBACK_HOSTS] if testing else [
        host.strip() for host in env.get('ALLOWED_HOSTS', ','.join(LOOPBACK_HOSTS) if local else '').split(',')
        if host.strip()
    ]
    if not hosts or any('*' in host or '://' in host or '/' in host for host in hosts):
        raise ImproperlyConfigured('ALLOWED_HOSTS debe contener hosts explícitos sin comodines.')
    if local and not set(hosts) <= set(LOOPBACK_HOSTS):
        raise ImproperlyConfigured('El perfil local solo admite hosts de loopback.')

    engine = env.get('DB_ENGINE', 'django.db.backends.sqlite3' if local else 'django.db.backends.postgresql')
    if not testing and boolean('USE_POSTGRES', False):
        engine = 'django.db.backends.postgresql'
    if testing:
        database = {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
    elif engine == 'django.db.backends.postgresql':
        database = {'ENGINE': engine, **{
            key: required('DB_' + key) for key in ('NAME', 'USER', 'PASSWORD', 'HOST')
        }, 'PORT': env.get('DB_PORT', '5432')}
    elif engine == 'django.db.backends.sqlite3':
        name = env.get('DB_NAME', str(Path(base_dir) / 'db.sqlite3')) if local else required('DB_NAME')
        database = {'ENGINE': engine, 'NAME': name}
    else:
        raise ImproperlyConfigured('DB_ENGINE no admitido.')

    proxies = frozenset() if testing else trusted_proxy_ips(env, local)
    produccion = mode == 'production'

    # HSTS: 1 hora mientras no se confirme el HTTPS de todo el dominio. HSTS_SEGUNDOS lo sube
    # (31536000 = un año); los subdominios y la lista de precarga se activan aparte.
    texto_hsts = env.get('HSTS_SEGUNDOS', '3600').strip()
    if not texto_hsts.isdigit() or not 0 <= int(texto_hsts) <= 63072000:
        raise ImproperlyConfigured('HSTS_SEGUNDOS debe ser un número de segundos entre 0 y 63072000.')
    hsts = int(texto_hsts) if produccion else 0
    hsts_subdominios = produccion and boolean('HSTS_SUBDOMINIOS', False)
    hsts_precarga = produccion and boolean('HSTS_PRECARGA', False)
    if hsts_precarga and (hsts < 31536000 or not hsts_subdominios):
        raise ImproperlyConfigured('HSTS_PRECARGA exige HSTS_SEGUNDOS de al menos 31536000 y HSTS_SUBDOMINIOS=True.')

    # Evidencias: en producción Nginx entrega el archivo después de que Django revisa el permiso.
    # Es el prefijo de la ubicación interna de Nginx (por ejemplo /evidencias-protegidas/).
    x_accel = env.get('EVIDENCIAS_X_ACCEL', '').strip()
    if x_accel and not re.fullmatch(r'/(?:[A-Za-z0-9_-]+/)+', x_accel):
        raise ImproperlyConfigured('EVIDENCIAS_X_ACCEL debe ser una ruta como /evidencias-protegidas/.')
    return {
        'SIGECAP_ENV': mode, 'SECRET_KEY': secret, 'DEBUG': debug, 'ALLOWED_HOSTS': hosts,
        'DATABASES': {'default': database},
        'SESSION_COOKIE_SECURE': not (local or testing),
        'CSRF_COOKIE_SECURE': not (local or testing),
        'SECURE_SSL_REDIRECT': not (local or testing),
        'SECURE_HSTS_SECONDS': hsts,
        'SECURE_HSTS_INCLUDE_SUBDOMAINS': hsts_subdominios,
        'SECURE_HSTS_PRELOAD': hsts_precarga,
        'EVIDENCIAS_X_ACCEL': x_accel,
        'TRUSTED_PROXY_IPS': proxies,
        'SECURE_PROXY_SSL_HEADER': (PROXY_SCHEME, 'https') if proxies else None,
        'USE_X_FORWARDED_HOST': False,
        'CSRF_TRUSTED_ORIGINS': [] if testing else csrf_origins(env, local),
    }
