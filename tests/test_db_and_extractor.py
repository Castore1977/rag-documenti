"""Test suite per Database e Pipeline Estrazione/OCR."""

from pathlib import Path
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.db import Database
from app.extractor import (
    should_exclude,
    compute_sha256,
    extract_text,
    chunk_text,
)


@pytest.fixture
def test_db(tmp_path: Path) -> Database:
    """Fixture che inizializza un Database isolato."""
    db_file = tmp_path / "test.db"
    return Database(db_file)


def test_db_upsert_and_get(test_db: Database) -> None:
    """Verifica l'inserimento, recupero e aggiornamento di un documento con tags e chunks."""
    rec_data = {
        "file_path": "/tmp/bolletta.pdf",
        "file_name": "bolletta.pdf",
        "file_hash": "hash_12345",
        "file_size": 1024,
        "mtime": 1700000000.0,
        "categoria": "Utenze e Bollette",
        "titolo_parlante": "Bolletta Enel Luce Novembre 2026",
        "sintesi": "Fattura per fornitura energia elettrica.",
        "data_documento": "2026-11-10",
        "data_scadenza": "2026-12-15",
        "importo": 85.50,
        "valuta": "EUR",
        "beneficiario": "Enel Energia",
        "causale": "Fattura n. 98765",
        "persona": "Mario Rossi",
        "confidenza": 0.95,
        "status": "ok",
        "error_message": None,
        "ocr_used": False,
    }
    tags = ["luce", "bolletta", "enel"]
    vec = np.array([0.1, 0.2, 0.3], dtype=np.float32).tobytes()
    chunks = [("Chunk 1 contenuto di prova bolletta", vec)]

    doc_id = test_db.upsert_document(rec_data, tags, chunks)
    assert doc_id > 0

    doc = test_db.get_document(doc_id)
    assert doc is not None
    assert doc.id == doc_id
    assert doc.file_path == "/tmp/bolletta.pdf"
    assert doc.importo == 85.50
    assert set(doc.tags) == {"luce", "bolletta", "enel"}
    assert doc.ocr_used is False

    # Verifica get_by_path
    by_path = test_db.get_by_path("/tmp/bolletta.pdf")
    assert by_path is not None
    assert by_path["id"] == doc_id

    # Verifica get_by_hash
    by_hash = test_db.get_by_hash("hash_12345")
    assert len(by_hash) == 1
    assert by_hash[0]["id"] == doc_id

    # Aggiornamento metadati
    updated = test_db.update_document_metadata(
        doc_id, {"titolo_parlante": "Nuovo Titolo", "tags": ["energia"]}
    )
    assert updated is not None
    assert updated.titolo_parlante == "Nuovo Titolo"
    assert updated.tags == ["energia"]


def test_fts_and_vector_search(test_db: Database) -> None:
    """Verifica la ricerca full-text FTS5 e la vector search con cosine similarity."""
    v1 = np.array([1.0, 0.0, 0.0], dtype=np.float32).tobytes()
    v2 = np.array([0.0, 1.0, 0.0], dtype=np.float32).tobytes()

    doc1_data = {
        "file_path": "/tmp/contratto.pdf",
        "file_name": "contratto.pdf",
        "file_hash": "hash_aaa",
        "file_size": 2048,
        "mtime": 1700000000.0,
        "categoria": "Contratti e Legale",
        "titolo_parlante": "Contratto Locazione Appartamento",
        "sintesi": "Accordo di locazione.",
        "status": "ok",
    }
    test_db.upsert_document(
        doc1_data,
        ["affitto"],
        [("Questo contratto disciplina la locazione dell'immobile a Milano", v1)],
    )

    doc2_data = {
        "file_path": "/tmp/visura.pdf",
        "file_name": "visura.pdf",
        "file_hash": "hash_bbb",
        "file_size": 1500,
        "mtime": 1700000100.0,
        "categoria": "Casa",
        "titolo_parlante": "Visura Catastale",
        "sintesi": "Dati catastali immobile.",
        "status": "ok",
    }
    test_db.upsert_document(
        doc2_data,
        ["catasto"],
        [("Foglio catastale particella subalterno immobile residenziale", v2)],
    )

    # 1. FTS5 Search
    fts_results = test_db.fts_search("locazione")
    assert len(fts_results) >= 1
    assert "locazione" in fts_results[0]["snippet"].lower()

    # 2. Vector Search (vicino a v1)
    q_vec = np.array([0.9, 0.1, 0.0], dtype=np.float32).tobytes()
    vec_results = test_db.vector_search(q_vec, limit=2)
    assert len(vec_results) == 2
    assert vec_results[0]["titolo_parlante"] == "Contratto Locazione Appartamento"
    assert vec_results[0]["score"] > 0.8


def test_execute_readonly_sql(test_db: Database) -> None:
    """Verifica la validazione e la sicurezza di execute_readonly_sql."""
    # Inserisce un documento
    test_db.upsert_document(
        {
            "file_path": "/tmp/test.txt",
            "file_name": "test.txt",
            "file_hash": "hash_test",
            "file_size": 100,
            "mtime": 1700000000.0,
            "categoria": "Altro",
            "titolo_parlante": "File Test",
            "sintesi": "Sintesi",
            "status": "ok",
        },
        [],
        [],
    )

    # Query lecita SELECT
    res = test_db.execute_readonly_sql(
        "SELECT id, file_name FROM documents WHERE status = 'ok'"
    )
    assert len(res) == 1
    assert res[0]["file_name"] == "test.txt"

    # Query lecita WITH
    res_with = test_db.execute_readonly_sql(
        "WITH cte AS (SELECT file_name FROM documents) SELECT file_name FROM cte"
    )
    assert len(res_with) == 1

    # Tentativi non ammessi
    with pytest.raises(ValueError, match="Solo query SELECT o WITH sono consentite"):
        test_db.execute_readonly_sql("EXPLAIN QUERY PLAN SELECT 1")

    with pytest.raises(ValueError, match="operazione DDL/DML vietata"):
        test_db.execute_readonly_sql("INSERT INTO documents (file_name) VALUES ('hacked')")

    with pytest.raises(ValueError, match="operazione DDL/DML vietata"):
        test_db.execute_readonly_sql("DROP TABLE documents")

    with pytest.raises(ValueError, match="Query multiple"):
        test_db.execute_readonly_sql("SELECT 1; SELECT 2")

    with pytest.raises(ValueError, match="operazione DDL/DML vietata"):
        test_db.execute_readonly_sql("SELECT * FROM documents WHERE 1=1 AND (DELETE FROM documents)")


def test_duplicates_and_expiring(test_db: Database) -> None:
    """Verifica get_duplicates e get_expiring_documents."""
    # Due documenti con stesso hash
    for i in (1, 2):
        test_db.upsert_document(
            {
                "file_path": f"/tmp/file_{i}.pdf",
                "file_name": f"file_{i}.pdf",
                "file_hash": "dup_hash_999",
                "file_size": 500,
                "mtime": 1700000000.0,
                "categoria": "Salute e Sanità",
                "titolo_parlante": f"Referto {i}",
                "sintesi": "Referto medico",
                "data_scadenza": "2026-12-01",
                "status": "ok",
            },
            [],
            [],
        )

    # Duplicati
    duplicates = test_db.get_duplicates()
    assert len(duplicates) == 1
    assert duplicates[0]["file_hash"] == "dup_hash_999"
    assert duplicates[0]["count"] == 2
    assert len(duplicates[0]["files"]) == 2

    # Scadenze
    expiring = test_db.get_expiring_documents(days=365)
    assert len(expiring) >= 2


def test_should_exclude(tmp_path: Path) -> None:
    """Verifica le regole di esclusione file e directory."""
    source_dir = tmp_path

    # Estensione esclusa
    excluded, reason = should_exclude(source_dir / "doc.gddoc", source_dir)
    assert excluded is True
    assert "Estensione esclusa" in reason

    excluded_zip, _ = should_exclude(source_dir / "archivio.zip", source_dir)
    assert excluded_zip is True

    # Pattern escluso
    excluded_psw, reason = should_exclude(
        source_dir / "cartella" / "psw_privato.txt", source_dir
    )
    assert excluded_psw is True
    assert "psw_" in reason

    # File nascosto
    excluded_dot, reason = should_exclude(source_dir / ".env", source_dir)
    assert excluded_dot is True
    assert "nascosta" in reason

    # File normale
    excluded_ok, _ = should_exclude(source_dir / "documento.pdf", source_dir)
    assert excluded_ok is False


def test_compute_sha256(tmp_path: Path) -> None:
    """Verifica il calcolo corretto di SHA256."""
    test_file = tmp_path / "hello.txt"
    test_file.write_text("Hello World", encoding="utf-8")
    expected_hash = "a591a6d40bf420404a011733cfb7b190d62c65bf0bcda32b57b277d9ad9f146e"
    assert compute_sha256(test_file) == expected_hash


def test_chunk_text() -> None:
    """Verifica il chunking con overlap."""
    assert chunk_text("") == []
    short_text = "Breve testo di prova."
    assert chunk_text(short_text, chunk_size=100) == [short_text]

    long_text = "Parola " * 200
    chunks = chunk_text(long_text, chunk_size=100, overlap=20)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= 100


def test_extract_text_txt_and_image(tmp_path: Path) -> None:
    """Verifica estrazione da txt e OCR su immagine generata."""
    # Test TXT
    txt_file = tmp_path / "nota.txt"
    txt_file.write_text("Nota importante per la riunione.", encoding="utf-8")
    txt, ocr_used, err = extract_text(txt_file)
    assert err is None
    assert ocr_used is False
    assert "Nota importante" in txt

    # Test Immagine con Pillow + OCR Tesseract
    img_file = tmp_path / "test_ocr.png"
    img = Image.new("RGB", (300, 100), color="white")
    d = ImageDraw.Draw(img)
    d.text((20, 40), "TEST OCR RAG", fill="black")
    img.save(img_file)

    img_text, img_ocr, img_err = extract_text(img_file, ocr_lang="eng")
    assert img_err is None
    assert img_ocr is True
    assert "TEST" in img_text.upper() or "OCR" in img_text.upper()
