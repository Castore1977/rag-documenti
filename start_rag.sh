#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

LLAMA_SCRIPT="${LLAMA_START_SCRIPT:-}"
LLAMA_URL="${LLAMA_URL:-http://127.0.0.1:8081}"
APP_HOST="${APP_HOST:-127.0.0.1}"
APP_PORT="${APP_PORT:-8000}"
APP_URL="http://${APP_HOST}:${APP_PORT}"

mkdir -p "$SCRIPT_DIR/logs"

LLAMA_PID=""
UVICORN_PID=""

cleanup() {
  echo ""
  echo "Arresto dei servizi in corso..."
  if [[ -n "$UVICORN_PID" ]] && kill -0 "$UVICORN_PID" 2>/dev/null; then
    kill "$UVICORN_PID" 2>/dev/null || true
    wait "$UVICORN_PID" 2>/dev/null || true
  fi
  if [[ -n "$LLAMA_PID" ]] && kill -0 "$LLAMA_PID" 2>/dev/null; then
    kill "$LLAMA_PID" 2>/dev/null || true
    wait "$LLAMA_PID" 2>/dev/null || true
  fi
  echo "Chiusura completata."
}
trap cleanup EXIT INT TERM

wait_for_http() {
  local url="$1"
  local label="$2"
  local max_wait="${3:-45}"
  local elapsed=0
  while (( elapsed < max_wait )); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
    elapsed=$((elapsed + 1))
  done
  echo "ATTENZIONE: $label non ha risposto su $url entro ${max_wait}s." >&2
  return 1
}

# 1. Avvia llama-server solo se non è già attivo
if curl -fsS "${LLAMA_URL}/health" >/dev/null 2>&1 || curl -fsS "${LLAMA_URL}/v1/models" >/dev/null 2>&1; then
  echo "[1/3] llama-server è già attivo su ${LLAMA_URL}."
elif [[ -n "$LLAMA_SCRIPT" && -x "$LLAMA_SCRIPT" ]]; then
  echo "[1/3] Avvio llama-server tramite ${LLAMA_SCRIPT}..."
  "$LLAMA_SCRIPT" > "$SCRIPT_DIR/logs/llama-server.log" 2>&1 &
  LLAMA_PID=$!
  if wait_for_http "${LLAMA_URL}/health" "llama-server" 60; then
    echo "      llama-server pronto su ${LLAMA_URL}."
  else
    echo "      Controlla logs/llama-server.log se usi il provider locale."
  fi
else
  echo "[1/3] Nessuno script LLAMA_START_SCRIPT configurato: avvio senza llama-server (usa Gemini dalle Impostazioni o avvia llama-server / Ollama separatamente)."
fi

# 2. Avvia FastAPI (Uvicorn)
if [[ ! -x "$SCRIPT_DIR/.venv/bin/uvicorn" ]]; then
  echo "Errore: .venv/bin/uvicorn non trovato. Esegui prima ./install.sh (vedi docs/it/installazione.md)." >&2
  exit 1
fi

echo "[2/3] Avvio RAG Documenti su ${APP_URL}..."
"$SCRIPT_DIR/.venv/bin/uvicorn" app.main:app --host "$APP_HOST" --port "$APP_PORT" &
UVICORN_PID=$!

if wait_for_http "${APP_URL}/api/health" "RAG Documenti" 30; then
  echo "[3/3] Apertura interfaccia web: ${APP_URL}"
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$APP_URL" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then
    open "$APP_URL" >/dev/null 2>&1 &
  fi
else
  echo "Errore: il server web non è partito correttamente." >&2
  exit 1
fi

echo ""
echo "RAG Documenti attivo su ${APP_URL}. Premi Ctrl+C per chiudere tutto."
wait "$UVICORN_PID"
