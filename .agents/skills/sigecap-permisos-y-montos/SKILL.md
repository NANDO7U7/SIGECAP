---
name: sigecap-permisos-y-montos
description: Reglas de autorización de SIGECAP. Úsala al crear o modificar una vista, una URL, un enlace del menú, un rol o grupo, o cualquier pantalla, API o exportación que muestre costos, presupuestos o gastos.
---

# Permisos, roles y montos en SIGECAP

Fuente de verdad: `docs/seguridad.md` (secciones «Roles y asignación de permisos» y «Montos y costos»)
y la migración `sigecap/apps/core/migrations/0005_grupos_roles.py`. Las rutas abreviadas `apps/`
son relativas al directorio `sigecap/`.

## Capas de protección
1. `LoginRequiredMiddleware` está activo en `settings.py`: toda vista exige sesión, salvo las marcadas
   como públicas. Conserva las excepciones existentes en las entradas de autenticación.
2. Para las vistas protegidas usa el permiso explícito de la operación. Por ejemplo,
   ```python
   from django.contrib.auth.decorators import permission_required

   @permission_required('capacitaciones.view_capacitacion', raise_exception=True)
   def mi_vista(request): ...
   ```
   Usa siempre `raise_exception=True` para responder 403 y no redirigir en bucle al login.
3. Las APIs JSON con varios permisos posibles validan dentro de la vista con `request.user.has_perm(...)`
   y responden `JsonResponse(..., status=403)`.
4. Las acciones administrativas usan los ayudantes de `apps/core/permissions.py`
   (`require_administrative_permission`, `administrative_permission_required`, `can_view_catalogs`).

## Roles (grupos creados por `core/0005_grupos_roles`)
| Grupo | Resumen | ¿Ve montos? |
|---|---|---|
| Administrador | Todo en capacitaciones, personas, catálogos y costos, más `core.view_auditlog` | Sí |
| Coordinador de capacitación | Registra cursos, inscribe, sube evidencias y edita personas; `aprobar_horas`; **sin** editar ni borrar cursos guardados, retirar participantes ni borrar evidencias (`core/0008`) | No |
| Consulta | Solo lectura de cursos y personas | No |
| Consulta financiera | Solo `costos.view_gastocapacitacion` y `costos.view_presupuestoanual`; se combina con otro rol | Sí (lectura) |

- **Nunca edites `0005`.** Para cambiar un rol, crea una migración de datos nueva en `core` que dependa
  de la última, idempotente (`get_or_create` + `permissions.set`) y reversible.
- `core/0009` eliminó el grupo Registro de asistencia (sin función desde que se quitó el QR).
- Los superusuarios no necesitan grupo.

## Montos (regla estricta)
- Usa `puede_ver_montos(user)` y `puede_editar_montos(user)` de `apps/core/permissions.py`.
- Sin permiso, los montos **no se calculan ni se envían**: ocultarlos solo en la plantilla no basta.
  - Las vistas pasan `ver_montos` al contexto y no consultan los gastos.
  - `serialize_capacitacion_pif(c, incluir_montos=...)` exige un argumento explícito. Con `incluir_montos=False`
    omite las claves de `CAMPOS_MONTOS_PIF`.
  - La exportación del Excel deja vacías las columnas 16 a 22, pero **conserva su posición**.
- Un payload sin montos **no borra gastos**. Un payload con montos exige
  los tres permisos `costos.add_gastocapacitacion`, `costos.change_gastocapacitacion` y
  `costos.delete_gastocapacitacion`, aunque los importes sean cero. La importación desde Excel tiene
  su propia [regla de permisos](../sigecap-excel-pif/SKILL.md).

## Plantillas
- Condiciona cada enlace y cada botón con el mismo permiso que su vista:
  `{% if perms.capacitaciones.add_capacitacion %}…{% endif %}`.
- Si la vista exige además `is_staff`, usa la misma regla en la plantilla, para no mostrar enlaces
  que terminan en 403.

## Pruebas mínimas por vista nueva o cambiada
- Anónimo → 302 a `/login/?next=...`.
- Sin permiso → 403, tanto en GET como en POST.
- Con el permiso mínimo → 200 o el resultado esperado.
- Si hay montos: el usuario sin `costos.view_gastocapacitacion` no recibe ninguna cifra en el
  HTML, el JSON ni el Excel.
- Usa grupos reales (`Group.objects.get(name='Consulta')`) además de permisos sueltos; los ejemplos
  están en `apps/core/test_roles.py`.
