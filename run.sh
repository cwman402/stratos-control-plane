#!/usr/bin/env bash
# Start the Stratos control plane.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

# Pick a Python interpreter: $PYTHON, a local virtualenv, or system python3.
if [[ -n "${PYTHON:-}" ]]; then
  PY="$PYTHON"
elif [[ -x "${HERE}/.venv/bin/python" ]]; then
  PY="${HERE}/.venv/bin/python"
elif [[ -x "${HERE}/venv/bin/python" ]]; then
  PY="${HERE}/venv/bin/python"
else
  PY="$(command -v python3 || true)"
fi
if [[ -z "$PY" || ! -x "$PY" ]]; then
  echo "Python 3 was not found. Install Python 3.10+ and run: pip install -r requirements.txt" >&2
  exit 1
fi

HOST="${STRATOS_HOST:-127.0.0.1}"
PORT="${STRATOS_PORT:-8080}"
DATA_DIR="${STRATOS_DATA_DIR:-${HERE}/data}"
mkdir -p "$DATA_DIR"

# Pre-flight: give a useful message if the port is already taken instead of a
# raw uvicorn "address already in use" traceback.
if "$PY" - "$HOST" "$PORT" <<'PY'
import socket, sys
host = sys.argv[1]
port = int(sys.argv[2])
target = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(0.6)
try:
    in_use = s.connect_ex((target, port)) == 0
finally:
    s.close()
sys.exit(0 if in_use else 1)
PY
then
  HEALTH="$(curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null || true)"
  if [[ "$HEALTH" == *'"name":"Stratos"'* ]]; then
    echo "Stratos is already running on http://127.0.0.1:${PORT} — nothing to start."
  else
    echo "Port ${PORT} is already in use by another process."
  fi
  echo
  echo "Open:          http://127.0.0.1:${PORT}"
  echo "Restart:       kill \"\$(cat \"${DATA_DIR}/server.pid\")\" 2>/dev/null; sleep 1; ./run.sh"
  echo "Second copy:   STRATOS_PORT=$((PORT + 1)) STRATOS_DATA_DIR=${HERE}/data-$((PORT + 1)) ./run.sh"
  exit 1
fi

echo $$ > "${DATA_DIR}/server.pid"

echo "Starting Stratos on http://${HOST}:${PORT}"
echo "Admin password: ${DATA_DIR}/admin-password.txt"
exec "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" "$@"
