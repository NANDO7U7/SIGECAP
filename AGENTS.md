# SIGECAP — instrucciones de desarrollo

SIGECAP gestiona capacitaciones docentes. El repositorio es [NANDO7U7/SIGECAP](https://github.com/NANDO7U7/SIGECAP). La aplicación usa Django y PostgreSQL. El desarrollo local y las pruebas estándar admiten SQLite. GitHub Actions verifica los PR con PostgreSQL 16.

## Antes de modificar

Lee este archivo y las skills aplicables. Comprueba la arquitectura, la rama, el estado de Git y la base remota. Revisa el código y las dependencias afectados. Presenta un plan con alcance, archivos, riesgos y criterios de aceptación antes de editar. Fernando decide cambios de alcance y decisiones de negocio o arquitectura que requieran aprobación. Si hay un bloqueo, documenta la parte afectada y solicita la decisión necesaria.

## Responsabilidades

Cada tarea identifica constructor, auditor independiente, QA y aprobador final. Codex se especializa en arquitectura, infraestructura, automatización y pruebas técnicas. Claude Code se especializa en lógica de negocio, seguridad y Django. Antigravity se especializa en interfaz, accesibilidad y QA visual. La asignación de la tarea prevalece sobre estas especialidades. Cuando Antigravity construye, otro agente audita y Fernando realiza la validación visual final.

El constructor no aprueba su implementación. Fernando define prioridades, aprueba la entrega final y autoriza la integración.

## Ramas y entrega

- `main` es la rama estable y recibe PR desde `nando`. `nando` es la rama de integración. Trabaja en la rama asignada (`tarea-*`, `fix-*` o `hotfix-*` autorizado), desde `origin/nando` actualizado. Usa worktrees con tareas simultáneas.
- Respeta los archivos asignados. Si otro agente es responsable de un archivo que necesitas cambiar, registra la dependencia en el handoff. No hagas commits directos en `main` ni `nando`, no elimines ramas ajenas y pide autorización antes de cualquier force push.
- Implementa cambios pequeños, preserva el comportamiento existente y cubre los criterios de aceptación con pruebas. Usa commits descriptivos y atómicos, prepara la rama y abre un PR en borrador hacia `nando` con el handoff en la descripción. Sigue la skill de flujo de ramas.
- Registra el hash y los resultados reales de cada verificación, incluidas fallas, omisiones y advertencias. La suite existente es una fuente de evidencia. Contrasta también el comportamiento y las reglas del proyecto.
- El auditor revisa el diff completo y ejecuta la verificación sobre el mismo commit. Cualquier cambio de hash requiere revalidación. QA comprueba los escenarios pertinentes y registra su entorno y evidencia.
- La tarea queda lista para integración cuando el alcance y la documentación están completos, el CI está en verde, auditoría y QA están aprobados y no existen hallazgos bloqueantes. El merge queda a cargo de Fernando.

## Reglas del proyecto

- Conserva autenticación, autorización por rol, CSRF, validación de entradas y acceso explícito a URLs. Protege cada vista nueva con `permission_required(..., raise_exception=True)` o la comprobación equivalente prevista para APIs y acciones administrativas.
- Consulta, calcula y envía montos solo si `puede_ver_montos(user)` lo permite. Aplica la misma regla al HTML, JSON y Excel y valida los permisos de escritura por separado.
- Conserva la importación transaccional, la seguridad del Excel y la integridad de los datos. Usa los generadores concurrentes de `sigecap/apps/core/codigos.py` para CAP y DOC. Preserva la reversibilidad de migraciones cuando corresponda.
- Registra las excepciones con el logger y presenta un mensaje genérico. Usa exclusivamente datos de prueba para verificaciones. Añade archivos a Git por ruta explícita. Mantén fuera de Git secretos, `.env`, bases locales, medios, logs, cachés y datos privados.

## Referencias y skills

Ejecuta los comandos de Django desde `sigecap/`, junto a `manage.py`. Los perfiles están en `sigecap/sigecap/`. El código de dominio vive en `sigecap/apps/`; las plantillas y estilos, en `sigecap/templates/` y `sigecap/static/`. Consulta [seguridad y roles](docs/seguridad.md) y el [workflow de CI](.github/workflows/ci.yml) para los detalles vigentes.

| Skill | Cuándo aplicarla |
|---|---|
| `sigecap-flujo-ramas` | Preparar o entregar una tarea, crear un worktree, hacer commits o completar el handoff. |
| `sigecap-verificacion` | Verificar la base, un cambio o el commit final. |
| `sigecap-permisos-y-montos` | Cambiar vistas, menús, roles o respuestas con costos. |
| `sigecap-auditoria-seguridad` | Auditar de forma independiente una rama o un PR. |
| `sigecap-migraciones-y-codigos` | Cambiar modelos, migraciones o códigos CAP y DOC. |
| `sigecap-listados-y-consultas` | Implementar listados, filtros, paginación o consultas ORM. |
| `sigecap-excel-pif` | Cambiar la importación o exportación del Excel PIF. |
| `sigecap-qa-ui` | Validar funcionalidad, permisos o interfaz en navegador. |

Las skills viven en `.agents/skills/`. Consulta la [guía de instalación](docs/instalacion-skills.md) para cada cliente.
