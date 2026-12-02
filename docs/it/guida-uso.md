# Guida all'Uso — RAG Documenti

Questa guida illustra come avviare **RAG Documenti**, indicizzare la tua cartella documenti in sicurezza, eseguire ricerche ibride, gestire duplicati e fare backup del database locale.

---

## 1. Avvio dell'Applicazione

### Linux / macOS
```bash
./start_rag.sh
```
Lo script:
1. Controlla se un server `llama-server` è già attivo su `http://127.0.0.1:8081` (o avvia lo script indicato in `LLAMA_START_SCRIPT` se configurato).
2. Avvia FastAPI (`uvicorn`) su `http://127.0.0.1:8000`.
3. Apre automaticamente il browser sulla Web UI.

In alternativa, avvio diretto senza wrapper:
```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Primo avvio — Configura la Cartella Documenti
Al primo accesso su **http://127.0.0.1:8000**:
1. Apri il tab **Impostazioni & Hardware**.
2. Imposta **`source_dir`** sul percorso della tua cartella documenti (es. `/home/utente/Documenti`).
3. Verifica il provider LLM (**Locale** o **Gemini**) e salva.
4. Avvia la prima scansione.

> **Garanzia di non-distruttività:** durante la scansione, RAG Documenti **non modifica, non sposta e non rinomina mai** i tuoi file originali.

---

## 2. Sezioni della Web UI

### Tab 1 — Chat & Ricerca
Poni domande in linguaggio naturale sui tuoi documenti. Il motore classifica automaticamente l'intento:
- **Modalità SQL (`NL-to-SQL`):** usata per domande quantitative, totali, date, elenchi o scadenze (es. *"Quanto ho speso di bollette nel 2024?"*, *"Quali documenti scadono nei prossimi 60 giorni?"*). Genera ed esegue una query SQLite `SELECT` in sola lettura, mostrabile cliccando su *Mostra query SQL generata*.
- **Modalità RAG Ibrido:** usata per domande semantiche e descrittive. Combina ricerca full-text **SQLite FTS5** e similarità vettoriale (**FastEmbed**) e restituisce una risposta sintetica con le citazioni dei documenti fonte.
- **Filtri opzionali:** puoi restringere la ricerca per **Categoria**, **Anno** o **Persona**.

### Tab 2 — Archivio Documenti
- Esplora tutti i documenti indicizzati con filtri per categoria, stato (`ok`, `needs_review`, `error`), ricerca testuale e ordinamento.
- Modifica manualmente metadati estratti (categoria, tag, titolo parlante, date, importo, beneficiario, persona).
- Apri il file originale direttamente nel visualizzatore di sistema o esporta l'archivio filtrato in **CSV**.

### Tab 3 — Manutenzione & Duplicati
- Avvia scansioni incrementali (rielabora solo file nuovi o modificati) o forzate, oppure riprova solo i file in stato `needs_review`.
- Visualizza i **gruppi di duplicati esatti (SHA-256)** rilevati tra sottocartelle diverse.
- Sposta nel cestino i singoli duplicati o esegui la pulizia automatica mantenendo 1 sola copia per gruppo.

### Tab 4 — Impostazioni & Hardware
- Visualizza il profilo hardware rilevato (CPU, RAM, GPU/VRAM, stato `tesseract`/`pdftotext`/`llama-server`/`ollama`).
- Modifica `source_dir`, provider LLM, URL server locale, modello, chiave Gemini API, lingue OCR (`ita+eng`) e numero di worker.

---

## 3. Regole di Privacy ed Esclusione Automatica

Per proteggere i tuoi dati sensibili, RAG Documenti applica una difesa in profondità (sia durante la scansione sia prima di qualsiasi chiamata all'LLM):
- **Nomi/percorsi esclusi:** file o cartelle contenenti `psw_`, `password`, `.git`, `__pycache__`, `node_modules`.
- **File e cartelle nascosti:** qualsiasi file o cartella che inizia con `.` (es. `.env`) all'interno di `source_dir`.
- **Estensioni escluse:** `.gddoc`, `.zip`, `.novabackup`, `.awp`, `.pdt`, `.pages`, `.exe`, `.dll`, `.bin`, `.tmp`.
- **Sicurezza percorsi:** i symlink che puntano al di fuori di `source_dir` vengono bloccati automaticamente.

---

## 4. Pulizia Duplicati da Riga di Comando

Puoi controllare e ripulire i duplicati anche da terminale con `cleanup_duplicates.py`:

```bash
# 1. Anteprima sicura (dry-run: non elimina nulla)
.venv/bin/python cleanup_duplicates.py

# 2. Applica la pulizia (sposta i duplicati nel cestino di sistema via gio trash e aggiorna il DB)
.venv/bin/python cleanup_duplicates.py --apply
```
Per ogni gruppo duplicato, lo script conserva automaticamente la copia migliore (preferendo i file senza suffissi tipo `(1)` o `copia` e con percorso più breve).

---

## 5. Backup e Ripristino

Tutto l'indice, i metadati estratti, gli hash SHA-256 e gli embeddings vettoriali risiedono in un **unico file SQLite**, mentre le impostazioni utente risiedono in `config.auto.json`:
- **Database:** `data/rag_documenti.db`
- **Configurazione:** `config.auto.json`

### Backup
Ferma l'applicazione e copia i due file:
```bash
mkdir -p backup
cp data/rag_documenti.db "backup/rag_documenti_$(date +%Y%m%d).db"
cp config.auto.json "backup/config.auto_$(date +%Y%m%d).json" 2>/dev/null || true
```

### Ripristino su un altro PC
```bash
mkdir -p data
cp backup/rag_documenti_YYYYMMDD.db data/rag_documenti.db
./start_rag.sh
```
Dopo il ripristino, verifica nel tab **Impostazioni & Hardware** che `source_dir` punti alla cartella documenti della nuova macchina.
