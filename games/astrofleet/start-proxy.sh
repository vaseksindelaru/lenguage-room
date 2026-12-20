#!/usr/bin/env bash
# Arranca el servidor de AstroFleet (proxy Gemini del juego) para KRK-9.
# La clave se lee de ~/.english-bot/gemini.key y NUNCA se imprime.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
KEY_FILE="${GEMINI_KEY_FILE:-$HOME/.english-bot/gemini.key}"

if [ ! -s "$KEY_FILE" ]; then
    echo "Falta la clave de Gemini en $KEY_FILE" >&2
    exit 1
fi

export GEMINI_API_KEY="$(cat "$KEY_FILE")"
export GAME_AUTH_SECRET="${GAME_AUTH_SECRET:-astrofleet-secret-2026}"
export PORT="${PORT:-8080}"

cd "$DIR/proxy"
exec node server.js
