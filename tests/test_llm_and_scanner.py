"""Test per LLMProvider, EmbeddingService e BackgroundScanner incrementale."""

import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.db import Database
from app.embeddings import EmbeddingService
from app.llm_provider import LLMProvider
from app.scanner import BackgroundScanner


@pytest.fixture
def test_db(tmp_path: Path) -> Database:
    """Fixture per database temporaneo isolato."""
    db_file = tmp_path / "test.db"
    return Database(db_file)


@pytest.fixture
def dummy_embedder() -> EmbeddingService:
    """Fixture embedder che simula embedding deterministico senza dipendenza da download rete."""
    embedder = EmbeddingService()
    # Mock offline / fall-through garantito
    return embedder


@pytest.mark.asyncio
async def test_llm_provider_local_mock():
    """Test LLMProvider con server locale OpenAI-compatible mockato."""
    mock_response = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "categoria": "Utenze e Bollette",
                            "tags": ["luce", "bolletta", "2026"],
                            "titolo_parlante": "Bolletta Enel Febbraio 2026",
                            "sintesi": "Fattura bimestrale energia elettrica di 65.40 euro.",
                            "data_documento": "2026-02-15",
                            "data_scadenza": "2026-03-10",
                            "importo": 65.40,
                            "valuta": "EUR",
                            "beneficiario": "Enel Energia S.p.A.",
                            "causale": "Fornitura energia elettrica",
                            "persona": "Mario Rossi",
                            "confidenza": 0.95,
                        }
                    )
                }
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/chat/completions" in str(request.url)
        return httpx.Response(200, json=mock_response)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        settings = Settings(llm_provider="local", local_llm_url="http://mock-llm/v1")
        provider = LLMProvider(settings, client=client)

        extraction = await provider.extract_metadata("Testo fattura Enel 65.40 euro", "utenze/enel_2026.pdf")
        assert extraction.categoria == "Utenze e Bollette"
        assert extraction.importo == 65.40
        assert extraction.confidenza == 0.95
        assert "luce" in extraction.tags


@pytest.mark.asyncio
async def test_llm_provider_gemini_mock():
    """Test LLMProvider con Google Gemini API mockata."""
    gemini_payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "categoria": "Fisco e Tasse",
                                    "tags": ["f24", "imu"],
                                    "titolo_parlante": "Modello F24 IMU 2026",
                                    "sintesi": "Quietanza pagamento IMU per euro 320.",
                                    "data_documento": "2026-06-16",
                                    "data_scadenza": None,
                                    "importo": 320.0,
                                    "valuta": "EUR",
                                    "beneficiario": "Comune di Milano",
                                    "causale": "Saldo IMU",
                                    "persona": "Luigi Bianchi",
                                    "confidenza": 0.92,
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "generativelanguage.googleapis.com" in str(request.url)
        assert "responseMimeType" in request.read().decode("utf-8")
        return httpx.Response(200, json=gemini_payload)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        settings = Settings(llm_provider="gemini", gemini_api_key="mock_key")
        provider = LLMProvider(settings, client=client)

        extraction = await provider.extract_metadata("Modello F24 pagamento IMU", "fisco/f24_imu.pdf")
        assert extraction.categoria == "Fisco e Tasse"
        assert extraction.importo == 320.0
        assert extraction.beneficiario == "Comune di Milano"
        assert extraction.confidenza == 0.92


@pytest.mark.asyncio
async def test_llm_provider_heuristic_fallback():
    """Test fallback euristico deterministico quando l'LLM non è raggiungibile (errore 500)."""
    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    transport = httpx.MockTransport(error_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        settings = Settings(llm_provider="local", local_llm_url="http://down-llm/v1")
        provider = LLMProvider(settings, client=client)

        text = "Fattura per fornitura gas ed energia bimestrale. Importo totale 145.20 EUR. Data 2025-11-20."
        extraction = await provider.extract_metadata(text, "bollette/gas_novembre.txt")

        # Verifica che il fallback euristico sia intervenuto
        assert extraction.confidenza == 0.2
        assert extraction.categoria == "Utenze e Bollette"
        assert extraction.importo == 145.20
        assert extraction.data_documento == "2025-11-20"


@pytest.mark.asyncio
async def test_incremental_scanner(tmp_path: Path, test_db: Database, dummy_embedder: EmbeddingService):
    """Test scanner incrementale con file validi, esclusi ed idempotenza alla seconda scansione."""
    # Prepara cartella sorgente
    source_dir = tmp_path / "source_docs"
    source_dir.mkdir(parents=True, exist_ok=True)

    # 1. File valido
    valid_txt = source_dir / "bolletta_luce.txt"
    valid_txt.write_text("Fattura Enel energia per euro 50.00 del 2026-01-10", encoding="utf-8")

    # 2. File con estensione esclusa (.gddoc)
    excluded_gddoc = source_dir / "appunti.gddoc"
    excluded_gddoc.write_text("collegamento google doc", encoding="utf-8")

    # 3. File con path pattern escluso (psw_test.txt)
    excluded_psw = source_dir / "psw_test.txt"
    excluded_psw.write_text("password segreta 123", encoding="utf-8")

    settings = Settings(
        source_dir=source_dir,
        db_path=test_db.db_path,
        llm_provider="local",
        local_llm_url="http://mock-llm/v1",
    )

    # Mock LLMProvider per non richiedere server reale
    mock_llm_resp = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "categoria": "Utenze e Bollette",
                            "tags": ["enel", "luce"],
                            "titolo_parlante": "Bolletta Luce Gennaio 2026",
                            "sintesi": "Bolletta energia elettrica 50 euro.",
                            "data_documento": "2026-01-10",
                            "data_scadenza": None,
                            "importo": 50.0,
                            "valuta": "EUR",
                            "beneficiario": "Enel",
                            "causale": "Luce",
                            "persona": None,
                            "confidenza": 0.9,
                        }
                    )
                }
            }
        ]
    }

    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=mock_llm_resp))
    client = httpx.AsyncClient(transport=transport)
    llm = LLMProvider(settings, client=client)

    scanner = BackgroundScanner(
        settings=settings,
        db=test_db,
        llm=llm,
        embedder=dummy_embedder,
    )

    # Iscrizione alla coda SSE
    sse_queue = scanner.subscribe()

    # Prima scansione
    started = scanner.start_scan(force_rescan=False)
    assert started is True

    # Attendi termine scansione
    assert scanner._scan_task is not None
    await scanner._scan_task

    assert scanner.progress.running is False
    assert scanner.progress.total_files == 3
    assert scanner.progress.processed_files == 1
    assert scanner.progress.skipped_files == 2
    assert scanner.progress.error_files == 0

    # Verifica stato sul database
    doc = test_db.get_by_path(str(valid_txt))
    assert doc is not None
    assert doc["categoria"] == "Utenze e Bollette"
    assert doc["status"] == "ok"
    assert "enel" in doc["tags"]

    # Verifica log di scansione
    with test_db._get_connection() as conn:
        logs = conn.execute("SELECT * FROM scan_logs").fetchall()
        assert len(logs) >= 3

    # Verifica broadcast SSE ricevuto
    assert not sse_queue.empty()
    last_event = None
    while not sse_queue.empty():
        last_event = sse_queue.get_nowait()
    assert last_event is not None
    assert last_event.current_stage == "completed"

    scanner.unsubscribe(sse_queue)

    # Seconda scansione (incrementale: nessun file modificato)
    started_2 = scanner.start_scan(force_rescan=False)
    assert started_2 is True
    assert scanner._scan_task is not None
    await scanner._scan_task

    # Il file valido invariato deve essere saltato senza rielaborazione!
    assert scanner.progress.processed_files == 0
    assert scanner.progress.skipped_files == 3
    assert scanner.progress.error_files == 0
