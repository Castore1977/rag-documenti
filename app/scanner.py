"""Scanner incrementale in background con gestione progress e broadcast SSE."""

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path

from app.config import Settings
from app.db import Database
from app.embeddings import EmbeddingService
from app.extractor import chunk_text, compute_sha256, extract_text, should_exclude
from app.llm_provider import LLMProvider
from app.models import ScanProgress
from app.rules import apply_deterministic_rules

logger = logging.getLogger(__name__)


class BackgroundScanner:
    """Scanner ricorsivo e incrementale per indicizzazione file sorgente."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        llm: LLMProvider,
        embedder: EmbeddingService,
    ) -> None:
        self.settings = settings
        self.db = db
        self.llm = llm
        self.embedder = embedder

        self.progress = ScanProgress(
            running=False,
            paused=False,
            total_files=0,
            processed_files=0,
            skipped_files=0,
            error_files=0,
            session_needs_review=0,
            current_file="",
            current_stage="idle",
            started_at=None,
            eta_seconds=None,
        )
        self.subscribers: list[asyncio.Queue] = []
        self._scan_task: asyncio.Task | None = None
        self._pause_requested: bool = False
        self._lock = asyncio.Lock()

    def subscribe(self) -> asyncio.Queue:
        """Registra una coda per ricevere eventi SSE di avanzamento."""
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        """Rimuove una coda registrata."""
        if q in self.subscribers:
            self.subscribers.remove(q)

    async def _broadcast(self) -> None:
        """Invia l'avanzamento corrente a tutte le code collegate."""
        current_state = self.progress.model_copy()
        for q in list(self.subscribers):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(current_state)
            except Exception:
                pass

    def pause_scan(self) -> bool:
        """Richiede la sospensione pulita della scansione dopo il file corrente."""
        if not self.progress.running:
            return False
        self._pause_requested = True
        self.progress.paused = True
        return True

    def start_scan(
        self, force_rescan: bool = False, retry_needs_review: bool = False
    ) -> bool:
        """Avvia la scansione in un task asyncio separato se non già in esecuzione."""
        if self.progress.running or (self._scan_task and not self._scan_task.done()):
            return False

        self._pause_requested = False
        self.progress = ScanProgress(
            running=True,
            paused=False,
            total_files=0,
            processed_files=0,
            skipped_files=0,
            error_files=0,
            session_needs_review=0,
            current_file="",
            current_stage="avvio",
            started_at=datetime.now().isoformat(),
            eta_seconds=None,
        )
        self._scan_task = asyncio.create_task(
            self._run_scan(
                force_rescan=force_rescan,
                retry_needs_review=retry_needs_review,
            )
        )
        return True

    @staticmethod
    def _load_visual_bytes(file_path: Path) -> tuple[bytes | None, str]:
        """Carica immagine o prima pagina PDF renderizzata per fallback Gemini Vision."""
        ext = file_path.suffix.lower()
        try:
            if ext in {".png", ".jpg", ".jpeg", ".webp"}:
                if file_path.stat().st_size <= 4 * 1024 * 1024:
                    mime = "image/jpeg" if ext in {".jpg", ".jpeg"} else f"image/{ext.lstrip('.')}"
                    return file_path.read_bytes(), mime
            elif ext == ".pdf":
                import pymupdf

                with pymupdf.open(file_path) as doc:
                    if len(doc) > 0:
                        pix = doc[0].get_pixmap(dpi=150)
                        return pix.tobytes("png"), "image/png"
        except Exception as e:
            logger.debug("Rendering visivo non riuscito per %s: %s", file_path, e)
        return None, "image/png"

    async def _prefetch_extract_and_embed(
        self, file_path: Path
    ) -> tuple[str, bool, str | None, list[tuple[str, bytes | None]]]:
        """Esegue estrazione testo/OCR e calcolo embeddings su thread CPU in anticipo."""
        text, ocr_used, err = await asyncio.to_thread(
            extract_text,
            file_path,
            ocr_lang=self.settings.ocr_lang,
            min_native_chars=self.settings.min_native_chars,
        )
        if err or not text.strip():
            return text, ocr_used, err, []
        chunks = chunk_text(text)
        embeddings = await asyncio.to_thread(self.embedder.embed_texts, chunks) if chunks else []
        return text, ocr_used, err, list(zip(chunks, embeddings))

    async def _run_scan(
        self, force_rescan: bool = False, retry_needs_review: bool = False
    ) -> None:
        """Ciclo principale di scansione ed indicizzazione incrementale."""
        start_time = time.time()
        prefetch_tasks: dict[Path, asyncio.Task] = {}
        try:
            source_dir = Path(self.settings.source_dir)
            if not source_dir.exists() or not source_dir.is_dir():
                logger.error("Cartella sorgente non trovata: %s", source_dir)
                self.progress.running = False
                self.progress.current_stage = "error"
                await self._broadcast()
                return

            self.progress.current_stage = "scansione_directory"
            await self._broadcast()

            # Ricerca ricorsiva file
            all_files: list[Path] = [p for p in source_dir.rglob("*") if p.is_file()]
            self.progress.total_files = len(all_files)
            process_durations: list[float] = []
            await self._broadcast()

            for idx, file_path in enumerate(all_files):
                if self._pause_requested:
                    self.progress.paused = True
                    self.progress.current_stage = "paused"
                    self.progress.running = False
                    await self._broadcast()
                    return

                file_start_time = time.time()
                try:
                    rel_path = file_path.relative_to(source_dir)
                except ValueError:
                    rel_path = Path(file_path.name)

                self.progress.current_file = str(rel_path)

                # Calcolo ETA basato sulla media mobile dei file effettivamente elaborati
                remaining = max(0, self.progress.total_files - idx)
                if process_durations:
                    avg_sec = sum(process_durations) / len(process_durations)
                    self.progress.eta_seconds = int(avg_sec * remaining)
                elif idx > 0 and self.progress.processed_files == 0:
                    # Finché ci sono solo file saltati, non stimare tempi falsi
                    self.progress.eta_seconds = None

                # 1. Regole di esclusione
                is_excl, reason = should_exclude(file_path, source_dir)
                if is_excl:
                    self.progress.skipped_files += 1
                    self.db.log_scan_event(str(file_path), "skipped", reason)
                    await self._broadcast()
                    continue

                # 2. Controllo incrementale mtime e hash
                try:
                    stat = file_path.stat()
                except OSError as e:
                    self.progress.error_files += 1
                    self.db.log_scan_event(str(file_path), "error", f"Stat fallito: {e}")
                    await self._broadcast()
                    continue

                mtime_cur = stat.st_mtime
                existing_doc = self.db.get_by_path(str(file_path))

                if existing_doc and existing_doc.get("manual_override"):
                    self.progress.skipped_files += 1
                    self.db.log_scan_event(
                        str(file_path), "skipped", "Mantenuti metadati modificati manualmente"
                    )
                    await self._broadcast()
                    continue

                if retry_needs_review and existing_doc and existing_doc.get("status") == "ok":
                    self.progress.skipped_files += 1
                    await self._broadcast()
                    continue

                if existing_doc and not force_rescan and not retry_needs_review:
                    # Se mtime invariato (tolleranza 10ms)
                    if abs(existing_doc["mtime"] - mtime_cur) < 0.01:
                        self.progress.skipped_files += 1
                        self.db.log_scan_event(str(file_path), "skipped", "File invariato (mtime)")
                        await self._broadcast()
                        continue

                    # Se mtime diverso, verifica hash contenuto
                    cur_hash = compute_sha256(file_path)
                    if existing_doc["file_hash"] == cur_hash:
                        self.db.update_document_metadata(existing_doc["id"], {"mtime": mtime_cur})
                        self.progress.skipped_files += 1
                        self.db.log_scan_event(str(file_path), "skipped", "File invariato (hash)")
                        await self._broadcast()
                        continue
                else:
                    if stat.st_size == 0:
                        self.progress.error_files += 1
                        err_msg = "File vuoto (0 byte)."
                        self.db.log_scan_event(str(file_path), "error", err_msg)
                        self.db.upsert_document(
                            {
                                "file_path": str(file_path),
                                "file_name": file_path.name,
                                "file_hash": "empty",
                                "file_size": 0,
                                "mtime": mtime_cur,
                                "categoria": "Altro",
                                "titolo_parlante": file_path.name,
                                "sintesi": err_msg,
                                "status": "error",
                                "error_message": err_msg,
                                "ocr_used": False,
                                "full_text": "",
                            },
                            tags=["errore"],
                            chunks=[],
                        )
                        await self._broadcast()
                        continue
                    cur_hash = compute_sha256(file_path)

                # 2b. Riuso intelligente metadati per duplicati già analizzati con successo
                twin_doc = next(
                    (
                        d
                        for d in self.db.get_by_hash(cur_hash)
                        if d.get("status") == "ok" and d.get("file_path") != str(file_path)
                    ),
                    None,
                )
                if twin_doc:
                    self.progress.current_stage = "indicizzazione"
                    await self._broadcast()
                    twin_full = self.db.get_document(twin_doc["id"])
                    twin_tags = twin_full.tags if twin_full else []
                    twin_text = twin_doc.get("full_text") or ""
                    chunks = chunk_text(twin_text)
                    embeddings = self.embedder.embed_texts(chunks) if chunks else []
                    cloned_data = {
                        "file_path": str(file_path),
                        "file_name": file_path.name,
                        "file_hash": cur_hash,
                        "file_size": stat.st_size,
                        "mtime": mtime_cur,
                        "categoria": twin_doc["categoria"],
                        "titolo_parlante": twin_doc["titolo_parlante"],
                        "sintesi": twin_doc["sintesi"],
                        "data_documento": twin_doc["data_documento"],
                        "data_scadenza": twin_doc["data_scadenza"],
                        "importo": twin_doc["importo"],
                        "valuta": twin_doc["valuta"],
                        "beneficiario": twin_doc["beneficiario"],
                        "causale": twin_doc["causale"],
                        "persona": twin_doc["persona"],
                        "confidenza": twin_doc["confidenza"],
                        "status": "ok",
                        "error_message": None,
                        "ocr_used": bool(twin_doc.get("ocr_used")),
                        "full_text": twin_text,
                    }
                    self.db.upsert_document(
                        cloned_data, tags=twin_tags, chunks=list(zip(chunks, embeddings))
                    )
                    self.db.log_scan_event(str(file_path), "ok", "Metadati clonati da duplicato SHA-256")
                    self.progress.processed_files += 1
                    await self._broadcast()
                    continue

                # 3. Estrazione testo / OCR + pre-calcolo embeddings in background (Lookahead Pipeline)
                self.progress.current_stage = "estrazione"
                await self._broadcast()

                # Se non già pre-caricato nella cache lookahead, avvia estrazione ora
                if file_path in prefetch_tasks:
                    text, ocr_used, err, pre_chunks_data = await prefetch_tasks.pop(file_path)
                else:
                    text, ocr_used, err = await asyncio.to_thread(
                        extract_text,
                        file_path,
                        ocr_lang=self.settings.ocr_lang,
                        min_native_chars=self.settings.min_native_chars,
                    )
                    pre_chunks_data = None

                # Avvia in anticipo su CPU l'estrazione+embedding dei prossimi 2 file mentre la GPU lavora
                for next_fp in all_files[idx + 1 : idx + 3]:
                    if next_fp not in prefetch_tasks and len(prefetch_tasks) < 2:
                        is_nx_excl, _ = should_exclude(next_fp, source_dir)
                        if not is_nx_excl:
                            prefetch_tasks[next_fp] = asyncio.create_task(
                                self._prefetch_extract_and_embed(next_fp)
                            )

                if ocr_used:
                    self.progress.current_stage = "ocr"
                    await self._broadcast()

                image_bytes: bytes | None = None
                image_mime = "image/png"
                if self.settings.llm_provider == "gemini" and (
                    not text.strip() or (ocr_used and len(text.strip()) < 350)
                ):
                    image_bytes, image_mime = self._load_visual_bytes(file_path)

                if (err or not text.strip()) and image_bytes is None:
                    self.progress.error_files += 1
                    err_msg = err or "Nessun testo estratto dal documento."
                    self.db.log_scan_event(str(file_path), "error", err_msg)
                    error_record = {
                        "file_path": str(file_path),
                        "file_name": file_path.name,
                        "file_hash": cur_hash,
                        "file_size": stat.st_size,
                        "mtime": mtime_cur,
                        "categoria": "Altro",
                        "titolo_parlante": file_path.name,
                        "sintesi": f"Errore estrazione: {err_msg}",
                        "status": "error",
                        "error_message": err_msg,
                        "ocr_used": ocr_used,
                        "full_text": "",
                    }
                    self.db.upsert_document(error_record, tags=["errore"], chunks=[])
                    await self._broadcast()
                    continue

                # 4. Analisi LLM metadati (con eventuale supporto Gemini Vision)
                self.progress.current_stage = "analisi_llm"
                await self._broadcast()

                if image_bytes is not None:
                    extraction = await self.llm.extract_metadata(
                        text, str(rel_path), image_bytes=image_bytes, image_mime=image_mime
                    )
                else:
                    extraction = await self.llm.extract_metadata(text, str(rel_path))

                # Non sovrascrivere un documento già 'ok' se l'LLM è andato in fallback (confidenza <= 0.25)
                if (
                    existing_doc
                    and existing_doc.get("status") == "ok"
                    and extraction.confidenza <= 0.25
                ):
                    self.progress.skipped_files += 1
                    self.db.log_scan_event(
                        str(file_path), "skipped", "Mantenuti metadati OK esistenti (fallback LLM)"
                    )
                    await self._broadcast()
                    continue

                # Applica regole deterministiche pre-LLM su percorso/nome file (priorità esplicita a nome/cartella)
                rule_cat, rule_tags = apply_deterministic_rules(rel_path)
                for rt in rule_tags:
                    if rt not in extraction.tags:
                        extraction.tags.append(rt)
                if rule_cat:
                    extraction.categoria = rule_cat

                status = "needs_review" if extraction.confidenza < 0.5 else "ok"
                if status == "needs_review":
                    self.progress.session_needs_review += 1

                # 5. Indicizzazione vettoriale e FTS (usa i chunk pre-calcolati in lookahead se presenti)
                self.progress.current_stage = "indicizzazione"
                await self._broadcast()

                if pre_chunks_data is not None:
                    chunks_data = pre_chunks_data
                else:
                    chunks = chunk_text(text)
                    embeddings = await asyncio.to_thread(self.embedder.embed_texts, chunks) if chunks else []
                    chunks_data = list(zip(chunks, embeddings))

                record_data = {
                    "file_path": str(file_path),
                    "file_name": file_path.name,
                    "file_hash": cur_hash,
                    "file_size": stat.st_size,
                    "mtime": mtime_cur,
                    "categoria": extraction.categoria,
                    "titolo_parlante": extraction.titolo_parlante,
                    "sintesi": extraction.sintesi,
                    "data_documento": extraction.data_documento,
                    "data_scadenza": extraction.data_scadenza,
                    "importo": extraction.importo,
                    "valuta": extraction.valuta,
                    "beneficiario": extraction.beneficiario,
                    "causale": extraction.causale,
                    "persona": extraction.persona,
                    "confidenza": extraction.confidenza,
                    "status": status,
                    "error_message": None,
                    "ocr_used": ocr_used,
                    "full_text": text,
                }

                self.db.upsert_document(record_data, tags=extraction.tags, chunks=chunks_data)
                self.db.log_scan_event(str(file_path), status, "Documento indicizzato con successo")
                self.progress.processed_files += 1
                process_durations.append(time.time() - file_start_time)
                if len(process_durations) > 15:
                    process_durations.pop(0)
                remaining_after = max(0, self.progress.total_files - (idx + 1))
                avg_sec = sum(process_durations) / len(process_durations)
                self.progress.eta_seconds = int(avg_sec * remaining_after)
                await self._broadcast()

            # Pruning sicuro dei record orfani solo se la scansione è completata e la cartella ha file
            if all_files and not self._pause_requested:
                for doc_id, doc_path in self.db.list_all_paths():
                    if not Path(doc_path).exists():
                        self.db.delete_document(doc_id)
                        self.db.log_scan_event(doc_path, "pruned", "Record rimosso (file assente su disco)")

        except Exception as e:
            logger.exception("Eccezione durante la scansione: %s", e)
        finally:
            for t in prefetch_tasks.values():
                t.cancel()
            self.progress.running = False
            if not self.progress.paused:
                self.progress.current_stage = "completed"
                self.progress.eta_seconds = 0
            self.progress.current_file = ""
            await self._broadcast()
