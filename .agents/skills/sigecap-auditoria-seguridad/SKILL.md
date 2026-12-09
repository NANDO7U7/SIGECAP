---
name: sigecap-auditoria-seguridad
description: Lista de auditoría cruzada para revisar la rama de OTRO agente en SIGECAP antes de unirla a nando. Úsala cuando te pidan auditar, revisar un PR o un git diff. Revisa permisos, montos, CSRF, ORM, archivos, errores, migraciones, pruebas y secretos, y emite un veredicto. No modifica código.
---

# Auditoría cruzada de seguridad y arquitectura

**Eres auditor: no modificas archivos, no haces commits ni merge.** Si escribiste tú el código de
esta rama, detente: otra persona o agente debe auditarla.

## 0. Fija la revisión

Desde la raíz del repositorio, actualiza las referencias remotas. Sustituye los valores de ejemplo en estos comandos de Bash.

```bash
git fetch origin
rama=tarea-ejemplo
base=$(git rev-parse --verify 'origin/nando^{commit}')
auditado=$(git rev-parse --verify "origin/$rama^{commit}")
git diff --stat "$base...$auditado"
git log --oneline "$base..$auditado"
git diff "$base...$auditado"
git worktree add --detach ../sigecap-auditoria "$auditado"
```

Compara el handoff con el diff completo y con la lista de archivos asignados.
Si el hash anunciado en el PR difiere de `auditado`, aclara cuál se va a revisar antes de continuar.

## 1. Lista de comprobación
**Autorización** (skill `sigecap-permisos-y-montos`)
- [ ] Cada vista nueva o modificada tiene `@permission_required(..., raise_exception=True)` o una
      comprobación equivalente.
- [ ] No hay ningún `@login_not_required` nuevo sin justificación.
- [ ] Los enlaces y botones de las plantillas están condicionados con `perms.*`.
- [ ] Los montos no se calculan ni se envían sin `puede_ver_montos`.

**Entrada y salida**
- [ ] Los formularios usan `ModelForm`/`Form`, sin leer `request.POST[...]` a mano para guardar.
- [ ] Los ids que llegan por GET o POST se validan (`apps/core/filtros.py`: `id_valido`,
      `filtros_por_id`). Un UUID mal formado nunca debe dar 500.
- [ ] Hay `{% csrf_token %}` en cada formulario POST y ningún `@csrf_exempt` nuevo.
- [ ] No se usa SQL crudo (`raw`, `extra`, `cursor.execute`) con datos del usuario.
- [ ] No hay `|safe`, `mark_safe` ni `format_html` con datos del usuario sin escapar.
- [ ] En los PDF, los datos dinámicos pasan por `escape()` antes de `Paragraph`.
- [ ] Los archivos subidos se validan por firma binaria y tamaño (`EvidenciaForm`; Excel:
      skill `sigecap-excel-pif`).

**Errores y logs**
- [ ] Ningún `str(e)` ni traza llega al usuario; se usa `logger.warning/exception` y un mensaje neutro.
- [ ] Ningún `except Exception: pass` nuevo.

**Datos y migraciones** (skill `sigecap-migraciones-y-codigos`)
- [ ] No se usa `count() + 1` para generar códigos.
- [ ] Las migraciones tienen la numeración y las dependencias correctas, las de datos son
      reversibles, y no se edita ninguna migración ya publicada.
- [ ] Las operaciones de varias escrituras van dentro de `transaction.atomic()`.

**Rendimiento** (skill `sigecap-listados-y-consultas`)
- [ ] No hay N+1 nuevos en los listados: comprueba si hay `assertNumQueries`.

**Pruebas**
- [ ] Hay pruebas para cada comportamiento nuevo o bug corregido, y alguna falla si se revierte el cambio.
- [ ] El número de pruebas no baja. Ninguna prueba existente se debilitó: revisa cada cambio en `tests*.py`.

**Secretos e higiene**
- [ ] El diff no contiene `.env`, claves, contraseñas reales, `db.sqlite3`, `media/` ni `__pycache__`.
- [ ] Si hay variables de entorno nuevas, están documentadas en `sigecap/.env.example` sin valores reales.

**Instaladores** (cuando se modifiquen)
- [ ] En un directorio temporal, repite la [matriz de compatibilidad](../../../docs/compatibilidad-skills.md).
      Registra por separado la configuración exacta de `MSYS`, el código de salida y el tipo y destino de los enlaces.
- [ ] Comprueba que los instaladores se detienen ante directorios ocupados o enlaces ajenos y conservan
      su contenido. Verifica que una edición del `SKILL.md` original se puede leer desde el enlace.

## 2. Verifica el commit auditado

Dentro de `../sigecap-auditoria`, comprueba que `git rev-parse HEAD` devuelve exactamente `auditado`
y que `git status --short` está limpio. Ejecuta [verificación](../sigecap-verificacion/SKILL.md) en ese worktree,
con las dependencias de ese commit y datos de prueba. Vuelve a comprobar el hash y el estado al terminar.
Si difiere el hash o hay cambios locales que afectan las pruebas, descarta esos resultados y repite
sobre el commit correcto. Al emitir el informe, actualiza la referencia remota y compara la punta del
PR con `auditado`. Un nuevo commit requiere revalidación.

## 3. Informe para el PR

```markdown
## Auditoría — <rama> (auditor: <agente>)
Base del diff: <hash>
Commit auditado: <hash>
Commit probado: <el mismo hash>
| # | Severidad | Archivo:línea | Problema | Corrección sugerida |
|---|---|---|---|---|
| 1 | Bloqueante / Importante / Mejora | … | … | … |

Verificación: <resultados, fallas, omisiones, advertencias>
Veredicto: APROBADO | REQUIERE CORRECCIONES | BLOQUEADO
```

Usa **BLOQUEADO** si faltan evidencias imprescindibles para un veredicto o hay un hallazgo
bloqueante. Describe la causa y la condición que permite retomar la revisión.
