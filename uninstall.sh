#!/usr/bin/env bash
# Clean uninstaller for RAG Documenti (keeps your documents, SQLite DB and config untouched)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==> Removing Python virtual environment (.venv) and caches..."
rm -rf "$SCRIPT_DIR/.venv" \
       "$SCRIPT_DIR/.pytest_cache" \
       "$SCRIPT_DIR/rag_documenti.egg-info" \
       "$SCRIPT_DIR/logs"

find "$SCRIPT_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

echo ""
echo "RAG Documenti virtual environment removed."
echo "Note: Your documents, data/rag_documenti.db, and config.auto.json were preserved."
echo "Remove data/ and config.auto.json manually if you also want to erase your local index and settings."
