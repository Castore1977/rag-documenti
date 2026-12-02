# User Guide — RAG Documenti

This guide covers launching **RAG Documenti**, safely indexing your documents folder, running hybrid queries, managing duplicates, and backing up your local archive.

---

## 1. Starting the Application

### Linux / macOS
```bash
./start_rag.sh
```
The launch script will:
1. Check if `llama-server` is already running on `http://127.0.0.1:8081` (or launch `LLAMA_START_SCRIPT` if configured).
2. Start FastAPI (`uvicorn`) on `http://127.0.0.1:8000`.
3. Open the Web UI in your default browser.

Or start directly with `uvicorn`:
```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### First Run — Configure Your Documents Folder
On first visit to **http://127.0.0.1:8000**:
1. Open the **Settings & Hardware** tab.
2. Set **`source_dir`** to your documents directory (e.g. `/home/user/Documents`).
3. Verify your LLM provider (**Local** or **Gemini**) and save.
4. Trigger your initial scan.

> **Non-destructive guarantee:** During scanning, RAG Documenti **never modifies, moves, or renames** your original files.

---

## 2. Web UI Overview

### Tab 1 — Chat & Search
Ask natural-language questions about your archive. The query engine automatically classifies intent:
- **SQL Mode (`NL-to-SQL`):** Used for analytical queries, sums, counts, dates, lists, or expirations (e.g. *"How much did I pay for utilities in 2024?"*, *"Which documents expire in the next 60 days?"*). Generates and executes a safe read-only SQLite `SELECT` query, inspectable via *Show generated SQL query*.
- **Hybrid RAG Mode:** Used for semantic and descriptive questions. Combines **SQLite FTS5** full-text search with **FastEmbed** vector cosine similarity and returns a synthesized answer with source citations.
- **Optional Scope Filters:** Narrow down queries by **Category**, **Year**, or **Person**.

### Tab 2 — Document Archive
- Browse all indexed documents with category, status (`ok`, `needs_review`, `error`), text search, and sorting filters.
- Manually edit extracted metadata (category, tags, title, dates, amount, beneficiary, person).
- Open original files in your system viewer or export filtered records to **CSV**.

### Tab 3 — Maintenance & Duplicates
- Run incremental scans (re-processes only new or modified files), full rescans, or retry only `needs_review` items.
- Inspect **exact SHA-256 duplicate groups** across subdirectories.
- Move individual duplicates to Trash or clean up all duplicates while preserving 1 copy per group.

### Tab 4 — Settings & Hardware
- View your detected hardware profile (CPU, RAM, GPU/VRAM, and `tesseract`/`pdftotext`/`llama-server`/`ollama` availability).
- Configure `source_dir`, LLM provider, local server URL, model, Gemini API key, OCR languages (`ita+eng`), and worker count.

---

## 3. Privacy & Automatic Exclusion Rules

To protect sensitive data, RAG Documenti enforces defense-in-depth exclusions during both filesystem scanning and LLM extraction:
- **Excluded path/filename patterns:** any file or folder matching `psw_`, `password`, `.git`, `__pycache__`, `node_modules`.
- **Hidden files/folders:** any file or directory starting with `.` (e.g. `.env`) inside `source_dir`.
- **Excluded extensions:** `.gddoc`, `.zip`, `.novabackup`, `.awp`, `.pdt`, `.pages`, `.exe`, `.dll`, `.bin`, `.tmp`.
- **Path safety:** symlinks pointing outside `source_dir` are automatically blocked.

---

## 4. Duplicate Cleanup CLI

You can also inspect and clean up SHA-256 duplicates from the command line using `cleanup_duplicates.py`:

```bash
# 1. Safe preview (dry-run: deletes nothing)
.venv/bin/python cleanup_duplicates.py

# 2. Apply cleanup (moves duplicates to system Trash via gio trash and updates SQLite)
.venv/bin/python cleanup_duplicates.py --apply
```
For each duplicate group, the script automatically keeps the cleanest copy (preferring files without `(1)` / `copia` suffixes and shorter paths).

---

## 5. Backup & Restore

Your entire structured index, extracted metadata, SHA-256 hashes, and vector embeddings live in a **single SQLite file**, while user preferences live in `config.auto.json`:
- **Database:** `data/rag_documenti.db`
- **Configuration:** `config.auto.json`

### Backup
Stop the app and copy both files:
```bash
mkdir -p backup
cp data/rag_documenti.db "backup/rag_documenti_$(date +%Y%m%d).db"
cp config.auto.json "backup/config.auto_$(date +%Y%m%d).json" 2>/dev/null || true
```

### Restore on Another Machine
```bash
mkdir -p data
cp backup/rag_documenti_YYYYMMDD.db data/rag_documenti.db
./start_rag.sh
```
After restoring, check the **Settings & Hardware** tab to ensure `source_dir` points to the documents folder on the new machine.
