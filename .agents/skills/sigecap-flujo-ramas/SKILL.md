---
name: sigecap-flujo-ramas
description: Prepara y entrega una tarea de SIGECAP mediante ramas, worktrees, commits y un PR en borrador con handoff. Úsala al iniciar una tarea o al entregar una rama.
---

# Flujo de ramas y handoff en SIGECAP

Aplica las reglas comunes de [AGENTS.md](../../../AGENTS.md) para alcance, autorizaciones e integración.

## Preparar

Confirma los responsables, la rama y los archivos afectados. Reserva la edición de archivos compartidos
como `.github/workflows/ci.yml`, `docs/seguridad.md`, `sigecap/templates/base.html` y
`sigecap/apps/core/migrations/` al responsable acordado. Usa un worktree propio si hay trabajo simultáneo.

```bash
git fetch origin
git status --short --branch
git worktree add ../sigecap-tarea-ejemplo -b tarea-ejemplo origin/nando
```

Sustituye los nombres de ejemplo por los asignados. Si ya existe un worktree para la tarea,
comprueba su rama, estado y base antes de reutilizarlo. Prepara un entorno local o de pruebas.
La configuración local admite SQLite sin copiar un `.env` de otro worktree. Aplica
[verificación](../sigecap-verificacion/SKILL.md) y anota los resultados de la base.

## Implementar y entregar

Haz commits por cambio lógico con mensajes descriptivos en español (por ejemplo, `fix(pif): valida el año de exportación`).
Antes de publicar, comprueba si avanzó `origin/nando`. Si corresponde actualizar una rama de trabajo
propia sin publicar, usa `git rebase origin/nando` y repite la verificación. Si la rama está publicada,
coordina la actualización con sus colaboradores conforme a las reglas de [AGENTS.md](../../../AGENTS.md).

Comprueba el commit final con `git rev-parse HEAD`, empuja la rama asignada con `git push -u origin <rama>`
y abre el PR en borrador hacia `nando`. Coloca el handoff en la descripción del PR.

## Plantilla de handoff

```markdown
### Identificación
- Tarea:
- Rama:
- Constructor:
- Auditor:
- QA:
- Commit base:
- Commit final:

### Implementación
- Objetivo:
- Cambios realizados:
- Archivos modificados:
- Cambios fuera de alcance:
- Migraciones (tipo, dependencias, reversibilidad, bloqueos):
- Dependencias nuevas:
- Variables de entorno nuevas:
- Vistas o URLs afectadas y permisos:

### Verificación
- Hash probado:
- Django check:
- Migraciones pendientes:
- Pruebas aprobadas:
- Pruebas fallidas:
- Pruebas omitidas:
- Advertencias:
- Git (diff y estado):
- CI:

### Riesgos y revisión
- Riesgos identificados:
- Aspectos pendientes:
- Instrucciones para el auditor:
- Instrucciones para QA:
```
