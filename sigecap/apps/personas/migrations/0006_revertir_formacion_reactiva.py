"""Sin efecto en ninguna dirección.

Antes, al revertirla, reactivaba a quienes habían terminado la formación, para que revertir 0005 no
los dejara inactivos sin historial. Pero revertir solo esta (hasta 0005) también los reactivaba
aunque el historial siguiera vigente. La reactivación pasó a 0005, que es la que borra el historial
(auditoría de las correcciones, punto 6, con autorización de Fernando). El archivo se conserva para
las bases que ya la aplicaron.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('personas', '0005_cambio_formacion'),
    ]

    operations = [
        migrations.RunPython(migrations.RunPython.noop, migrations.RunPython.noop),
    ]
