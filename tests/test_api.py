"""Test completi per le API REST FastAPI di RAG Documenti."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.embeddings import EmbeddingService
from app.llm_provider import LLMProvider
from app.main import app
from app.models import DocumentExtraction, QueryResponse, SourceCitation
from app.query_engine import QueryEngine
from app.scanner import BackgroundScanner


@pytest.fixture
def test_env(tmp_path: Path):
    """Fixture per configurare client di test isolato con SQLite temporaneo."""
    source_dir = tmp_path / "source_docs"
    source_dir.mkdir(parents=True, exist_ok=True)

    db_path = tmp_path / "test.db"
    config_file = tmp_path / "config.test.json"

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

    # Inietta lo stato direttamente nell'applicazione
    app.state.settings = settings
    app.state.db = db
    app.state.llm = llm
    app.state.embedder = embedder
    app.state.scanner = scanner
    app.state.query_engine = query_engine

    # Crea un file reale dentro source_dir e un documento associato
    real_doc_path = source_dir / "bolletta_luce_2024.pdf"
    real_doc_path.write_text("Dati fattura Enel 2024")

    rec_data = {
        "file_path": str(real_doc_path),
        "file_name": real_doc_path.name,
        "file_hash": "hash12345",
        "file_size": 1024,
        "mtime": 1700000000.0,
        "categoria": "Utenze e Bollette",
        "titolo_parlante": "Bolletta Enel Luce 2024",
        "sintesi": "Bolletta elettricità bimestre gennaio-febbraio 2024",
        "data_documento": "2024-02-15",
        "data_scadenza": "2024-03-01",
        "importo": 85.50,
        "valuta": "EUR",
        "beneficiario": "Enel Energia",
        "causale": "Fornitura luce",
        "persona": "Mario Rossi",
        "confidenza": 0.95,
        "status": "ok",
        "error_message": None,
        "ocr_used": 0,
        "full_text": "Fattura per fornitura energia elettrica",
    }
    doc_id = db.upsert_document(
        rec_data,
        tags=["luce", "enel", "2024"],
        chunks=[("Fattura per fornitura energia elettrica importo 85.50 euro", None)],
    )

    client = TestClient(app)
    return {
        "client": client,
        "settings": settings,
        "db": db,
        "scanner": scanner,
        "query_engine": query_engine,
        "source_dir": source_dir,
        "real_doc_path": real_doc_path,
        "doc_id": doc_id,
        "tmp_path": tmp_path,
    }


def test_api_health(test_env):
    """Verifica /api/health."""
    client: TestClient = test_env["client"]
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["total_docs"] == 1


def test_api_categories(test_env):
    """Verifica /api/categories."""
    client: TestClient = test_env["client"]
    resp = client.get("/api/categories")
    assert resp.status_code == 200
    categories = resp.json()
    assert isinstance(categories, list)
    assert "Utenze e Bollette" in categories
    assert "Pagamenti" in categories


def test_api_documents_list_and_get(test_env):
    """Verifica lista /api/documents e dettaglio per ID."""
    client: TestClient = test_env["client"]
    doc_id = test_env["doc_id"]

    resp = client.get("/api/documents")
    assert resp.status_code == 200
    docs = resp.json()
    assert len(docs) == 1
    assert docs[0]["id"] == doc_id
    assert docs[0]["categoria"] == "Utenze e Bollette"
    assert "enel" in docs[0]["tags"]

    # Con filtri
    resp_filt = client.get("/api/documents?category=Utenze+e+Bollette&year=2024")
    assert resp_filt.status_code == 200
    assert len(resp_filt.json()) == 1

    resp_empty = client.get("/api/documents?category=Altro")
    assert resp_empty.status_code == 200
    assert len(resp_empty.json()) == 0

    # Dettaglio per ID
    resp_get = client.get(f"/api/documents/{doc_id}")
    assert resp_get.status_code == 200
    assert resp_get.json()["titolo_parlante"] == "Bolletta Enel Luce 2024"

    # ID inesistente
    resp_404 = client.get("/api/documents/99999")
    assert resp_404.status_code == 404


def test_api_patch_document(test_env):
    """Verifica modifica manuale metadati /api/documents/{id}."""
    client: TestClient = test_env["client"]
    doc_id = test_env["doc_id"]

    patch_payload = {
        "titolo_parlante": "Bolletta Enel Aggiornata",
        "importo": 90.00,
        "tags": ["luce", "aggiornato"],
    }
    resp = client.patch(f"/api/documents/{doc_id}", json=patch_payload)
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["titolo_parlante"] == "Bolletta Enel Aggiornata"
    assert updated["importo"] == 90.00
    assert "aggiornato" in updated["tags"]
    assert updated["status"] == "ok"


def test_api_open_document_security(test_env):
    """Verifica blocco 403 path traversal e successo apertura controllata."""
    client: TestClient = test_env["client"]
    db: Database = test_env["db"]
    doc_id = test_env["doc_id"]

    # 1. Caso valido dentro source_dir
    with patch("subprocess.Popen") as mock_popen:
        resp = client.post(f"/api/documents/{doc_id}/open")
        assert resp.status_code == 200
        assert resp.json()["status"] == "opened"
        mock_popen.assert_called_once()

    # 2. Documento con path traversal fuori da source_dir -> 403 Forbidden
    outside_file = test_env["tmp_path"] / "outside_source.txt"
    outside_file.write_text("segreto")

    bad_id = db.upsert_document(
        {
            "file_path": str(outside_file),
            "file_name": outside_file.name,
            "file_hash": "badhash",
            "file_size": 10,
            "mtime": 1700000000.0,
            "categoria": "Altro",
            "titolo_parlante": "Fuori Directory",
            "sintesi": "File esterno",
            "status": "ok",
        },
        tags=[],
        chunks=[],
    )

    resp_bad = client.post(f"/api/documents/{bad_id}/open")
    assert resp_bad.status_code == 403

    # 3. Apertura cartella valida e blocco path traversal su /open-folder
    with patch("subprocess.Popen") as mock_popen:
        resp_folder = client.post(f"/api/documents/{doc_id}/open-folder")
        assert resp_folder.status_code == 200
        assert resp_folder.json()["status"] == "opened_folder"
        mock_popen.assert_called_once()

    resp_folder_bad = client.post(f"/api/documents/{bad_id}/open-folder")
    assert resp_folder_bad.status_code == 403
    assert "all'esterno" in resp_bad.json()["detail"]


def test_api_export_csv(test_env):
    """Verifica export CSV."""
    client: TestClient = test_env["client"]
    resp = client.get("/api/export/csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    content = resp.text
    assert "file_name,file_path,categoria" in content
    assert "Bolletta Enel Luce 2024" in content


def test_api_hardware(test_env):
    """Verifica /api/hardware."""
    client: TestClient = test_env["client"]
    resp = client.get("/api/hardware")
    assert resp.status_code == 200
    data = resp.json()
    assert "cpu_cores" in data
    assert "recommended_provider" in data


def test_api_settings_get_and_post(test_env):
    """Verifica lettura e aggiornamento /api/settings con mascheramento chiave."""
    client: TestClient = test_env["client"]

    # Lettura
    resp_get = client.get("/api/settings")
    assert resp_get.status_code == 200
    settings_data = resp_get.json()
    assert "db_path" in settings_data

    # Aggiornamento
    resp_post = client.post(
        "/api/settings",
        json={"ocr_lang": "eng", "gemini_api_key": "AIzaSyTestSecret123"},
    )
    assert resp_post.status_code == 200
    res = resp_post.json()
    assert res["ocr_lang"] == "eng"
    assert res["gemini_api_key"] == "********"


def test_api_scan_status_and_start(test_env):
    """Verifica stato e avvio scansione."""
    client: TestClient = test_env["client"]
    resp_status = client.get("/api/scan/status")
    assert resp_status.status_code == 200
    assert "running" in resp_status.json()

    resp_start = client.post("/api/scan/start", json={"force": False})
    assert resp_start.status_code == 200
    assert resp_start.json()["status"] in ["started", "already_running"]


def test_api_query_mocked(test_env):
    """Verifica /api/query con motore mockato."""
    client: TestClient = test_env["client"]
    query_engine: QueryEngine = test_env["query_engine"]

    mock_resp = QueryResponse(
        answer="La spesa totale nel 2024 per la luce è stata di 85.50 EUR.",
        mode="sql",
        sql_used="SELECT SUM(importo) FROM documents WHERE categoria = 'Utenze e Bollette'",
        citations=[
            SourceCitation(
                doc_id=test_env["doc_id"],
                file_name="bolletta_luce_2024.pdf",
                file_path=str(test_env["real_doc_path"]),
                titolo_parlante="Bolletta Enel Luce 2024",
                snippet="Fornitura luce 85.50 euro",
                data_documento="2024-02-15",
                importo=85.50,
            )
        ],
    )

    with patch.object(query_engine, "answer", new_callable=AsyncMock) as mock_answer:
        mock_answer.return_value = mock_resp

        payload = {"question": "Quanto ho speso di luce nel 2024?", "limit": 5}
        resp = client.post("/api/query", json=payload)
        assert resp.status_code == 200
        res = resp.json()
        assert res["mode"] == "sql"
        assert "85.50" in res["answer"]
        assert len(res["citations"]) == 1
        assert res["citations"][0]["doc_id"] == test_env["doc_id"]


def test_query_engine_sql_and_rag(test_env):
    """Test unitario per QueryEngine in isolamento."""
    query_engine: QueryEngine = test_env["query_engine"]

    # Test classificazione intent
    assert query_engine.classify_intent("Quanto ho pagato per la luce?") == "sql"
    assert query_engine.classify_intent("Totale spese nel 2024") == "sql"
    assert query_engine.classify_intent("Che cos'è la garanzia del computer?") == "rag"
