from difflib import SequenceMatcher

from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections, transaction

from apps.catalogos.carga import bloquear_catalogo, nombre_normalizado
from apps.catalogos.models import Facultad


FACULTADES_UGB = (
    'Facultad de Ciencias Empresariales',
    'Facultad de Ciencias y Humanidades',
    'Facultad de Ciencias de la Salud',
    'Facultad de Ciencia y Tecnología',
    'Facultad de Derecho y Relaciones Internacionales',
    'Facultad de Ingeniería y Arquitectura',
    'Facultad de Postgrado',
)


class Command(BaseCommand):
    help = 'Previsualiza o incorpora las siete facultades UGB con sus códigos institucionales confirmados.'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Crear las facultades faltantes.')
        parser.add_argument(
            '--codigo', action='append', nargs=2, default=[], metavar=('NOMBRE', 'CÓDIGO'),
            help='Indicar el código institucional confirmado para una facultad. Se puede repetir.',
        )
        parser.add_argument('--database', default=DEFAULT_DB_ALIAS, choices=tuple(connections))

    def handle(self, *args, **options):
        names = {nombre_normalizado(name) for name in FACULTADES_UGB}
        codes = {}
        max_length = Facultad._meta.get_field('codigo').max_length
        for name, code in options['codigo']:
            key = nombre_normalizado(name)
            code = code.strip()
            if key not in names:
                raise CommandError(f'El nombre no pertenece a la lista UGB: {name}')
            if key in codes:
                raise CommandError(f'Se recibió más de un código para {name}.')
            if not code or len(code) > max_length or not code.isprintable():
                raise CommandError(f'El código de {name} debe tener entre 1 y {max_length} caracteres imprimibles.')
            codes[key] = code

        alias = options['database']
        catalog = Facultad.objects.using(alias)
        try:
            if options['aplicar']:
                with transaction.atomic(using=alias):
                    bloquear_catalogo(connections[alias], Facultad)
                    missing = self.review(catalog, names)
                    self.create_missing(catalog, missing, codes)
                self.stdout.write(self.style.SUCCESS(f'Facultades creadas: {len(missing)}.'))
            else:
                missing = self.review(catalog, names)
                self.stdout.write(f'Vista previa: {len(missing)} facultades faltantes. Usa --aplicar para registrar.')
        except DatabaseError as error:
            raise CommandError('Falló la consulta o la carga del catálogo. Revisa la conexión e inténtalo de nuevo.') from error

    def review(self, catalog, names):
        existing = list(catalog.order_by('nombre', 'codigo').values_list('nombre', 'codigo', 'activo'))
        missing = []
        for name in FACULTADES_UGB:
            key = nombre_normalizado(name)
            matches = [(old, code, active) for old, code, active in existing if nombre_normalizado(old) == key]
            if matches:
                if len(matches) > 1:
                    self.stderr.write(f'Posibles duplicados históricos de {name}: {", ".join(code for _, code, _ in matches)}.')
                for old, code, active in matches:
                    state = 'activa' if active else 'inactiva'
                    self.stdout.write(f'Existente: {name} → {old} ({code}, {state}).')
            else:
                missing.append(name)
                self.stdout.write(f'Faltante: {name}.')

            for old, code, _ in existing:
                old_key = nombre_normalizado(old)
                if old_key not in names and SequenceMatcher(None, key, old_key).ratio() >= 0.85:
                    self.stderr.write(f'Nombre histórico parecido a {name}: {old} ({code}). Revisar manualmente.')
        return missing

    def create_missing(self, catalog, missing, codes):
        required = [name for name in missing if nombre_normalizado(name) not in codes]
        if required:
            raise CommandError(f'Faltan códigos institucionales confirmados para: {"; ".join(required)}.')

        taken = {nombre_normalizado(code) for code in catalog.values_list('codigo', flat=True)}
        for name in missing:
            code = codes[nombre_normalizado(name)]
            key = nombre_normalizado(code)
            if key in taken:
                raise CommandError(f'El código {code} de {name} ya está asignado o se repite en la carga.')
            taken.add(key)

        for name in missing:
            catalog.create(nombre=name, codigo=codes[nombre_normalizado(name)], activo=True)
