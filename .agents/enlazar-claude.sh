#!/usr/bin/env bash
# Enlaza las skills de SIGECAP para Claude Code.
set -euo pipefail

case "$(uname -s)" in
  MINGW*|MSYS*|UCRT*|CLANG*)
    case "${MSYS:-}" in
      winsymlinks:native|winsymlinks:nativestrict)
        # El modo native puede recurrir a otro tipo de enlace si falla el nativo.
        export MSYS=winsymlinks:nativestrict
        ;;
      *)
        echo 'Git Bash/MSYS requiere MSYS=winsymlinks:nativestrict para crear enlaces sin copias.' >&2
        echo 'En Windows tambien puedes usar .agents/enlazar-claude.ps1 desde PowerShell.' >&2
        exit 1
        ;;
    esac
    ;;
esac

raiz="$(cd "$(dirname "$0")/.." && pwd)"
origen="$raiz/.agents/skills"
destino="$raiz/.claude/skills"
shopt -s nullglob
skills=("$origen"/*/SKILL.md)
if [ "${#skills[@]}" -eq 0 ]; then
  echo "No se encontraron skills en .agents/skills." >&2
  exit 1
fi

if [ -L "$raiz/.claude" ] || [ -L "$destino" ]; then
  echo 'La ruta .claude/skills contiene un enlace. Revisa el destino antes de instalar.' >&2
  exit 1
fi
mkdir -p "$destino"
for archivo in "${skills[@]}"; do
  dir="$(dirname "$archivo")"
  nombre="$(basename "$dir")"
  enlace="$destino/$nombre"
  if [ -L "$enlace" ]; then
    if [ "$enlace" -ef "$dir" ]; then
      echo "Ya enlazada: $nombre"
      continue
    fi
    # Solo repara enlaces rotos que apuntan al espacio de skills de este checkout.
    if [ -e "$enlace" ] || [[ ! "$(readlink "$enlace")" =~ ^\.\./\.\./\.agents/skills/sigecap-[a-z0-9-]+$ ]]; then
      echo "El enlace $nombre apunta a otra ubicacion. Revisa el destino." >&2
      exit 1
    fi
    # Quita solo el enlace roto, sin recorrer ni tocar su destino.
    unlink "$enlace"
  elif [ -e "$enlace" ]; then
    echo "El destino $nombre esta ocupado. Conserva su contenido y resuelve el conflicto." >&2
    exit 1
  fi

  if ! ln -sn "../../.agents/skills/$nombre" "$enlace" ||
     [ ! -L "$enlace" ] || [ ! "$enlace" -ef "$dir" ]; then
    echo "No se pudo verificar un enlace simbolico para $nombre." >&2
    echo 'En Windows usa .agents/enlazar-claude.ps1 desde PowerShell si faltan permisos para crear enlaces nativos.' >&2
    exit 1
  fi
  echo "Enlazada: $nombre"
done
