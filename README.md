# RAG Documenti — Local Intelligent Document Archive (OCR + Hybrid RAG + NL-to-SQL)

> **[Leggi in Italiano](README.it.md)** | **Platform:** Linux (Primary) & Windows / macOS | **License:** GPL-3.0-or-later

**Direct Downloads (Latest Release):**
- **[Download Complete Manual — English (PDF)](https://github.com/Castore1977/rag-documenti/releases/latest/download/Manual_EN.pdf)**
- **[Scarica Manuale Completo — Italiano (PDF)](https://github.com/Castore1977/rag-documenti/releases/latest/download/Manuale_IT.pdf)**
- **[All Release Assets (`.tar.gz`, PDFs)](https://github.com/Castore1977/rag-documenti/releases/latest)**

---

## What It Is

**RAG Documenti** is a privacy-first, local-first intelligent document archive and query engine built with **FastAPI, SQLite (FTS5 + vector embeddings via FastEmbed), Tesseract OCR, PyMuPDF**, and an integrated **Web UI**.

It indexes your existing documents folder **in-place without modifying or renaming your original files**, extracts structured metadata (category, dates, amounts, expiration dates, beneficiary, tags), detects SHA-256 duplicates, and lets you ask natural-language questions using either a **local LLM (`llama-server` / Ollama)** or **Google Gemini API**.

### Key Highlights
- **Hybrid Query Engine (NL-to-SQL + Hybrid RAG):** Analytical questions (*"How much did I spend on utilities in 2024?"*, *"Which documents expire in the next 60 days?"*) are translated into safe read-only SQLite `SELECT` queries; semantic questions use hybrid FTS5 + cosine vector search with source citations.
- **Multi-Format Extraction & OCR:** Supports native PDFs, scanned PDFs/images (via Tesseract OCR), `.docx`, `.odt`, `.rtf`, and plain text files.
- **Privacy-First by Design:** Strictly excludes sensitive files (`psw_*`, `*password*`, `.env`, hidden files, `.gddoc`, archives, symlinks escaping the source folder) from both indexing and LLM prompts. Everything is stored in a single local SQLite database (`data/rag_documenti.db`).
- **Auto Hardware Profiling:** Built-in `hardware_probe` inspects CPU, RAM, NVIDIA GPU/VRAM, and local tools (`tesseract`, `pdftotext`, `llama-server`, `ollama`) to recommend the optimal LLM provider and model size.
- **Duplicate Management & CSV Export:** Finds exact SHA-256 duplicates across folders (with dry-run CLI `cleanup_duplicates.py` and Web UI trash support) and exports filtered metadata to CSV.

---

## Documentation

Read directly on GitHub or download the complete **PDF Manuals** from the direct links at the top:

- **English:** [Installation Guide](docs/en/installation.md) · [User Guide](docs/en/user-guide.md)
- **Italiano:** [Guida all'Installazione](docs/it/installazione.md) · [Guida all'Uso](docs/it/guida-uso.md)

---

## Quick Start (Linux)

1. **Install system dependencies:**
   - **Arch / CachyOS:**
     ```bash
     sudo pacman -S --needed python tesseract tesseract-data-ita tesseract-data-eng poppler uv
     ```
   - **Debian / Ubuntu:**
     ```bash
     sudo apt update && sudo apt install -y python3.11 python3.11-venv tesseract-ocr tesseract-ocr-ita poppler-utils
     curl -LsSf https://astral.sh/uv/install.sh | sh
     ```
2. **Clone and run the installer:**
   ```bash
   git clone https://github.com/Castore1977/rag-documenti.git
   cd rag-documenti
   ./install.sh
   ```
3. **Launch the Web UI:**
   ```bash
   ./start_rag.sh
   ```
   Open **http://127.0.0.1:8000**, go to **Settings & Hardware**, set your documents folder (`source_dir`), and choose either your local LLM (`llama-server` / `ollama`) or Google Gemini API.

*(For **Windows** setup instructions, see the [Installation Guide](docs/en/installation.md#windows-setup).)*
