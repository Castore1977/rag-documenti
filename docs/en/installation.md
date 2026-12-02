# Installation Guide — RAG Documenti

This guide explains how to install and configure **RAG Documenti** on **Linux** (primary platform), **macOS**, and **Windows**, automatically profiling your hardware to choose the optimal LLM backend (local or Google Gemini).

---

## 1. System Requirements

- **Python 3.11+**
- **`uv`** *(recommended for fast `.venv` creation and installs; standard `python3 -m venv` + `pip` is also supported)*
- **Tesseract OCR** with Italian and English language packs (`ita`, `eng`)
- **Poppler** (`pdftotext` / `pdftoppm`)
- **An LLM backend**:
  - **Local (recommended with GPU >= 4 GB VRAM):** `llama-server` (`llama.cpp`) or `ollama`
  - **Cloud (recommended for CPU-only machines):** a **Google Gemini API** key

---

## 2. Linux Setup (Recommended)

### Step 1 — System dependencies

**Arch Linux / CachyOS / Manjaro:**
```bash
sudo pacman -S --needed git python tesseract tesseract-data-ita tesseract-data-eng poppler uv
```

**Debian / Ubuntu / Mint:**
```bash
sudo apt update
sudo apt install -y git python3.11 python3.11-venv tesseract-ocr tesseract-ocr-ita tesseract-ocr-eng poppler-utils
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Fedora:**
```bash
sudo dnf install -y git python3.11 tesseract tesseract-langpack-ita tesseract-langpack-eng poppler-utils
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### Step 2 — Clone and run the installer

```bash
git clone https://github.com/Castore1977/rag-documenti.git
cd rag-documenti
./install.sh
```

The `./install.sh` script will:
1. Check for `tesseract` and `pdftotext`.
2. Create `.venv` and install the package and all dependencies from `pyproject.toml`.
3. Create local `data/` and `logs/` directories.
4. Run `app.hardware_probe` to generate an initial `config.auto.json` tailored to your hardware (if not already present).

---

## 3. macOS Setup

```bash
brew install git python@3.11 uv tesseract tesseract-lang poppler
git clone https://github.com/Castore1977/rag-documenti.git
cd rag-documenti
./install.sh
```

---

## 4. Windows Setup

Open **PowerShell** and install prerequisites:

```powershell
winget install Git.Git
winget install Python.Python.3.11
winget install astral-sh.uv
winget install UB-Mannheim.TesseractOCR
winget install oschwartz10612.Poppler
```

> **Windows note:** During Tesseract installation, select the **Italian (`ita`)** language pack and ensure `tesseract.exe` and `pdftotext.exe` are added to your system `PATH`.

Clone the repository and create the virtual environment:

```powershell
git clone https://github.com/Castore1977/rag-documenti.git
cd rag-documenti
uv venv .venv --python 3.11
.venv\Scripts\Activate.ps1
uv pip install -e .
```

Start the server on Windows:
```powershell
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

---

## 5. Hardware Profiling & LLM Backend Selection

Run the built-in hardware probe to inspect CPU, RAM, NVIDIA GPU/VRAM, and local tools:

```bash
.venv/bin/python -m app.hardware_probe
```

### Recommended LLM by VRAM Tier

| VRAM Tier | Recommended Provider | Recommended Model | Quantization / Notes |
| :--- | :--- | :--- | :--- |
| **`>= 16 GB`** | Local (`llama-server` / `ollama`) | `qwen3-coder-30b` | `Q4_K_M` / `Q5_K_M`, `max_workers=2` |
| **`>= 7.5 GB` (e.g. 8 GB)** | Local (`llama-server` / `ollama`) | `qwen3-8b` | `Q4_K_M`, `max_workers=1` |
| **`>= 4 GB`** | Local (`llama-server` / `ollama`) | `qwen3-4b` | `Q4_K_M`, `max_workers=1` |
| **`CPU-only (< 4 GB VRAM)`** | **Google Gemini API** | `gemini-2.5-flash` | Avoids CPU bottlenecks during OCR + LLM |

### Option A — `llama-server` (`llama.cpp`)
```bash
llama-server \
  -m /path/to/models/qwen3-8b-q4_k_m.gguf \
  --host 127.0.0.1 --port 8081 \
  --ctx-size 8192 --n-gpu-layers 99
```
In **Settings & Hardware**, set:
- **Provider:** `local`
- **Server URL:** `http://127.0.0.1:8081/v1`
- **Model:** `qwen3-8b` (or your loaded model name)

*(You can also export `LLAMA_START_SCRIPT=/path/to/your-script.sh` before running `./start_rag.sh` to start `llama-server` automatically alongside the Web UI.)*

### Option B — `ollama`
```bash
ollama pull qwen3:8b
ollama serve
```
In **Settings & Hardware**, set:
- **Provider:** `local`
- **Server URL:** `http://127.0.0.1:11434/v1`
- **Model:** `qwen3:8b`

### Option C — Google Gemini API
All environment variables use the `RAG_` prefix (see `.env.example`):
```bash
export RAG_LLM_PROVIDER="gemini"
export RAG_GEMINI_API_KEY="your-api-key"
export RAG_GEMINI_MODEL="gemini-2.5-flash"
```
Alternatively, enter your API key in the **Settings & Hardware** tab (saved locally to `config.auto.json`, which is ignored by Git).

---

## 6. Running Tests & Uninstalling

To run the full test suite (after installing `dev` extras):
```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

To remove the virtual environment and caches while keeping your documents, database, and configuration untouched:
```bash
./uninstall.sh
```
