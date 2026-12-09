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

**Windows**, desde PowerShell en un volumen que admita junctions, como NTFS.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .agents/enlazar-claude.ps1
Get-ChildItem -LiteralPath .claude/skills | Select-Object Name, LinkType, Target
```

El ajuste de política se aplica al proceso lanzado por ese comando. El script calcula los
destinos desde su ubicación actual. Si una junction está rota, apunta a otro checkout o el
nombre está ocupado, inspecciona el elemento indicado antes de sustituirlo. Si moviste el
checkout, retira únicamente la junction del destino anterior y vuelve a ejecutar el script.

**Linux y macOS**, desde una terminal con Bash y un filesystem que admita enlaces simbólicos.

```bash
bash .agents/enlazar-claude.sh
ls -l .claude/skills
```

Los destinos de Bash son relativos. El script repara los enlaces rotos de las skills que
instala. Si encuentra un directorio o un enlace válido ajeno, avisa y conserva ese elemento.
Al volver a ejecutar cualquiera de los instaladores, los enlaces correctos se reutilizan.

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
