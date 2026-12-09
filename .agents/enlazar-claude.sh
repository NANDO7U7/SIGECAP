#!/usr/bin/env bash
# Enlaza las skills de SIGECAP para Claude Code en Linux y macOS.
set -euo pipefail
raiz="$(cd "$(dirname "$0")/.." && pwd)"
origen="$raiz/.agents/skills"
destino="$raiz/.claude/skills"
shopt -s nullglob
skills=("$origen"/*/SKILL.md)
if [ "${#skills[@]}" -eq 0 ]; then
  echo "No se encontraron skills en .agents/skills." >&2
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
    if [ -e "$enlace" ]; then
      echo "El enlace $nombre apunta a otra ubicacion. Revisa el destino." >&2
      exit 1
    fi
    # Quita solo el enlace roto, sin recorrer ni tocar su destino.
    unlink "$enlace"
  elif [ -e "$enlace" ]; then
    echo "El destino $nombre esta ocupado. Conserva su contenido y resuelve el conflicto." >&2
    exit 1
  fi

  ln -s "../../.agents/skills/$nombre" "$enlace"
  echo "Enlazada: $nombre"
done
