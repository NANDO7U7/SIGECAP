"""Gunicorn transport contract. Django validates application proxy headers."""

forwarded_allow_ips = ''
secure_scheme_headers = {}
proxy_protocol = 'off'
header_map = 'drop'


def validate_transport(server):
    cfg = server.cfg
    if cfg.forwarded_allow_ips or cfg.secure_scheme_headers:
        raise RuntimeError('SIGECAP requiere desactivar la confianza en cabeceras de Gunicorn.')
    if cfg.proxy_protocol != 'off' or cfg.header_map != 'drop':
        raise RuntimeError('SIGECAP requiere PROXY protocol desactivado y header_map=drop.')
    if any(not isinstance(address, tuple) for address in cfg.address):
        raise RuntimeError('SIGECAP requiere sockets TCP para identificar el peer por IP.')


on_starting = validate_transport
on_reload = validate_transport
