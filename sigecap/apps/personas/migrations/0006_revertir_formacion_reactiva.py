"""Al revertir 0005 (historial de formación), reactiva a quien quedó suspendido con esa función.

0005 crea la tabla de salidas y regresos; revertirla la borra, pero `Persona.activo` se quedaba en
False. Antes de 0005 no existía «Terminó la formación», así que esas personas quedaban inactivas sin
motivo y, si luego se volvía a aplicar 0005, suspendidas sin fecha de salida: no se las podía
inscribir ni en sus cursos anteriores.

Hacia adelante no hace nada. Hacia atrás (se ejecuta antes de que 0005 borre la tabla) pone
activo=True a las personas inactivas cuyo último cambio registrado es una salida. Las inactivas sin
cambios registrados no se tocan. Repetirla deja el mismo resultado.
"""
from django.db import migrations
from django.db.models import OuterRef, Subquery

FIN = 'Terminó'  # CambioFormacion.FIN, congelado


def reactivar_suspendidos(apps, schema_editor):
    Persona = apps.get_model('personas', 'Persona')
    CambioFormacion = apps.get_model('personas', 'CambioFormacion')
    ultimo = CambioFormacion.objects.filter(persona=OuterRef('pk')).order_by('-id').values('tipo')[:1]
    suspendidos = list(
        Persona.objects.filter(activo=False).annotate(ultimo_cambio=Subquery(ultimo))
        .filter(ultimo_cambio=FIN).values_list('pk', flat=True)
    )
    Persona.objects.filter(pk__in=suspendidos).update(activo=True)


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0005_cambio_formacion'),
    ]

    operations = [
        migrations.RunPython(migrations.RunPython.noop, reactivar_suspendidos),
    ]
