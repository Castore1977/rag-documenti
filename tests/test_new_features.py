"""Test unitari per le nuove funzionalità: conteggi, delete fisico, pause, reset, pruning, regole e scoped RAG."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.embeddings import EmbeddingService
from app.llm_provider import LLMProvider
from app.main import app
from app.query_engine import QueryEngine
from app.rules import apply_deterministic_rules
from app.scanner import BackgroundScanner


def _setup_app(tmp_path: Path):
    source_dir = tmp_path / "docs"
    source_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test.db"
    settings = Settings(
        source_dir=source_dir,
        db_path=db_path,
        scan_on_startup=False,
        llm_provider="local",
    )
    db = Database(db_path)
    llm = LLMProvider(settings)
    embedder = MagicMock(spec=EmbeddingService)
    embedder.embed_texts.return_value = [b"\x00" * 16]
    embedder.embed_query.return_value = b"\x00" * 16
    scanner = BackgroundScanner(settings, db, llm, embedder)
    query_engine = QueryEngine(db, llm, embedder)

    app.state.settings = settings
    app.state.db = db
    app.state.llm = llm
    app.state.embedder = embedder
    app.state.scanner = scanner
    app.state.query_engine = query_engine
    return source_dir, db


def test_deterministic_rules():
    cat, tags = apply_deterministic_rules("2025/Bollette/enel_gennaio.pdf")
    assert cat == "Utenze e Bollette"
    assert "bolletta" in tags

    cat2, tags2 = apply_deterministic_rules("documenti_vari/note.txt")
    assert cat2 is None
    assert tags2 == []


def test_health_counts_accept_reset_prune_preview_delete(tmp_path: Path):
    source_dir, db = _setup_app(tmp_path)
    f1 = source_dir / "bolletta.txt"
    f1.write_text("Enel 100 EUR", encoding="utf-8")
    f2 = source_dir / "dubbio.txt"
    f2.write_text("Testo incerto", encoding="utf-8")

    id1 = db.upsert_document(
        {
            "file_path": str(f1),
            "file_name": f1.name,
            "file_hash": "h1",
            "file_size": 12,
            "mtime": 1.0,
            "categoria": "Utenze e Bollette",
            "titolo_parlante": "Bolletta Enel",
            "sintesi": "Bolletta luce",
            "status": "ok",
            "ocr_used": False,
        },
        tags=["bolletta"],
        chunks=[("Enel 100 EUR", None)],
    )
    id2 = db.upsert_document(
        {
            "file_path": str(f2),
            "file_name": f2.name,
            "file_hash": "h2",
            "file_size": 13,
            "mtime": 1.0,
            "categoria": "Altro",
            "titolo_parlante": "Dubbio",
            "sintesi": "Incerto",
            "status": "needs_review",
            "ocr_used": False,
        },
        tags=[],
        chunks=[("Testo incerto", None)],
    )

    client = TestClient(app)

    # 1. Health counts scomposti
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["counts"] == {"total": 2, "ok": 1, "needs_review": 1, "error": 0}

    # 2. Preview inline
    r_prev = client.get(f"/api/documents/{id1}/preview")
    assert r_prev.status_code == 200
    assert "Enel 100 EUR" in r_prev.text

    # 3. Accept all needs_review
    r_acc = client.post("/api/documents/accept-needs-review")
    assert r_acc.status_code == 200
    assert r_acc.json()["updated"] == 1
    assert client.get("/api/health").json()["counts"]["needs_review"] == 0

    # 4. Delete physical file + DB
    with patch("app.main._trash_or_delete_file", side_effect=lambda p: p.unlink() or "deleted"):
        r_del = client.delete(f"/api/documents/{id2}")
        assert r_del.status_code == 200
        assert not f2.exists()
        assert db.get_document(id2) is None

    # 5. Prune missing file
    f1.unlink()
    f_keep = source_dir / "keep.txt"
    f_keep.write_text("keep", encoding="utf-8")
    r_prune = client.post("/api/archive/prune")
    assert r_prune.status_code == 200
    assert r_prune.json()["removed"] == 1

    # 6. Reset archive
    db.upsert_document(
        {
            "file_path": str(f_keep),
            "file_name": f_keep.name,
            "file_hash": "h3",
            "file_size": 4,
            "mtime": 1.0,
            "categoria": "Altro",
            "titolo_parlante": "Keep",
            "sintesi": "Keep",
            "status": "ok",
            "ocr_used": False,
        },
        tags=[],
        chunks=[],
    )
    r_reset = client.post("/api/archive/reset")
    assert r_reset.status_code == 200
    assert client.get("/api/health").json()["counts"]["total"] == 0


def test_scoped_rag_and_pause_endpoint(tmp_path: Path):
    source_dir, db = _setup_app(tmp_path)
    f1 = source_dir / "casa.txt"
    f1.write_text("Contratto affitto casa 2024", encoding="utf-8")
    db.upsert_document(
        {
            "file_path": str(f1),
            "file_name": f1.name,
            "file_hash": "hc",
            "file_size": 26,
            "mtime": 1.0,
            "categoria": "Casa",
            "titolo_parlante": "Affitto 2024",
            "sintesi": "Contratto affitto",
            "data_documento": "2024-03-01",
            "persona": "Mario",
            "status": "ok",
            "ocr_used": False,
        },
        tags=["casa"],
        chunks=[("Contratto affitto casa 2024", None)],
    )

    # Verifica filtro categoria su FTS
    assert len(db.fts_search("affitto", category="Casa", year="2024", persona="Mario")) == 1
    assert len(db.fts_search("affitto", category="Fisco e Tasse")) == 0

    client = TestClient(app)
    r_pause = client.post("/api/scan/pause")
    assert r_pause.status_code == 200
    assert r_pause.json()["status"] == "not_running"

    app.state.llm.chat_completion = AsyncMock(return_value="Risposta filtrata [Doc #1].")
    r_q = client.post(
        "/api/query",
        json={"question": "affitto", "category": "Casa", "year": "2024", "persona": "Mario"},
    )
    assert r_q.status_code == 200
    assert "Risposta filtrata" in r_q.json()["answer"]
