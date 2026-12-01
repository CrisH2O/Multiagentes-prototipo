#!/bin/bash
# Arranca el servidor Python y abre el ejecutable 3D de Campo3D.
#
# Uso: doble clic en este archivo (o en Terminal: ./iniciar_campo3d.command)
# Al cerrar el juego se detiene el servidor.

set -u

RAIZ="$(cd "$(dirname "$0")" && pwd)"
APP="$RAIZ/escenario/Builds/Campo3D.app"
PYTHON="$RAIZ/.venv/bin/python"
SERVIDOR_PY="$RAIZ/Agentes/agentesPrueba.py"
LOG="/tmp/campo3d_servidor.log"
VIVO_PY="$RAIZ/Agentes/servidor_vivo.py"
LOG_VIVO="/tmp/campo3d_vivo.log"

if [ ! -x "$PYTHON" ]; then
    echo "No se encontro $PYTHON. Corre: uv sync"
    exit 1
fi

if [ ! -d "$APP" ]; then
    echo "No se encontro el ejecutable en $APP"
    echo "Compilalo desde Unity: Herramientas > Campo 3D > Construir macOS"
    exit 1
fi

# Matar instancias viejas del servidor (evita el puerto ocupado)
pkill -f "Agentes/agentesPrueba.py" 2>/dev/null
sleep 1

echo "Iniciando servidor Python..."
"$PYTHON" "$SERVIDOR_PY" >"$LOG" 2>&1 &
SERVIDOR=$!

# Esperar a que el puerto responda (maximo 15 s)
for _ in $(seq 1 30); do
    if curl -s -m 1 http://127.0.0.1:5057/ >/dev/null 2>&1; then
        break
    fi
    sleep 0.5
done

# API en vivo (5058): es la que usa el juego. Si ya esta corriendo (por
# ejemplo, para OpenClaw o el dashboard) se usa esa y no se detiene al salir.
VIVO=""
if ! curl -s -m 1 http://127.0.0.1:5058/salud >/dev/null 2>&1; then
    echo "Iniciando API en vivo..."
    "$PYTHON" "$VIVO_PY" >"$LOG_VIVO" 2>&1 &
    VIVO=$!
    for _ in $(seq 1 20); do
        curl -s -m 1 http://127.0.0.1:5058/salud >/dev/null 2>&1 && break
        sleep 0.5
    done
    kill -0 "$VIVO" 2>/dev/null || cat "$LOG_VIVO"
fi

echo "Abriendo Campo3D..."
"$APP/Contents/MacOS/escenario"

[ -n "$VIVO" ] && kill "$VIVO" 2>/dev/null
kill "$SERVIDOR" 2>/dev/null
wait "$SERVIDOR" 2>/dev/null

echo "Listo."
