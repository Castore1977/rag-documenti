"""Applicazione principale FastAPI con lifecycle, router REST ed eventi SSE."""

import asyncio
import csv
import io
import logging
import os
import platform
import shutil
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import CATEGORIES, Settings, load_settings, save_user_settings
from app.db import Database
from app.embeddings import EmbeddingService
from app.extractor import should_exclude
from app.hardware_probe import detect_hardware
from app.llm_provider import LLMProvider
from app.models import (
    DocumentRecord,
    HardwareProfile,
    QueryRequest,
    QueryResponse,
    ScanProgress,
)
from app.query_engine import QueryEngine
from app.scanner import BackgroundScanner

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle startup e shutdown per i componenti condivisi."""
    # Inizializza impostazioni e servizi di base
    settings = load_settings()
    db = Database(settings.db_path)
    llm = LLMProvider(settings)
    embedder = EmbeddingService()
    scanner = BackgroundScanner(settings, db, llm, embedder)
    query_engine = QueryEngine(db, llm, embedder)

    app.state.settings = settings
    app.state.db = db
    app.state.llm = llm
    app.state.embedder = embedder
    app.state.scanner = scanner
    app.state.query_engine = query_engine

    # Avvio scansione background iniziale se configurato
    if settings.scan_on_startup:
        scanner.start_scan(force_rescan=False)

    yield


app = FastAPI(
    title="RAG Documenti API",
    description="Sistema locale di archiviazione, indicizzazione e query ibrida per documenti",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Montaggio cartella statica
STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
INDEX_HTML = STATIC_DIR / "index.html"
if not INDEX_HTML.exists():
    INDEX_HTML.write_text(
        "<!DOCTYPE html><html><head><title>RAG Documenti</title></head><body><h1>RAG Documenti</h1></body></html>",
        encoding="utf-8",
    )

try:
    from fastapi.staticfiles import StaticFiles

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
except Exception:
    pass


class ScanStartRequest(BaseModel):
    force: bool = False
    retry_needs_review: bool = False


class DocumentUpdateRequest(BaseModel):
    categoria: str | None = None
    tags: list[str] | None = None
    titolo_parlante: str | None = None
    sintesi: str | None = None
    data_documento: str | None = None
    data_scadenza: str | None = None
    importo: float | None = None
    valuta: str | None = None
    beneficiario: str | None = None
    causale: str | None = None
    persona: str | None = None
    status: str = "ok"


@app.get("/")
async def get_index():
    """Serve la pagina index statica."""
    if INDEX_HTML.exists():
        return FileResponse(INDEX_HTML)
    return {"message": "RAG Documenti API is running"}


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    """Controllo salute e conteggi scomposti dei documenti archiviati."""
    db: Database = request.app.state.db
    counts = db.get_status_counts()
    return {"status": "ok", "total_docs": counts["total"], "counts": counts}


@app.get("/api/scan/status", response_model=ScanProgress)
async def scan_status(request: Request) -> ScanProgress:
    """Restituisce lo stato corrente della scansione."""
    scanner: BackgroundScanner = request.app.state.scanner
    return scanner.progress


@app.post("/api/scan/start")
async def scan_start(
    request: Request, body: ScanStartRequest = Body(default_factory=ScanStartRequest)
) -> dict[str, Any]:
    """Avvia la scansione della cartella sorgente."""
    scanner: BackgroundScanner = request.app.state.scanner
    started = scanner.start_scan(
        force_rescan=body.force,
        retry_needs_review=body.retry_needs_review,
    )
    return {"status": "started" if started else "already_running"}


@app.post("/api/scan/pause")
async def scan_pause(request: Request) -> dict[str, Any]:
    """Sospende in modo pulito la scansione in corso dopo il file corrente."""
    scanner: BackgroundScanner = request.app.state.scanner
    paused = scanner.pause_scan()
    return {"status": "pausing" if paused else "not_running"}


@app.get("/api/scan/events")
async def scan_events(request: Request):
    """Stream di eventi SSE per l'avanzamento della scansione."""
    scanner: BackgroundScanner = request.app.state.scanner
    queue = scanner.subscribe()

    async def event_generator():
        try:
            # Invia immediatamente lo stato corrente
            yield f"data: {scanner.progress.model_dump_json()}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    progress = await asyncio.wait_for(queue.get(), timeout=1.0)
                    yield f"data: {progress.model_dump_json()}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            scanner.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/documents", response_model=list[DocumentRecord])
async def list_documents(
    request: Request,
    category: str | None = Query(None),
    tag: str | None = Query(None),
    persona: str | None = Query(None),
    year: str | None = Query(None),
    status: str | None = Query(None),
    search: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> list[DocumentRecord]:
    """Elenca i documenti con filtri e paginazione."""
    db: Database = request.app.state.db
    return db.list_documents(
        category=category,
        tag=tag,
        persona=persona,
        year=year,
        status=status,
        search=search,
        limit=limit,
        offset=offset,
    )


@app.get("/api/documents/{doc_id}", response_model=DocumentRecord)
async def get_document(request: Request, doc_id: int) -> DocumentRecord:
    """Recupera un singolo documento per ID."""
    db: Database = request.app.state.db
    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento non trovato")
    return doc


@app.patch("/api/documents/{doc_id}", response_model=DocumentRecord)
async def update_document(
    request: Request, doc_id: int, body: DocumentUpdateRequest
) -> DocumentRecord:
    """Aggiorna i metadati del documento e ne imposta lo stato su 'ok'."""
    db: Database = request.app.state.db
    updates = body.model_dump(exclude_unset=True)
    updates["status"] = "ok"
    updates["manual_override"] = True

    updated = db.update_document_metadata(doc_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Documento non trovato")
    return updated


def _trash_or_delete_file(target_path: Path) -> str:
    """Sposta il file nel cestino di sistema (gio trash) o lo elimina da disco."""
    if platform.system() == "Linux" and shutil.which("gio"):
        res = subprocess.run(
            ["gio", "trash", str(target_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return "trashed"
    target_path.unlink(missing_ok=True)
    return "deleted"


@app.delete("/api/documents/{doc_id}")
async def delete_document_endpoint(request: Request, doc_id: int) -> dict[str, Any]:
    """Sposta nel cestino (o elimina) il file fisico e rimuove il record dal DB."""
    db: Database = request.app.state.db
    target_path = _resolve_and_validate_doc_path(request, doc_id)
    try:
        action = _trash_or_delete_file(target_path)
    except Exception as e:
        logger.error("Errore durante l'eliminazione di %s: %s", target_path, e)
        raise HTTPException(status_code=500, detail=f"Errore eliminazione file: {e}")

    db.delete_document(doc_id)
    return {"status": action, "doc_id": doc_id, "path": str(target_path)}


@app.get("/api/documents/{doc_id}/preview")
async def preview_document(request: Request, doc_id: int):
    """Restituisce il file originale inline per l'anteprima in-app."""
    target_path = _resolve_and_validate_doc_path(request, doc_id)
    return FileResponse(target_path, content_disposition_type="inline")


@app.post("/api/documents/accept-needs-review")
async def accept_needs_review_endpoint(request: Request) -> dict[str, int]:
    """Imposta status='ok' su tutti i documenti 'needs_review'."""
    db: Database = request.app.state.db
    updated = db.accept_all_needs_review()
    return {"updated": updated}


@app.post("/api/archive/reset")
async def reset_archive_endpoint(request: Request) -> dict[str, str]:
    """Azzera completamente i metadati nel DB (mantiene i file su disco)."""
    scanner: BackgroundScanner = request.app.state.scanner
    if scanner.progress.running:
        raise HTTPException(
            status_code=409,
            detail="Impossibile azzerare l'archivio mentre è in corso una scansione.",
        )
    db: Database = request.app.state.db
    db.reset_archive()
    return {"status": "reset"}


@app.post("/api/archive/prune")
async def prune_archive_endpoint(request: Request) -> dict[str, int]:
    """Rimuove dal DB i record i cui file fisici non esistono più su disco."""
    settings: Settings = request.app.state.settings
    source_dir = Path(settings.source_dir)
    if not source_dir.exists() or not any(source_dir.iterdir()):
        raise HTTPException(
            status_code=400,
            detail="Cartella sorgente non disponibile o vuota: pruning annullato per sicurezza.",
        )
    db: Database = request.app.state.db
    removed = 0
    for doc_id, doc_path in db.list_all_paths():
        if not Path(doc_path).exists():
            if db.delete_document(doc_id):
                removed += 1
    return {"removed": removed}


def _resolve_and_validate_doc_path(request: Request, doc_id: int) -> Path:
    """Risolve il percorso del documento e verifica i vincoli di sicurezza/privacy."""
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings

    doc = db.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento non trovato nel database")

    try:
        source_root = Path(settings.source_dir).resolve()
        raw_path = Path(doc.file_path)
        target_path = raw_path.resolve()
    except (ValueError, OSError):
        raise HTTPException(
            status_code=403,
            detail="Accesso vietato: percorso file non valido",
        )

    try:
        target_path.relative_to(source_root)
    except ValueError:
        raise HTTPException(
            status_code=403,
            detail="Accesso vietato: il file si trova all'esterno della cartella configurata",
        )

    for candidate in (raw_path, target_path):
        is_excl, reason = should_exclude(candidate, source_root)
        if is_excl:
            raise HTTPException(
                status_code=403,
                detail=f"Accesso vietato: file escluso per policy privacy/sicurezza ({reason})",
            )

    if not target_path.is_file():
        raise HTTPException(status_code=404, detail="File non trovato su disco")

    return target_path


def _launch_file_with_os(target_path: Path) -> None:
    """Apre il file con il visualizzatore appropriato (lettore PDF dedicato per i PDF su Linux)."""
    sys_name = platform.system()
    if sys_name == "Windows":
        os.startfile(str(target_path))  # type: ignore[attr-defined]
        return
    if sys_name == "Darwin":
        subprocess.Popen(["open", str(target_path)])
        return

    if target_path.suffix.lower() == ".pdf":
        for viewer in ("papers", "evince", "okular", "atril", "xreader", "qpdfview"):
            if shutil.which(viewer):
                subprocess.Popen([viewer, str(target_path)])
                return
        if shutil.which("gio"):
            subprocess.Popen(["gio", "open", str(target_path)])
            return

    subprocess.Popen(["xdg-open", str(target_path)])


def _launch_folder_with_os(target_path: Path) -> None:
    """Apre la cartella contenente il file, selezionando il file se supportato."""
    sys_name = platform.system()
    if sys_name == "Windows":
        subprocess.Popen(["explorer", f"/select,{target_path}"])
        return
    if sys_name == "Darwin":
        subprocess.Popen(["open", "-R", str(target_path)])
        return

    if shutil.which("nautilus"):
        subprocess.Popen(["nautilus", "--select", str(target_path)])
        return
    if shutil.which("dolphin"):
        subprocess.Popen(["dolphin", "--select", str(target_path)])
        return
    subprocess.Popen(["xdg-open", str(target_path.parent)])


@app.post("/api/documents/{doc_id}/open")
async def open_document(request: Request, doc_id: int) -> dict[str, str]:
    """Apre il file con l'applicazione di sistema appropriata, prevenendo path traversal."""
    target_path = _resolve_and_validate_doc_path(request, doc_id)
    try:
        _launch_file_with_os(target_path)
    except Exception as e:
        logger.error("Errore durante l'apertura del file %s: %s", target_path, e)
        raise HTTPException(status_code=500, detail=f"Errore avvio applicazione: {e}")

    return {"status": "opened", "path": str(target_path)}


@app.post("/api/documents/{doc_id}/open-folder")
async def open_document_folder(request: Request, doc_id: int) -> dict[str, str]:
    """Apre la cartella che contiene il file, prevenendo path traversal."""
    target_path = _resolve_and_validate_doc_path(request, doc_id)
    try:
        _launch_folder_with_os(target_path)
    except Exception as e:
        logger.error("Errore durante l'apertura della cartella %s: %s", target_path.parent, e)
        raise HTTPException(status_code=500, detail=f"Errore apertura cartella: {e}")

    return {"status": "opened_folder", "path": str(target_path.parent)}


@app.post("/api/query", response_model=QueryResponse)
async def query_endpoint(request: Request, body: QueryRequest) -> QueryResponse:
    """Interroga il query engine ibrido (SQL / RAG) con filtri opzionali."""
    engine: QueryEngine = request.app.state.query_engine
    return await engine.answer(
        body.question,
        limit=body.limit,
        category=body.category,
        year=body.year,
        persona=body.persona,
    )


@app.get("/api/expiring", response_model=list[DocumentRecord])
async def expiring_documents(
    request: Request, days: int = Query(60, ge=1, le=365)
) -> list[DocumentRecord]:
    """Restituisce i documenti in scadenza nei prossimi N giorni."""
    db: Database = request.app.state.db
    return db.get_expiring_documents(days=days)


@app.get("/api/duplicates")
async def duplicates_endpoint(request: Request) -> list[dict[str, Any]]:
    """Restituisce i gruppi di file duplicati per hash."""
    db: Database = request.app.state.db
    return db.get_duplicates()


@app.post("/api/duplicates/cleanup")
async def cleanup_duplicates_endpoint(request: Request) -> dict[str, Any]:
    """Rimuove tutti i duplicati (spostandoli nel cestino) mantenendo 1 copia per gruppo."""
    from cleanup_duplicates import cleanup_all_duplicates

    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    return cleanup_all_duplicates(db, Path(settings.source_dir), dry_run=False)


@app.get("/api/export/csv")
async def export_csv(
    request: Request,
    year: str | None = Query(None),
    category: str | None = Query(None),
):
    """Esporta l'elenco filtrato dei documenti in formato CSV."""
    db: Database = request.app.state.db
    docs = db.list_documents(year=year, category=category, limit=100000)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "id",
            "file_name",
            "file_path",
            "categoria",
            "titolo_parlante",
            "sintesi",
            "data_documento",
            "data_scadenza",
            "importo",
            "valuta",
            "beneficiario",
            "causale",
            "persona",
            "status",
            "tags",
            "created_at",
        ]
    )

    for d in docs:
        writer.writerow(
            [
                d.id,
                d.file_name,
                d.file_path,
                d.categoria,
                d.titolo_parlante,
                d.sintesi,
                d.data_documento or "",
                d.data_scadenza or "",
                d.importo if d.importo is not None else "",
                d.valuta,
                d.beneficiario or "",
                d.causale or "",
                d.persona or "",
                d.status,
                ";".join(d.tags),
                d.created_at,
            ]
        )

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=documents.csv"},
    )


@app.get("/api/settings")
async def get_settings_endpoint(request: Request) -> dict[str, Any]:
    """Recupera le impostazioni correnti mascherando la chiave segreta Gemini."""
    settings: Settings = request.app.state.settings
    data = settings.model_dump()
    # Converte eventuali percorsi Path in stringhe
    for k, v in data.items():
        if isinstance(v, Path):
            data[k] = str(v)
    if data.get("gemini_api_key"):
        data["gemini_api_key"] = "********"
    return data


@app.post("/api/settings")
async def update_settings_endpoint(
    request: Request, updates: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """Aggiorna le impostazioni utente e ricarica i servizi dipendenti."""
    current_settings: Settings = request.app.state.settings
    filtered_updates = dict(updates)

    # Se la chiave è mascherata, non sovrascrivere quella attuale
    if filtered_updates.get("gemini_api_key") == "********":
        filtered_updates.pop("gemini_api_key", None)

    updated_settings = save_user_settings(
        filtered_updates, config_path=current_settings.config_file
    )

    request.app.state.settings = updated_settings
    request.app.state.llm.settings = updated_settings
    request.app.state.scanner.settings = updated_settings

    res = updated_settings.model_dump()
    for k, v in res.items():
        if isinstance(v, Path):
            res[k] = str(v)
    if res.get("gemini_api_key"):
        res["gemini_api_key"] = "********"
    return res


@app.get("/api/hardware", response_model=HardwareProfile)
async def hardware_endpoint() -> HardwareProfile:
    """Restituisce il profilo hardware rilevato."""
    return detect_hardware()


@app.get("/api/categories", response_model=list[str])
async def categories_endpoint() -> list[str]:
    """Restituisce l'elenco delle categorie documentali supportate."""
    return CATEGORIES
