"""Un código identifica a un solo proyecto, sin distinguir mayúsculas (H6 de la Tarea 8b)."""
from django.core.exceptions import ValidationError

from .models import Proyecto


def buscar_proyecto(codigo, actual_id=None):
    """Proyecto del código o None. El código exacto manda; si no, vale sin distinguir mayúsculas.

    Si ya había varios que solo difieren en eso, se conserva el actual del evento (`actual_id`);
    sin él se rechaza: no se elige uno por el usuario.
    """
    proyectos = Proyecto.objects.only('pk', 'codigo')
    exacto = proyectos.filter(codigo=codigo).first()
    if exacto is not None:
        return exacto
    iguales = list(proyectos.filter(codigo__iexact=codigo).order_by('codigo'))
    for proyecto in iguales:
        if proyecto.pk == actual_id:
            return proyecto
    if len(iguales) > 1:
        codigos = ', '.join(f'«{p.codigo}»' for p in iguales)
        raise ValidationError(f'El código de proyecto «{codigo}» es ambiguo: existen {codigos}. '
                              'Escríbalo exactamente como está en el catálogo.')
    return iguales[0] if iguales else None


def validar_codigo_nuevo(codigo, excluir_pk=None):
    """Rechaza en el catálogo un código que ya usa otro proyecto aunque cambien las mayúsculas."""
    otro = Proyecto.objects.only('pk', 'codigo').filter(codigo__iexact=codigo).exclude(pk=excluir_pk).first()
    if otro is not None:
        raise ValidationError(f'Ya existe un proyecto con el código «{otro.codigo}».')
