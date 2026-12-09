"""Conteos y sumas por fila como subconsultas correlacionadas, aptas para listados paginados.

annotate(Count('relacion')) une la tabla principal con la relación y agrupa TODAS las filas
antes de aplicar ORDER BY ... LIMIT: con 6 000 capacitaciones y dos relaciones, cada página
agregaba 128 000 filas (~390 ms en PostgreSQL). Como subconsulta en el SELECT, PostgreSQL
la evalúa después del LIMIT, solo para las filas de la página (~2 ms), y la consulta principal
puede recorrer el índice del orden (cap_fecha_inicio_idx, pers_tipo_nombre_idx, ...).
"""
from django.db.models import Count, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce


def _por_fila(modelo, campo_fk, condiciones, agregado):
    # order_by() vacío: el Meta.ordering del modelo añadiría JOIN y columnas al GROUP BY.
    return (modelo.objects.filter(*condiciones, **{campo_fk: OuterRef('pk')})
            .order_by().values(campo_fk).annotate(total=agregado).values('total'))


def contar(modelo, campo_fk, *condiciones):
    """Número de filas de `modelo` que apuntan a la fila exterior por `campo_fk` (0 si no hay)."""
    return Coalesce(
        Subquery(_por_fila(modelo, campo_fk, condiciones, Count('pk')), output_field=IntegerField()),
        Value(0),
    )


def sumar(modelo, campo_fk, campo, *condiciones):
    """Suma de `campo` en esas filas; None si no hay ninguna, como Sum() en annotate()."""
    return Subquery(_por_fila(modelo, campo_fk, condiciones, Sum(campo)), output_field=IntegerField())
