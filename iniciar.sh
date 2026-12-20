#!/usr/bin/env bash
# Arranca el cobro directo en local. Uso: ./iniciar.sh [puerto]
cd "$(dirname "$0")"
PUERTO="${1:-8765}"
echo "$PUERTO" > datos/puerto
echo $$ > datos/servidor.pid
exec python3 servidor.py --puerto "$PUERTO" --host "${HOST:-127.0.0.1}"
