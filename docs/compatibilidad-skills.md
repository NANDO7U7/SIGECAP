# Compatibilidad de las skills de SIGECAP

Comprobaciones de la tarea 7 sobre la distribución versionada del proyecto.
Consulta la [guía de instalación](instalacion-skills.md) para reproducirlas.

| Superficie | Descubrimiento previsto | Evidencia y límites |
|---|---|---|
| Codex | `AGENTS.md` y `.agents/skills/` | Codex CLI 0.171.0 devolvió las ocho skills de SIGECAP mediante `skills/list`, desde la raíz y desde `sigecap/`. La prueba consultó el catálogo local. |
| Claude Code en Windows | Importación de `AGENTS.md` en `CLAUDE.md`; junctions de PowerShell o enlaces nativos de Git Bash | PowerShell pasó la matriz aplicable. En Git Bash se confirmó el rechazo seguro; falta verificar la creación de enlaces nativos con una cuenta que tenga permisos. La carga de instrucciones y la invocación en Claude Code quedan para la auditoría. |
| Claude Code en Linux y macOS | Mismo import; enlaces simbólicos relativos en `.claude/skills/` | El instalador Bash pasó las pruebas en WSL2 sobre ext4. Queda por comprobar en un equipo con Linux instalado de forma nativa, en macOS y en el cliente Claude Code. |
| Antigravity | `AGENTS.md` y `.agents/skills/` en el workspace | La estructura coincide con el descubrimiento documentado. La detección e invocación en el cliente quedan para Antigravity. |

Los ocho manifiestos `SKILL.md` pasaron el validador de estructura de Codex. Git excluye
`.claude/skills/` y versiona los archivos fuente y los instaladores.

## Matriz de la corrección del instalador

Pruebas en directorios temporales, con Git for Windows 2.55.0.windows.3 y Bash 5.3.15,
Windows PowerShell 5.1 y Bash 5.3.3 en WSL2. En PowerShell y WSL2, `MSYS` quedó sin definir.
Cada fila de Git Bash indica el valor entregado al proceso.

| Escenario | Configuración | Resultado |
|---|---|---|
| Git Bash predeterminado | `MSYS` sin definir | Salida 1 con instrucciones y alternativa PowerShell. Conservó el directorio temporal sin crear `.claude/` ni anunciar enlaces. |
| Git Bash con emulación | `MSYS=winsymlinks:sys` | Salida 1 antes de escribir, igual que con la configuración predeterminada. |
| Git Bash con modo nativo | `MSYS=winsymlinks:native` | El instalador usó `winsymlinks:nativestrict` para crear. Windows devolvió `Operation not permitted`. Salida 1, cero copias y cero mensajes de éxito. Ocho enlaces nativos pendientes. |
| Git Bash con modo estricto | `MSYS=winsymlinks:nativestrict` | Mismo rechazo por permisos, sin copias. Ocho enlaces nativos pendientes. |
| Segunda ejecución | WSL2 y PowerShell | Se reutilizaron los ocho enlaces relativos en WSL2 y las ocho junctions en PowerShell. |
| Enlace simbólico roto | WSL2 | Se sustituyó un enlace a una skill retirada del mismo checkout por un enlace verificado a la skill actual. |
| Directorio ocupado | WSL2 y PowerShell | Ambos instaladores se detuvieron y el archivo testigo conservó su contenido. |
| Enlace hacia un destino ajeno | WSL2 y PowerShell | Se conservaron un enlace válido y uno roto en WSL2, y una junction ajena en PowerShell. Cada ejecución terminó con error. |
| Ruta con espacios | WSL2 y PowerShell | Instalación y reejecución correctas en ambos entornos. En Git Bash, se confirmó el rechazo seguro en una ruta con espacios. |
| PowerShell | Windows PowerShell 5.1 | Ocho junctions verificadas contra las carpetas originales e idempotencia confirmada. |
| Actualización de una skill original | WSL2 y PowerShell | Una edición de prueba del `SKILL.md` original se leyó inmediatamente mediante el enlace. |
| Creación sin enlace real | WSL2, con un `ln` simulado | Al recibir salida 0 de un comando que creó un directorio, el instalador devolvió 1 sin anunciar éxito. El directorio se conservó para inspección. |

En el commit auditado `4b0296e`, la reproducción con `MSYS` sin definir generó ocho
directorios ordinarios y falló en la segunda ejecución. Con `MSYS=winsymlinks:native`,
el script anterior devolvió 0 sin dejar enlaces nativos en este equipo. La primera
verificación de la tarea con `MSYS=winsymlinks:sys` comprobó enlaces emulados, una
configuración diferente de la predeterminada y del modo nativo.

Referencias de descubrimiento de los clientes. [Codex](https://learn.chatgpt.com/docs/build-skills) ·
[Claude Code](https://code.claude.com/docs/en/skills) · [Antigravity](https://antigravity.google/docs/customization-discovery/).

El handoff del PR registra el hash probado y los resultados de Django y Git. La auditoría y
la validación de Antigravity deben referirse al hash del PR.
