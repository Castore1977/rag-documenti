"""UAT Step 1 - Suite di test End-to-End (E2E) completa per RAG Documenti.

Verifica l'intero ciclo di vita:
1. Creazione alberatura cartelle e file realistici (PDF nativo con fitz, PNG con Pillow,
   esclusi .gddoc e pattern psw_, duplicati esatti).
2. Scansione completa tramite BackgroundScanner:
   - Integrità degli originali su disco (nessuna modifica o rinomina).
   - Registrazione corretta degli esclusi nei log e assenza da documents.
   - Seconda scansione incrementale con 0 rielaborazioni.
3. Query analitica SQL ("Quanto ho pagato di alimenti nel 2024?").
4. Query semantica RAG con citazioni.
5. Rilevamento duplicati tramite /api/duplicates.
6. Esportazione CSV per anno tramite /api/export/csv?year=2024.
7. Disponibilità della Web UI tramite GET /.
"""

import csv
import io
import json
from pathlib import Path
from unittest.mock import patch

import fitz  # PyMuPDF
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.db import Database
from app.embeddings import EmbeddingService
from app.extractor import compute_sha256
from app.llm_provider import LLMProvider
from app.main import app
from app.models import DocumentExtraction
from app.query_engine import QueryEngine
from app.scanner import BackgroundScanner


@pytest.fixture
def uat_environment(tmp_path: Path):
    """Prepara l'ambiente di test E2E con directory temporanea e file realistici."""
    source_dir = tmp_path / "archivio_documenti"
    source_dir.mkdir(parents=True, exist_ok=True)

    # 1. Creazione sottocartelle
    alimenti_dir = source_dir / "Alimenti" / "2024"
    casa_dir = source_dir / "Casa"
    identita_dir = source_dir / "Documenti identità"
    psw_privato_dir = source_dir / "psw_privato"

    for d in [alimenti_dir, casa_dir, identita_dir, psw_privato_dir]:
        d.mkdir(parents=True, exist_ok=True)

    # 2. Generazione PDF nativo con fitz (PyMuPDF)
    pdf_path = alimenti_dir / "bonifico_alimenti_maggio_2024.pdf"
    doc = fitz.open()
    page = doc.new_page()
    pdf_text = (
        "RICEVUTA BONIFICO BANCARIO - ASSEGNO DI MANTENIMENTO\n"
        "Data operazione: 2024-05-12\n"
        "Beneficiario: Laura Bianchi\n"
        "Causale: Pagamento alimenti mese di maggio 2024\n"
        "Importo: 500.00 EUR\n"
        "Ordinante: Mario Rossi\n"
        "Stato: Eseguito con successo.\n"
    )
    page.insert_text((50, 72), pdf_text)
    doc.save(str(pdf_path))
    doc.close()

    # 3. Generazione immagine PNG con Pillow (ricevuta/scontrino)
    png_path = alimenti_dir / "scontrino_spesa_2024.png"
    img = Image.new("RGB", (400, 200), color=(255, 255, 255))
    img.save(str(png_path))

    # 4. File da escludere
    gddoc_path = alimenti_dir / "link_documenti.gddoc"
    gddoc_path.write_text('{"url": "https://docs.google.com/document/d/12345"}', encoding="utf-8")

    psw_file_path = casa_dir / "psw_rete.txt"
    psw_file_path.write_text("WIFI_PASSWORD_CASA=SuperSecretPassword2024", encoding="utf-8")

    psw_privato_file = psw_privato_dir / "note_accesso.txt"
    psw_privato_file.write_text("Account Demo: password123", encoding="utf-8")

    # 5. File duplicato (stesso contenuto in due cartelle distinte)
    dup_content = "CONTRATTO DI LOCAZIONE AD USO ABITATIVO IMMOBILE MILANO REGISTRATO 2024"
    dup1_path = casa_dir / "contratto_affitto_2024.txt"
    dup2_path = identita_dir / "contratto_affitto_copia.txt"
    dup1_path.write_text(dup_content, encoding="utf-8")
    dup2_path.write_text(dup_content, encoding="utf-8")

    # Snapshot iniziale dei file e dei loro hash per verifica integrità
    initial_files = {}
    for p in source_dir.rglob("*"):
        if p.is_file():
            initial_files[str(p)] = {
                "size": p.stat().st_size,
                "mtime": p.stat().st_mtime,
                "sha256": compute_sha256(p),
            }

    # Configurazione database e servizi
    db_path = tmp_path / "uat.db"
    config_file = tmp_path / "uat_config.json"
    settings = Settings(
        source_dir=source_dir,
        db_path=db_path,
        scan_on_startup=False,
        config_file=config_file,
    )

    db = Database(db_path)
    llm = LLMProvider(settings)
    embedder = EmbeddingService()
    scanner = BackgroundScanner(settings, db, llm, embedder)
    query_engine = QueryEngine(db, llm, embedder)

    # Configura lo stato dell'app FastAPI
    app.state.settings = settings
    app.state.db = db
    app.state.llm = llm
    app.state.embedder = embedder
    app.state.scanner = scanner
    app.state.query_engine = query_engine

    client = TestClient(app)

    return {
        "source_dir": source_dir,
        "initial_files": initial_files,
        "pdf_path": pdf_path,
        "png_path": png_path,
        "gddoc_path": gddoc_path,
        "psw_file_path": psw_file_path,
        "psw_privato_file": psw_privato_file,
        "dup1_path": dup1_path,
        "dup2_path": dup2_path,
        "db": db,
        "scanner": scanner,
        "query_engine": query_engine,
        "llm": llm,
        "client": client,
    }


@pytest.mark.asyncio
async def test_uat_full_pipeline_e2e(uat_environment):
    """Test E2E completo di scansione, consistenza, query e API."""
    env = uat_environment
    db: Database = env["db"]
    scanner: BackgroundScanner = env["scanner"]
    llm: LLMProvider = env["llm"]
    client: TestClient = env["client"]
    source_dir: Path = env["source_dir"]
    initial_files = env["initial_files"]

    # 1. Mocking deterministico di LLM e OCR (pytesseract)
    async def mock_extract_metadata(text: str, rel_path: str) -> DocumentExtraction:
        path_lower = rel_path.lower()
        if "alimenti" in path_lower or "laura" in text.lower():
            return DocumentExtraction(
                categoria="Alimenti",
                tags=["alimenti", "laura", "2024", "mantenimento"],
                titolo_parlante="Bonifico Assegno Alimenti Maggio 2024",
                sintesi="Ricevuta bonifico pagamento alimenti Laura Bianchi 500 EUR",
                data_documento="2024-05-12",
                data_scadenza=None,
                importo=500.0,
                valuta="EUR",
                beneficiario="Laura Bianchi",
                causale="Pagamento alimenti mese di maggio 2024",
                persona="Laura Bianchi",
                confidenza=0.98,
            )
        elif "scontrino" in path_lower or "png" in path_lower:
            return DocumentExtraction(
                categoria="Scontrini",
                tags=["scontrino", "spesa", "2024"],
                titolo_parlante="Scontrino Spesa Supermercato 2024",
                sintesi="Ricevuta fiscale acquisto generi alimentari 45.20 EUR",
                data_documento="2024-04-10",
                data_scadenza=None,
                importo=45.20,
                valuta="EUR",
                beneficiario="Supermercato Esselunga",
                causale="Spesa alimentari",
                persona=None,
                confidenza=0.92,
            )
        elif "contratto" in path_lower:
            return DocumentExtraction(
                categoria="Casa",
                tags=["casa", "contratto", "locazione", "2024"],
                titolo_parlante="Contratto Locazione Milano 2024",
                sintesi="Contratto di locazione abitativa registrato nel 2024",
                data_documento="2024-01-15",
                data_scadenza="2028-01-14",
                importo=750.0,
                valuta="EUR",
                beneficiario="Locatore",
                causale="Canone locazione",
                persona="Mario Rossi",
                confidenza=0.95,
            )
        return DocumentExtraction(
            categoria="Altro",
            tags=["generico"],
            titolo_parlante="Documento Generico",
            sintesi=text[:80],
            confidenza=0.8,
        )

    async def mock_chat_completion(
        system_prompt: str, user_prompt: str, json_mode: bool = False
    ) -> str:
        if json_mode:
            # Query NL-to-SQL
            sql = (
                "SELECT id, file_name, categoria, data_documento, importo, beneficiario "
                "FROM documents WHERE categoria = 'Alimenti' AND data_documento LIKE '2024%';"
            )
            return json.dumps({"sql": sql, "explanation": "Seleziona pagamenti alimenti per il 2024"})
        else:
            # Se la risposta include risultati SQL
            if "Query SQL eseguita" in user_prompt or "Risultati estratti" in user_prompt:
                return (
                    "Nel 2024 hai pagato un totale di 500.00 EUR per alimenti a favore di Laura Bianchi "
                    "in data 2024-05-12 (Doc #1)."
                )
            # Risposta RAG
            return (
                "In base ai documenti disponibili ([Doc #1] Bonifico Assegno Alimenti Maggio 2024), "
                "il pagamento degli alimenti è destinato a Laura Bianchi per un importo di 500.00 EUR."
            )

    # Mock OCR pytesseract per restituire testo attendibile per l'immagine
    def mock_image_to_string(img, *args, **kwargs) -> str:
        return "SCONTRINO FISCALE 2024 ESSELUNGA TOTALE EURO 45.20"

    with patch.object(llm, "extract_metadata", side_effect=mock_extract_metadata), \
         patch.object(llm, "chat_completion", side_effect=mock_chat_completion), \
         patch("pytesseract.image_to_string", side_effect=mock_image_to_string):

        # --- FASE 1: Scansione iniziale completa ---
        started_1 = scanner.start_scan(force_rescan=False)
        assert started_1 is True
        assert scanner._scan_task is not None
        await scanner._scan_task

        assert scanner.progress.running is False
        assert scanner.progress.current_stage == "completed"
        # File validi indicizzati: bonifico pdf, scontrino png, contratto1, contratto2 -> 4 file
        assert scanner.progress.processed_files == 4
        # File esclusi: link_documenti.gddoc, psw_rete.txt, psw_privato/note_accesso.txt -> 3 file
        assert scanner.progress.skipped_files == 3
        assert scanner.progress.error_files == 0

        # --- VERIFICA 1: File originali intatti su disco (nessuna modifica o rinomina) ---
        for original_path_str, meta in initial_files.items():
            orig_path = Path(original_path_str)
            assert orig_path.exists(), f"Il file originale {orig_path} è stato rimosso o rinominato!"
            assert orig_path.is_file()
            assert orig_path.stat().st_size == meta["size"], f"Dimensione alterata per {orig_path}"
            assert compute_sha256(orig_path) == meta["sha256"], f"Contenuto alterato per {orig_path}"

        # --- VERIFICA 2: File esclusi registrati nei log e non presenti in documents ---
        docs = db.list_documents(limit=100)
        indexed_paths = [d.file_path for d in docs]

        assert str(env["gddoc_path"]) not in indexed_paths
        assert str(env["psw_file_path"]) not in indexed_paths
        assert str(env["psw_privato_file"]) not in indexed_paths

        with db._get_connection() as conn:
            logs = conn.execute("SELECT * FROM scan_logs WHERE status = 'skipped'").fetchall()
            logged_paths = [r["file_path"] for r in logs]
            assert str(env["gddoc_path"]) in logged_paths
            assert str(env["psw_file_path"]) in logged_paths
            assert str(env["psw_privato_file"]) in logged_paths

        # --- VERIFICA 3: Seconda scansione incrementale -> 0 rielaborazioni ---
        started_2 = scanner.start_scan(force_rescan=False)
        assert started_2 is True
        assert scanner._scan_task is not None
        await scanner._scan_task

        assert scanner.progress.running is False
        assert scanner.progress.current_stage == "completed"
        assert scanner.progress.processed_files == 0, "La scansione incrementale non doveva rielaborare alcun file!"
        assert scanner.progress.error_files == 0
        assert scanner.progress.skipped_files == 7  # 4 invariati (mtime) + 3 esclusi

        # --- VERIFICA 4: Query analitica via POST /api/query ---
        query_analytic_resp = client.post(
            "/api/query",
            json={"question": "Quanto ho pagato di alimenti nel 2024?", "limit": 10},
        )
        assert query_analytic_resp.status_code == 200
        analytic_data = query_analytic_resp.json()
        assert analytic_data["mode"] == "sql"
        assert analytic_data["sql_used"] is not None
        assert "500" in analytic_data["answer"]
        assert len(analytic_data["citations"]) >= 1
        assert any("Alimenti" in (c["titolo_parlante"] or "") or "Alimenti" in (c["file_path"] or "")
                   for c in analytic_data["citations"])

        # --- VERIFICA 5: Query semantica via POST /api/query (modalità RAG) ---
        query_semantic_resp = client.post(
            "/api/query",
            json={"question": "Chi è il beneficiario del pagamento degli alimenti?", "limit": 5},
        )
        assert query_semantic_resp.status_code == 200
        semantic_data = query_semantic_resp.json()
        assert semantic_data["mode"] == "rag"
        assert semantic_data["sql_used"] is None
        assert "Laura Bianchi" in semantic_data["answer"]
        assert len(semantic_data["citations"]) >= 1

        # --- VERIFICA 6: GET /api/duplicates rileva il duplicato ---
        duplicates_resp = client.get("/api/duplicates")
        assert duplicates_resp.status_code == 200
        duplicates = duplicates_resp.json()
        assert len(duplicates) == 1
        dup_group = duplicates[0]
        assert dup_group["count"] == 2
        dup_file_names = {f["file_name"] for f in dup_group["files"]}
        assert dup_file_names == {"contratto_affitto_2024.txt", "contratto_affitto_copia.txt"}

        # --- VERIFICA 7: GET /api/export/csv?year=2024 restituisce CSV valido ---
        export_resp = client.get("/api/export/csv?year=2024")
        assert export_resp.status_code == 200
        assert "text/csv" in export_resp.headers["content-type"]

        csv_reader = csv.reader(io.StringIO(export_resp.text))
        rows = list(csv_reader)
        assert len(rows) >= 2  # Intestazione + almeno 1 documento
        header = rows[0]
        assert "file_name" in header
        assert "categoria" in header
        assert "data_documento" in header
        assert "importo" in header

        # Verifica che tutti i documenti esportati appartengano al 2024
        data_doc_idx = header.index("data_documento")
        for row in rows[1:]:
            doc_date = row[data_doc_idx]
            assert doc_date.startswith("2024"), f"Data {doc_date} non appartenente al 2024"

        # --- VERIFICA 8: GET / restituisce HTML della Web UI ---
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "text/html" in root_resp.headers["content-type"]
        assert "<html" in root_resp.text.lower() or "<!doctype html" in root_resp.text.lower()


def test_uat_security_sql_injection_and_dml_bypass(tmp_path: Path):
    """UAT Step 2: verifica hardening execute_readonly_sql contro bypass DML/DDL, commenti e URI con spazi."""
    spaced_dir = tmp_path / "Google Drive Cartella"
    spaced_dir.mkdir(parents=True, exist_ok=True)
    db = Database(spaced_dir / "archivio test.db")

    db.upsert_document(
        {
            "file_path": str(spaced_dir / "doc.pdf"),
            "file_name": "doc.pdf",
            "file_hash": "hash_ok",
            "file_size": 100,
            "mtime": 1700000000.0,
            "categoria": "Altro",
            "titolo_parlante": "Doc Test",
            "sintesi": "Sintesi",
            "status": "ok",
        },
        tags=[],
        chunks=[],
    )

    # Query valida anche con spazi nel percorso del DB
    rows = db.execute_readonly_sql("SELECT file_name FROM documents;")
    assert rows == [{"file_name": "doc.pdf"}]

    # Tentativi di bypass con commenti, DML/DDL, ATTACH, PRAGMA, transazioni, load_extension
    blocked_queries = [
        "SELECT 1 -- commento",
        "/* commento */ SELECT 1",
        "SELECT 1; DROP TABLE documents;",
        "ATTACH DATABASE '/tmp/pwn.db' AS pwn",
        "PRAGMA table_info(documents)",
        "VACUUM",
        "REINDEX",
        "WITH c AS (SELECT 1) DELETE FROM documents",
        "SELECT load_extension('evil')",
        "BEGIN TRANSACTION",
    ]
    for q in blocked_queries:
        with pytest.raises(ValueError):
            db.execute_readonly_sql(q)

    # Verifica protezione colonne arbitrarie in update_document_metadata
    with pytest.raises(ValueError, match="Colonne non consentite"):
        db.update_document_metadata(1, {"status = 'ok', id": 999})


def test_uat_security_open_document_traversal_symlink_and_privacy(uat_environment, tmp_path: Path):
    """UAT Step 2: verifica /api/documents/{id}/open contro .., symlink esterni e file privacy."""
    env = uat_environment
    db: Database = env["db"]
    client: TestClient = env["client"]
    source_dir: Path = env["source_dir"]

    # 1. File esterno raggiunto via '..'
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("TOP SECRET", encoding="utf-8")
    traversal_path = source_dir / "Casa" / ".." / ".." / "outside_secret.txt"

    traversal_id = db.upsert_document(
        {
            "file_path": str(traversal_path),
            "file_name": "outside_secret.txt",
            "file_hash": "hash_trav",
            "file_size": 10,
            "mtime": 1700000000.0,
            "categoria": "Altro",
            "titolo_parlante": "Traversal",
            "sintesi": "Tentativo traversal",
            "status": "ok",
        },
        tags=[],
        chunks=[],
    )
    resp_trav = client.post(f"/api/documents/{traversal_id}/open")
    assert resp_trav.status_code == 403

    # 2. Symlink dentro source_dir che punta fuori da source_dir
    symlink_escape = source_dir / "Casa" / "link_esterno.txt"
    symlink_escape.symlink_to(outside_secret)
    symlink_id = db.upsert_document(
        {
            "file_path": str(symlink_escape),
            "file_name": "link_esterno.txt",
            "file_hash": "hash_sym",
            "file_size": 10,
            "mtime": 1700000000.0,
            "categoria": "Altro",
            "titolo_parlante": "Symlink Escape",
            "sintesi": "Symlink esterno",
            "status": "ok",
        },
        tags=[],
        chunks=[],
    )
    resp_sym = client.post(f"/api/documents/{symlink_id}/open")
    assert resp_sym.status_code == 403

    # 3. File escluso per privacy (psw_rete.txt) dentro source_dir -> deve essere bloccato (403)
    psw_id = db.upsert_document(
        {
            "file_path": str(env["psw_file_path"]),
            "file_name": env["psw_file_path"].name,
            "file_hash": "hash_psw",
            "file_size": 40,
            "mtime": 1700000000.0,
            "categoria": "Altro",
            "titolo_parlante": "Password",
            "sintesi": "Segreto",
            "status": "ok",
        },
        tags=[],
        chunks=[],
    )
    resp_psw = client.post(f"/api/documents/{psw_id}/open")
    assert resp_psw.status_code == 403
    assert "escluso" in resp_psw.json()["detail"].lower()


@pytest.mark.asyncio
async def test_uat_privacy_exclusions_extractor_and_llm_guard(tmp_path: Path):
    """UAT Step 2: verifica esclusioni privacy in extractor (senza falsi positivi su parent nascosti) e guard LLM."""
    from app.extractor import should_exclude

    # source_dir sotto una cartella antenata nascosta NON deve escludere file leciti
    hidden_parent_source = tmp_path / ".hidden_parent" / "archivio"
    hidden_parent_source.mkdir(parents=True, exist_ok=True)
    normal_file = hidden_parent_source / "bolletta_2024.pdf"
    normal_file.write_text("contenuto", encoding="utf-8")

    excl_normal, _ = should_exclude(normal_file, hidden_parent_source)
    assert excl_normal is False

    # Symlink verso esterno deve essere escluso
    external_file = tmp_path / "esterno.txt"
    external_file.write_text("fuori", encoding="utf-8")
    bad_link = hidden_parent_source / "escape.txt"
    bad_link.symlink_to(external_file)
    excl_link, reason_link = should_exclude(bad_link, hidden_parent_source)
    assert excl_link is True
    assert "Symlink" in reason_link

    # Guard di difesa in profondità su LLMProvider.extract_metadata
    settings = Settings(source_dir=hidden_parent_source, db_path=tmp_path / "p.db")
    llm = LLMProvider(settings)

    with patch.object(llm, "chat_completion") as mock_chat:
        for forbidden_rel in [
            "Casa/psw_rete.txt",
            "psw_privato/note.txt",
            "Alimenti/link.gddoc",
            "segreti/my_password_list.txt",
            ".env",
        ]:
            with pytest.raises(ValueError, match="policy privacy"):
                await llm.extract_metadata("contenuto sensibile", forbidden_rel)
        mock_chat.assert_not_called()
