"""Filtros de listados que llegan por GET con el id de un registro (área, facultad, ...)."""
from django.core.exceptions import ValidationError


def id_valido(modelo, valor):
    """El id normalizado como texto si es válido para la clave primaria de `modelo`; si no, ''.

    Usa el campo de la clave primaria (UUIDField, AutoField...), así que vale para cualquier
    modelo. Un id bien formado pero inexistente es válido: el filtro se aplica y no hay filas.
    """
    valor = (valor or '').strip()
    if not valor:
        return ''
    try:
        return str(modelo._meta.pk.to_python(valor))
    except ValidationError:
        return ''


def filtros_por_id(request, **parametros):
    """Lee los filtros por id de ?parametro= y devuelve (valores, parametros_limpios).

    Uso: valores, consulta = filtros_por_id(request, area=AreaFormacion, facultad=Facultad)

    `valores` tiene el id normalizado o '' (filtro ignorado). `parametros_limpios` es una
    copia de request.GET sin los filtros inválidos o vacíos, para construir enlaces (p. ej. la
    paginación) que no vuelvan a enviar un valor que se ignoró.
    """
    limpios = request.GET.copy()
    valores = {}
    for nombre, modelo in parametros.items():
        valor = id_valido(modelo, request.GET.get(nombre))
        valores[nombre] = valor
        if valor:
            limpios[nombre] = valor
        else:
            limpios.pop(nombre, None)
    return valores, limpios
