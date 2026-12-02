# RAG Documenti — Archivio Documentale Intelligente Locale (OCR + RAG Ibrido + NL-to-SQL)

> **[Read in English](README.md)** | **Piattaforma:** Linux (Principale) & Windows / macOS | **Licenza:** GPL-3.0-or-later

**Download Diretti (Ultima Release):**
- **[Scarica Manuale Completo — Italiano (PDF)](https://github.com/Castore1977/rag-documenti/releases/latest/download/Manuale_IT.pdf)**
- **[Download Complete Manual — English (PDF)](https://github.com/Castore1977/rag-documenti/releases/latest/download/Manual_EN.pdf)**
- **[Tutti i file della Release (`.tar.gz`, PDF)](https://github.com/Castore1977/rag-documenti/releases/latest)**

---

## Cos'è RAG Documenti

**RAG Documenti** è un archivio documentale intelligente **locale e orientato alla privacy**, costruito con **FastAPI, SQLite (FTS5 + embeddings vettoriali via FastEmbed), Tesseract OCR, PyMuPDF** e un'**interfaccia Web** integrata.

Indicizza la tua cartella documenti **sul posto senza mai modificare o rinominare i file originali**, estrae metadati strutturati (categoria, date, importi, scadenze, beneficiario, tag), individua duplicati SHA-256 e ti permette di interrogare l'archivio in linguaggio naturale usando un **LLM locale (`llama-server` / Ollama)** oppure **Google Gemini API**.

### Punti di Forza
- **Motore di Query Ibrido (NL-to-SQL + RAG Ibrido):** Le domande analitiche (*"Quanto ho speso di bollette nel 2024?"*, *"Quali documenti scadono nei prossimi 60 giorni?"*) vengono tradotte in query SQLite `SELECT` sicure in sola lettura; le domande semantiche usano ricerca ibrida FTS5 + vettoriale con citazione delle fonti.
- **Estrazione Multi-Formato & OCR:** Supporta PDF nativi, PDF scansionati e immagini (via Tesseract OCR), `.docx`, `.odt`, `.rtf` e file di testo.
- **Privacy al Primo Posto:** Esclude automaticamente i file sensibili (`psw_*`, `*password*`, `.env`, file nascosti, `.gddoc`, archivi, symlink esterni) sia dalla scansione sia dall'invio all'LLM. Tutto risiede in un unico database SQLite locale (`data/rag_documenti.db`).
- **Auto-Rilevamento Hardware:** Il modulo `hardware_probe` analizza CPU, RAM, GPU/VRAM NVIDIA e strumenti locali (`tesseract`, `pdftotext`, `llama-server`, `ollama`) per consigliare il provider e il modello LLM ottimali.
- **Gestione Duplicati ed Export CSV:** Rileva duplicati esatti tramite hash SHA-256 tra cartelle diverse (con CLI `cleanup_duplicates.py` in dry-run e pulizia nel cestino da Web UI) ed esporta i metadati filtrati in CSV.

---

## Documentazione

Puoi leggere le guide qui su GitHub oppure scaricare i **Manuali PDF completi** dai link diretti in cima alla pagina:

- **Italiano:** [Guida all'Installazione](docs/it/installazione.md) · [Guida all'Uso](docs/it/guida-uso.md)
- **English:** [Installation Guide](docs/en/installation.md) · [User Guide](docs/en/user-guide.md)

---

## Avvio Rapido (Linux)

1. **Installa le dipendenze di sistema:**
   - **Arch / CachyOS:**
     ```bash
     sudo pacman -S --needed python tesseract tesseract-data-ita tesseract-data-eng poppler uv
     ```
   - **Debian / Ubuntu:**
     ```bash
     sudo apt update && sudo apt install -y python3.11 python3.11-venv tesseract-ocr tesseract-ocr-ita poppler-utils
     curl -LsSf https://astral.sh/uv/install.sh | sh
     ```
2. **Clona il repository ed esegui l'installer:**
   ```bash
   git clone https://github.com/Castore1977/rag-documenti.git
   cd rag-documenti
   ./install.sh
   ```
3. **Avvia l'interfaccia Web:**
   ```bash
   ./start_rag.sh
   ```
   Apri **http://127.0.0.1:8000**, entra nel tab **Impostazioni & Hardware**, imposta la tua cartella documenti (`source_dir`) e scegli tra LLM locale (`llama-server` / `ollama`) o Google Gemini API.

*(Per le istruzioni su **Windows**, consulta la [Guida all'Installazione](docs/it/installazione.md#installazione-su-windows).)*
