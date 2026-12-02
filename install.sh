#!/usr/bin/env bash
# Installer for RAG Documenti (Linux / macOS)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==> Checking system prerequisites..."
MISSING_OPT=()
for cmd in tesseract pdftotext; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        MISSING_OPT+=("$cmd")
    fi
done

if [[ ${#MISSING_OPT[@]} -gt 0 ]]; then
    echo "WARNING: Optional OCR/PDF tools not found in PATH: ${MISSING_OPT[*]}"
    echo "Install Tesseract OCR (with Italian/English language packs) and Poppler for full PDF/image OCR support."
    echo "See docs/en/installation.md or docs/it/installazione.md for distro-specific commands."
fi

echo "==> Creating virtual environment (.venv) and installing dependencies..."
if command -v uv >/dev/null 2>&1; then
    uv venv .venv --python 3.11 || uv venv .venv
    uv pip install --python .venv/bin/python -e .
else
    PYTHON_BIN=""
    for candidate in python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1; then
            if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
                PYTHON_BIN="$candidate"
                break
            fi
        fi
    done
    if [[ -z "$PYTHON_BIN" ]]; then
        echo "Error: Python 3.11+ is required." >&2
        exit 1
    fi
    "$PYTHON_BIN" -m venv .venv
    .venv/bin/pip install --upgrade pip
    .venv/bin/pip install -e .
fi

mkdir -p data logs

echo "==> Running hardware probe..."
.venv/bin/python -m app.hardware_probe || true

if [[ ! -f config.auto.json ]]; then
    echo "==> Generating initial config.auto.json from detected hardware..."
    .venv/bin/python -c "from app.hardware_probe import apply_hardware_defaults; apply_hardware_defaults(overwrite=False)" || true
fi

chmod +x "$SCRIPT_DIR/start_rag.sh" "$SCRIPT_DIR/uninstall.sh" 2>/dev/null || true

echo ""
echo "Installation complete!"
echo "Start the application with:"
echo "  ./start_rag.sh"
echo "or directly via uvicorn:"
echo "  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000"
echo ""
echo "Then open http://127.0.0.1:8000 and set your Documents folder in Settings & Hardware."
