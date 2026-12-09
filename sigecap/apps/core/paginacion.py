"""Paginación común de los listados (?page=), tolerante a valores inválidos."""
from django.core.paginator import Paginator

POR_PAGINA = 25


def paginar(request, consulta, por_pagina=POR_PAGINA, parametros=None):
    """Devuelve la página pedida en ?page= sin responder nunca 404 ni 500.

    Un valor no numérico, 0 o negativo lleva a la primera página; uno mayor que la última,
    a la última. La consulta debe venir ordenada de forma estable (con un desempate por id)
    para que ninguna fila se repita ni se pierda entre páginas.

    La página incluye `numeros_visibles`: los números a mostrar, con Paginator.ELLIPSIS
    en los huecos (1 … 4 5 [6] 7 8 … 20), y `parametros`: la querystring base de los enlaces
    (por defecto request.GET; pase la de filtros_por_id() para no reenviar filtros ignorados).
    Lo usa templates/includes/paginacion.html.
    """
    paginador = Paginator(consulta, por_pagina)
    try:
        numero = int(request.GET.get('page', 1))
    except (TypeError, ValueError):
        numero = 1
    numero = min(max(numero, 1), paginador.num_pages)
    pagina = paginador.page(numero)
    pagina.numeros_visibles = list(paginador.get_elided_page_range(numero, on_each_side=2, on_ends=1))
    pagina.parametros = request.GET if parametros is None else parametros
    return pagina
