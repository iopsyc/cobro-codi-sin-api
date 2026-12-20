#!/usr/bin/env bash
# Detiene el servidor local iniciado con ./iniciar.sh
cd "$(dirname "$0")"
if [ -f datos/servidor.pid ] && kill -0 "$(cat datos/servidor.pid)" 2>/dev/null; then
  kill "$(cat datos/servidor.pid)" && echo "Servidor detenido."
else
  echo "No hay un servidor en marcha iniciado con ./iniciar.sh."
fi
rm -f datos/servidor.pid datos/puerto
