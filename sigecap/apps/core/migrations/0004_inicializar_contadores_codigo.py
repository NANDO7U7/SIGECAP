import re

from django.db import migrations


def inicializar_contadores(apps, schema_editor):
    ContadorCodigo = apps.get_model('core', 'ContadorCodigo')
    Capacitacion = apps.get_model('capacitaciones', 'Capacitacion')
    Persona = apps.get_model('personas', 'Persona')

    cap_pattern = re.compile(r'^CAP-([0-9]{4})-([0-9]+)$')
    max_por_anio = {}
    for codigo in (
        Capacitacion.objects.filter(codigo__startswith='CAP-')
        .values_list('codigo', flat=True)
        .iterator()
    ):
        match = cap_pattern.fullmatch(codigo)
        if match:
            anio = int(match.group(1))
            numero = int(match.group(2))
            max_por_anio[anio] = max(max_por_anio.get(anio, 0), numero)

    for anio, maximo in max_por_anio.items():
        contador, created = ContadorCodigo.objects.get_or_create(
            prefijo='CAP',
            anio=anio,
            defaults={'ultimo_valor': maximo},
        )
        if not created and contador.ultimo_valor < maximo:
            contador.ultimo_valor = maximo
            contador.save(update_fields=['ultimo_valor'])

    doc_pattern = re.compile(r'^DOC-([0-9]+)$')
    max_doc = 0
    for codigo in (
        Persona.objects.filter(codigo_empleado__startswith='DOC-')
        .values_list('codigo_empleado', flat=True)
        .iterator()
    ):
        match = doc_pattern.fullmatch(codigo)
        if match:
            max_doc = max(max_doc, int(match.group(1)))

    contador_doc, created_doc = ContadorCodigo.objects.get_or_create(
        prefijo='DOC',
        anio=0,
        defaults={'ultimo_valor': max_doc},
    )
    if not created_doc and contador_doc.ultimo_valor < max_doc:
        contador_doc.ultimo_valor = max_doc
        contador_doc.save(update_fields=['ultimo_valor'])


def revertir_contadores(apps, schema_editor):
    ContadorCodigo = apps.get_model('core', 'ContadorCodigo')
    ContadorCodigo.objects.filter(prefijo__in=['CAP', 'DOC']).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0003_contadorcodigo'),
        ('capacitaciones', '0006_capacitacion_cap_fecha_inicio_idx_and_more'),
        ('personas', '0004_competenciamatriz_comp_activo_orden_idx_and_more'),
    ]

    operations = [
        migrations.RunPython(inicializar_contadores, revertir_contadores),
    ]
