"""Presupuesto de proyecto opcional: NULL = «no registrado», 0.00 = presupuesto real de cero.

Decisión D13-B de la Tarea 8b. La aplicación solo cambia el esquema: ningún importe guardado
se modifica, tampoco los 0.00 ni los 2000.00, que no se pueden clasificar por su valor.

La reversión necesita un valor para volver a NOT NULL: los NULL pasan a 0.00, el valor por
defecto anterior, y se pierde la distinción. Los códigos afectados quedan en el log para poder
restaurarla. Los importes registrados no cambian en ninguno de los dos sentidos.
"""
import logging

from django.db import migrations, models

logger = logging.getLogger('apps.catalogos.migraciones')


def no_registrado_a_cero(apps, schema_editor):
    Proyecto = apps.get_model('catalogos', 'Proyecto')
    sin_registrar = Proyecto.objects.using(schema_editor.connection.alias).filter(presupuesto_asignado__isnull=True)
    codigos = list(sin_registrar.order_by('codigo').values_list('codigo', flat=True))
    if codigos:
        logger.warning('Reversión de catalogos/0002: presupuesto «no registrado» convertido en 0.00 en %d '
                       'proyecto(s): %s', len(codigos), ', '.join(codigos))
        sin_registrar.update(presupuesto_asignado=0)


class Migration(migrations.Migration):

    dependencies = [
        ('catalogos', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='proyecto',
            name='presupuesto_asignado',
            field=models.DecimalField(
                blank=True, decimal_places=2, default=None,
                help_text='Vacío: presupuesto no registrado. 0.00: presupuesto real de cero.',
                max_digits=14, null=True, verbose_name='Presupuesto Asignado (L/USD)'),
        ),
        # Va después del AlterField para ejecutarse antes que él al revertir.
        migrations.RunPython(migrations.RunPython.noop, no_registrado_a_cero),
    ]
