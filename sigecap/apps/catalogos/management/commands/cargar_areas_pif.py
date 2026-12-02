from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections, transaction

from apps.catalogos.carga import bloquear_catalogo, nombre_normalizado
from apps.catalogos.models import AreaFormacion


AREAS_PIF = (
    ('PIF-PED', 'Pedagogía y Didáctica Universitaria'),
    ('PIF-EVA', 'Evaluación de los Aprendizajes'),
    ('PIF-INV', 'Investigación e Innovación Educativa'),
    ('PIF-CUR', 'Diseño y Actualización Curricular'),
    ('PIF-INC', 'Educación Inclusiva y Atención a la Diversidad'),
    ('PIF-LID', 'Liderazgo y Gestión Académica'),
)


class Command(BaseCommand):
    help = 'Previsualiza o registra las seis áreas de formación propuestas para el PIF.'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Crear las áreas faltantes.')
        parser.add_argument('--database', default=DEFAULT_DB_ALIAS, choices=tuple(connections))

    def handle(self, *args, **options):
        alias = options['database']
        catalog = AreaFormacion.objects.using(alias)
        try:
            if not options['aplicar']:
                missing = self.review(catalog)
                self.stdout.write(f'Vista previa: {len(missing)} áreas faltantes.')
                return

            with transaction.atomic(using=alias):
                bloquear_catalogo(connections[alias], AreaFormacion)
                missing = self.review(catalog)
                for code, name in missing:
                    catalog.create(codigo=code, nombre=name, activo=True)
            self.stdout.write(self.style.SUCCESS(f'Áreas creadas: {len(missing)}.'))
        except DatabaseError as error:
            raise CommandError('Falló la revisión o la carga de áreas. Revisa la conexión e inténtalo de nuevo.') from error

    def review(self, catalog):
        records = list(catalog.order_by('codigo').values_list('codigo', 'nombre', 'activo'))
        missing = []
        conflicts = []
        for code, name in AREAS_PIF:
            code_key, name_key = nombre_normalizado(code), nombre_normalizado(name)
            matches = [
                (old_code, old_name, active)
                for old_code, old_name, active in records
                if nombre_normalizado(old_code) == code_key or nombre_normalizado(old_name) == name_key
            ]
            if not matches:
                self.stdout.write(f'Faltante: {code} — {name}.')
                missing.append((code, name))
            elif len(matches) == 1 and (
                nombre_normalizado(matches[0][0]), nombre_normalizado(matches[0][1])
            ) == (code_key, name_key):
                old_code, old_name, active = matches[0]
                state = 'activa' if active else 'inactiva'
                self.stdout.write(f'Existente: {old_code} — {old_name} ({state}).')
            else:
                found = '; '.join(f'{old_code} — {old_name}' for old_code, old_name, _ in matches)
                conflicts.append(f'{code} — {name} coincide con {found}')

        for conflict in conflicts:
            self.stderr.write(f'Conflicto: {conflict}.')
        if conflicts:
            raise CommandError('Revisa los conflictos de código o nombre antes de incorporar las áreas.')
        return missing
