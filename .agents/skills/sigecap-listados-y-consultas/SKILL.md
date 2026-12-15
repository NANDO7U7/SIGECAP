---
name: sigecap-listados-y-consultas
description: Patrones de SIGECAP para listados, filtros GET, paginación y consultas ORM sin N+1. Úsala al crear o modificar un listado, una búsqueda, un filtro por id, un dashboard o cualquier vista que recorra muchos registros.
---

# Listados, filtros y consultas en SIGECAP

Las rutas abreviadas `apps/` y `templates/` son relativas a `sigecap/`.

## Filtros por id que llegan por GET
Los modelos usan UUID u otras claves. Un valor como `?area=abc` **no debe dar 500**.
```python
from apps.core.filtros import filtros_por_id

valores, parametros = filtros_por_id(request, area=AreaFormacion, facultad=Facultad)
if valores['area']:
    qs = qs.filter(area_formacion_id=valores['area'])
```
- Un valor inválido o vacío se ignora: la lista se muestra sin ese filtro.
- Un valor bien formado pero inexistente sí se aplica, y la lista sale vacía.
- Para un solo objeto (`?docente=`), valida con `id_valido(Persona, valor)` y responde 404 si no es válido.

## Paginación
```python
from apps.core.paginacion import paginar

qs = qs.order_by('-fecha_inicio', 'id')          # orden ESTABLE, con desempate por id
pagina = paginar(request, qs, parametros=parametros)
return render(request, 'app/lista.html', {'page_obj': pagina, ...})
```
En la plantilla:
```django
{% include 'includes/paginacion.html' with pagina=page_obj %}
```
- Son 25 por página (`POR_PAGINA`). Las páginas inválidas o fuera de rango van a la primera o a la última.
- Pasa `parametros` (de `filtros_por_id`) para que los enlaces no reenvíen filtros ignorados.
- El total se muestra con `page_obj.paginator.count`, nunca con `qs.count` en la plantilla.

## Evitar N+1
- Usa `select_related` para las FK que se muestran (área, modalidad, facultad, proveedor, proyecto).
- Usa `prefetch_related` para las M2M (`facultades`).
- Para conteos y sumas por fila, usa `apps/core/consultas.py` (`contar(...)`, `sumar(...)`) con
  subconsultas correlacionadas, en lugar de llamar a una propiedad por cada objeto en la plantilla
  (por ejemplo, `cap.total_inscritos` dentro de un bucle).
- Calcula los totales pesados solo para la página visible, no para toda la tabla.
- Los montos solo se consultan si `puede_ver_montos(user)` es verdadero (skill `sigecap-permisos-y-montos`).

## Pruebas

Con las fábricas de `apps/core/fabricas_pruebas.py`, consulta el mismo listado con pocos y muchos
registros. Usa `assertNumQueries` con el mismo número esperado en ambas consultas y comprueba el
estado de la respuesta. Si hay filtros, repite la comprobación con filtros activos.
Pruebas de paginación: la página 2 conserva los filtros, `?page=abc`, `?page=999` y el total correcto con filtros.
Los ejemplos están en `apps/capacitaciones/tests_listados.py`, `apps/personas/tests_listado.py`,
`apps/core/tests_paginacion.py` y `apps/core/tests_filtros_id.py`.

## Consola PIF
`sistema_gestion_view` no se pagina: filtra en el servidor por `?anio=` (por defecto, el año actual;
`anio=todos` muestra todo) y serializa a JSON para el JavaScript. No metas todos los años en el JSON.
