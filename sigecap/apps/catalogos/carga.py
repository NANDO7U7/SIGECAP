from unicodedata import normalize

from django.core.management.base import CommandError


def nombre_normalizado(nombre):
    return normalize('NFC', ' '.join(nombre.split()).casefold())


def bloquear_catalogo(connection, model):
    """Take the write lock inside the caller's transaction, before reading."""
    table = connection.ops.quote_name(model._meta.db_table)
    with connection.cursor() as cursor:
        if connection.vendor == 'postgresql':
            cursor.execute(f'LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE')
        elif connection.vendor == 'sqlite':
            # SQLite takes the write lock without updating any row.
            cursor.execute(f'UPDATE {table} SET activo = activo WHERE 1 = 0')
        else:
            raise CommandError('La carga admite bases de datos SQLite y PostgreSQL.')
