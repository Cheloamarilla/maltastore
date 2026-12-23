#!/usr/bin/env bash
# Backup de Postgres: ./scripts/backup.sh [DIR]   |   ./scripts/backup.sh --restore ARCHIVO
# Usa DATABASE_URL (nunca se imprime). Solo Postgres.
set -euo pipefail

url="${DATABASE_URL:-}"
[ -n "$url" ] || { echo "DATABASE_URL no está definida" >&2; exit 1; }
url="${url/postgresql+psycopg:/postgresql:}"
case "$url" in
  postgres://* | postgresql://*) ;;
  *) echo "DATABASE_URL no es Postgres: este script solo respalda Postgres" >&2; exit 1 ;;
esac
export DATABASE_URL="$url"

if [ "${1:-}" = "--restore" ]; then
  file="${2:-}"
  [ -f "$file" ] || { echo "Uso: $0 --restore ARCHIVO (no existe: '$file')" >&2; exit 1; }
  echo "Se va a ejecutar (SOBREESCRIBE la base de DATABASE_URL):"
  echo "  pg_restore --clean --if-exists --no-owner -d \"\$DATABASE_URL\" $file"
  read -r -p "Escribí 'yes' para continuar: " answer
  [ "$answer" = "yes" ] || { echo "Cancelado." >&2; exit 1; }
  pg_restore --clean --if-exists --no-owner -d "$DATABASE_URL" "$file"
  echo "Restauración terminada."
  exit 0
fi

dir="${1:-./backups}"
mkdir -p "$dir"
out="$dir/malta-$(date +%Y%m%d-%H%M%S).dump"
pg_dump --format=custom --file "$out" "$DATABASE_URL"
echo "Backup guardado en $out"
