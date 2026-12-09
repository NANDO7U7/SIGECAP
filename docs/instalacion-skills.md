# Instalar las skills de SIGECAP

Abre la raíz de un checkout que incluya `AGENTS.md`, `CLAUDE.md` y `.agents/skills/`.
El checkout ya contiene las ocho skills compartidas. Repite la configuración local de
Claude Code por cada checkout o worktree en el que lo uses.

## Codex

Abre el repositorio en Codex. Las instrucciones comunes se cargan desde `AGENTS.md` y las
skills se descubren en `.agents/skills/`. En una sesión nueva, escribe `$` y busca
`sigecap-verificacion` en los clientes que exponen ese selector. Puedes invocarla como
`$sigecap-verificacion`. [Skills de Codex](https://learn.chatgpt.com/docs/build-skills) ·
[Instrucciones AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md).

## Claude Code

`CLAUDE.md` importa `AGENTS.md`. El instalador enlaza las skills compartidas en
`.claude/skills/`, una ruta local ignorada por Git. Ejecuta el comando de tu sistema desde
la raíz. [Instrucciones de Claude Code](https://code.claude.com/docs/en/memory#share-one-file-with-other-coding-tools) ·
[Skills de Claude Code](https://code.claude.com/docs/en/skills).

**Windows.** Usa PowerShell en un volumen que admita junctions, como NTFS.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .agents/enlazar-claude.ps1
Get-ChildItem -LiteralPath .claude/skills | Select-Object Name, LinkType, Target
```

El ajuste de política se aplica al proceso lanzado por ese comando. El script calcula los
destinos desde su ubicación actual. Si una junction está rota, apunta a otro checkout o el
nombre está ocupado, inspecciona el elemento indicado antes de sustituirlo. Si moviste el
checkout, retira únicamente la junction del destino anterior y vuelve a ejecutar el script.

Si prefieres **Git Bash**, ejecuta este comando en un volumen y con una cuenta que permitan
crear enlaces simbólicos nativos.

```bash
MSYS=winsymlinks:nativestrict bash .agents/enlazar-claude.sh
```

Git Bash con la configuración predeterminada puede copiar el directorio al ejecutar `ln -s`.
Por eso el instalador exige un modo nativo. Si recibe `MSYS=winsymlinks:native`, usa
`winsymlinks:nativestrict` al crear los enlaces para impedir que MSYS use un mecanismo alternativo.
Comprueba el tipo y el destino antes de confirmar cada instalación. Si Windows rechaza la
creación de enlaces nativos, usa el instalador PowerShell. [Modos de enlaces de MSYS2](https://www.msys2.org/docs/symlinks/).

**Linux y macOS**, desde una terminal con Bash y un filesystem que admita enlaces simbólicos.

```bash
bash .agents/enlazar-claude.sh
ls -l .claude/skills
```

Los destinos de Bash son relativos. El script repara enlaces rotos que apuntan a una skill
`sigecap-*` de `.agents/skills/` en el mismo checkout. Ambos instaladores se detienen ante
directorios ocupados o enlaces ajenos para preservar el contenido existente. Si una versión
anterior dejó copias de las skills, examínalas y conserva cualquier cambio local antes de
liberar el destino. Al ejecutar de nuevo el mismo instalador, los enlaces correctos se reutilizan.

Abre una sesión nueva de Claude Code desde la raíz. Usa `/context all` para comprobar la
carga de `CLAUDE.md` y busca `/sigecap-verificacion` entre los comandos disponibles.
Pide a la skill que enumere los comandos de verificación sin ejecutarlos como prueba de lectura.

## Antigravity

Abre la raíz como workspace. Antigravity busca `AGENTS.md` y `.agents/skills/` en ese
workspace. Revisa **Customizations** en la interfaz. En las superficies que exponen las skills
como comandos, invoca `/sigecap-verificacion`. El validador debe anotar versión, superficie,
commit y nombres detectados, y comprobar que puede leer el procedimiento de la skill.
[Descubrimiento en Antigravity](https://antigravity.google/docs/customization-discovery/) ·
[Skills por superficie](https://antigravity.google/docs/skills/).

Consulta el [informe de compatibilidad](compatibilidad-skills.md) para ver los resultados y
las validaciones pendientes.
