# Guida all'Installazione — RAG Documenti

Questa guida spiega come installare e configurare **RAG Documenti** su **Linux** (piattaforma principale), **macOS** e **Windows**, rilevando automaticamente l'hardware disponibile per scegliere il motore LLM ottimale (locale o Google Gemini).

---

## 1. Requisiti di Sistema

- **Python 3.11+**
- **`uv`** *(consigliato per creare `.venv` e installare dipendenze rapidamente; in alternativa `python3 -m venv` + `pip`)*
- **Tesseract OCR** con pacchetti lingua italiano e inglese (`ita`, `eng`)
- **Poppler** (`pdftotext` / `pdftoppm`)
- **Un motore LLM**:
  - **Locale (consigliato con GPU >= 4 GB VRAM):** `llama-server` (`llama.cpp`) oppure `ollama`
  - **Cloud (consigliato su sistemi solo CPU):** chiave API gratuita o a pagamento di **Google Gemini**

---

## 2. Installazione su Linux (Consigliata)

### Passo 1 — Dipendenze di sistema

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

### Passo 2 — Clonazione e installazione automatica

```bash
git clone https://github.com/Castore1977/rag-documenti.git
cd rag-documenti
./install.sh
```

Lo script `./install.sh`:
1. Verifica la presenza di `tesseract` e `pdftotext`.
2. Crea l'ambiente virtuale `.venv` e installa il pacchetto e tutte le dipendenze definite in `pyproject.toml`.
3. Crea le cartelle locali `data/` e `logs/`.
4. Esegue `app.hardware_probe` per generare un `config.auto.json` iniziale calibrato sul tuo hardware (se non esiste già).

---

## 3. Installazione su macOS

```bash
brew install git python@3.11 uv tesseract tesseract-lang poppler
git clone https://github.com/Castore1977/rag-documenti.git
cd rag-documenti
./install.sh
```

---

## 4. Installazione su Windows

Su Windows aprire **PowerShell**:

```powershell
winget install Git.Git
winget install Python.Python.3.11
winget install astral-sh.uv
winget install UB-Mannheim.TesseractOCR
winget install oschwartz10612.Poppler
```

> **Nota Windows:** durante l'installazione di Tesseract selezionare il pacchetto lingua **Italian (`ita`)** e verificare che `tesseract.exe` e `pdftotext.exe` siano nel `PATH` di sistema.

Quindi clonare il repository e creare l'ambiente virtuale:

```powershell
git clone https://github.com/Castore1977/rag-documenti.git
cd rag-documenti
uv venv .venv --python 3.11
.venv\Scripts\Activate.ps1
uv pip install -e .
```

Avvio su Windows:
```powershell
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

---

## 5. Auto-Rilevamento Hardware e Scelta dell'LLM

Il modulo `app.hardware_probe` ispeziona CPU, RAM, GPU/VRAM NVIDIA e strumenti installati:

```bash
.venv/bin/python -m app.hardware_probe
```

### Dimensionamento LLM per fascia di VRAM

| Fascia VRAM | Provider Consigliato | Modello Consigliato | Quantizzazione / Note |
| :--- | :--- | :--- | :--- |
| **`>= 16 GB`** | Locale (`llama-server` / `ollama`) | `qwen3-coder-30b` | `Q4_K_M` / `Q5_K_M`, `max_workers=2` |
| **`>= 7.5 GB` (es. 8 GB)** | Locale (`llama-server` / `ollama`) | `qwen3-8b` | `Q4_K_M`, `max_workers=1` |
| **`>= 4 GB`** | Locale (`llama-server` / `ollama`) | `qwen3-4b` | `Q4_K_M`, `max_workers=1` |
| **`Solo CPU (< 4 GB VRAM)`** | **Google Gemini API** | `gemini-2.5-flash` | Evita colli di bottiglia CPU su OCR + LLM |

### Opzione A — `llama-server` (`llama.cpp`)
```bash
llama-server \
  -m /percorso/modelli/qwen3-8b-q4_k_m.gguf \
  --host 127.0.0.1 --port 8081 \
  --ctx-size 8192 --n-gpu-layers 99
```
In **Impostazioni & Hardware** imposta:
- **Provider:** `local`
- **URL Server:** `http://127.0.0.1:8081/v1`
- **Modello:** `qwen3-8b` (o il nome del modello caricato)

*(Puoi anche esportare `LLAMA_START_SCRIPT=/percorso/tuo-script.sh` prima di eseguire `./start_rag.sh` per avviare automaticamente `llama-server` insieme alla Web UI.)*

### Opzione B — `ollama`
```bash
ollama pull qwen3:8b
ollama serve
```
In **Impostazioni & Hardware** imposta:
- **Provider:** `local`
- **URL Server:** `http://127.0.0.1:11434/v1`
- **Modello:** `qwen3:8b`

### Opzione C — Google Gemini API
Tutte le variabili d'ambiente supportano il prefisso `RAG_` (vedi `.env.example`):
```bash
export RAG_LLM_PROVIDER="gemini"
export RAG_GEMINI_API_KEY="la-tua-chiave-api"
export RAG_GEMINI_MODEL="gemini-2.5-flash"
```
Oppure inserisci la chiave direttamente nel tab **Impostazioni & Hardware** dell'interfaccia Web (salvata localmente in `config.auto.json`, escluso da Git).

---

## 6. Verifica e Disinstallazione

Per eseguire la suite di test completa (installando le dipendenze `dev`):
```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

Per rimuovere l'ambiente virtuale e le cache mantenendo intatti documenti, database e configurazione:
```bash
./uninstall.sh
```
