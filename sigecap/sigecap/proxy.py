"""Apply forwarding metadata only from an explicitly trusted transport peer."""

from ipaddress import ip_address

from django.conf import settings
from django.http import HttpResponseBadRequest


PROXY_SCHEME = 'SIGECAP_PROXY_SCHEME'
PROXY_CLIENT_IP = 'SIGECAP_PROXY_CLIENT_IP'


def parse_ip(value):
    """Parse one address, without CIDR, port, brackets or IPv6 scope."""
    if not value or '%' in value:
        return None
    try:
        address = ip_address(value)
    except ValueError:
        return None
    return getattr(address, 'ipv4_mapped', None) or address


class TrustedProxyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        meta = request.META
        proto = meta.pop('HTTP_X_FORWARDED_PROTO', '')
        forwarded_ip = meta.pop('HTTP_X_FORWARDED_FOR', '')
        for name in ('HTTP_FORWARDED', 'HTTP_X_FORWARDED_HOST', 'HTTP_X_FORWARDED_PORT',
                     PROXY_SCHEME, PROXY_CLIENT_IP):
            meta.pop(name, None)

        peer = parse_ip(meta.get('REMOTE_ADDR'))
        if peer in settings.TRUSTED_PROXY_IPS:
            client = parse_ip(forwarded_ip.strip())
            # The last proxy must replace each header with a single verified value.
            if (proto not in ('http', 'https') or client is None
                    or client.is_unspecified or client.is_multicast):
                return HttpResponseBadRequest('Cabeceras de proxy no válidas.')
            meta[PROXY_SCHEME] = proto
            meta[PROXY_CLIENT_IP] = str(client)
            # Existing audit records can consume the same validated client IP.
            meta['HTTP_X_FORWARDED_FOR'] = str(client)
        return self.get_response(request)


def axes_client_ip(request):
    forwarded = request.META.get(PROXY_CLIENT_IP)
    if forwarded is not None:
        return forwarded
    peer = parse_ip(request.META.get('REMOTE_ADDR'))
    return str(peer) if peer is not None else None
