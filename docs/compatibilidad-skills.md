# Compatibilidad de las skills de SIGECAP

Comprobaciones de la tarea 7 sobre la distribución versionada del proyecto.
Consulta la [guía de instalación](instalacion-skills.md) para reproducirlas.

| Superficie | Descubrimiento previsto | Evidencia y límites |
|---|---|---|
| Codex | `AGENTS.md` y `.agents/skills/` | Codex CLI 0.171.0 devolvió las ocho skills de SIGECAP mediante `skills/list`, desde la raíz y desde `sigecap/`. La prueba consultó el catálogo local. |
| Claude Code en Windows | Importación de `AGENTS.md` en `CLAUDE.md`; junctions en `.claude/skills/` | Windows PowerShell creó ocho junctions y reutilizó las ocho en la segunda ejecución. La carga del import y la invocación en Claude Code quedan para la auditoría. |
| Claude Code en Linux y macOS | Mismo import; enlaces simbólicos relativos en `.claude/skills/` | Bash 5.3 de Git for Windows, con enlaces emulados de MSYS, verificó instalación, reejecución, reparación de un enlace roto y conservación de un directorio ocupado. Queda por verificar en Linux y macOS nativos y en el cliente Claude Code. |
| Antigravity | `AGENTS.md` y `.agents/skills/` en el workspace | La estructura coincide con el descubrimiento documentado. La detección e invocación en el cliente quedan para Antigravity. |

Los ocho manifiestos `SKILL.md` pasaron el validador de estructura de Codex. En Windows,
los scripts se probaron también en rutas con espacios. Los enlaces locales se excluyen mediante
`.gitignore`; el repositorio contiene los archivos fuente y los instaladores.

Referencias de descubrimiento de los clientes. [Codex](https://learn.chatgpt.com/docs/build-skills) ·
[Claude Code](https://code.claude.com/docs/en/skills) · [Antigravity](https://antigravity.google/docs/customization-discovery/).

El handoff del PR registra el hash probado y los resultados de Django y Git. La auditoría y
la validación de Antigravity deben referirse al hash del PR.
