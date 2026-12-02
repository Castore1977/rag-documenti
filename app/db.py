"""Gestione del database SQLite ibrido per RAG Documenti."""

import contextlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from app.models import DocumentRecord

ALLOWED_DOCUMENT_COLUMNS: frozenset[str] = frozenset(
    {
        "file_path",
        "file_name",
        "file_hash",
        "file_size",
        "mtime",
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
        "confidenza",
        "status",
        "error_message",
        "ocr_used",
        "manual_override",
        "full_text",
        "created_at",
        "updated_at",
    }
)


class Database:
    """Database SQLite con supporto FTS5, embeddings vettoriali e query SQL readonly."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Restituisce una connessione SQLite configurata."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        return conn

    def _init_db(self) -> None:
        """Inizializza tabelle, indici e FTS5."""
        with self._get_connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA foreign_keys = ON;")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT UNIQUE NOT NULL,
                    file_name TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    mtime REAL NOT NULL,
                    categoria TEXT NOT NULL,
                    titolo_parlante TEXT NOT NULL,
                    sintesi TEXT NOT NULL,
                    data_documento TEXT,
                    data_scadenza TEXT,
                    importo REAL,
                    valuta TEXT DEFAULT 'EUR',
                    beneficiario TEXT,
                    causale TEXT,
                    persona TEXT,
                    confidenza REAL DEFAULT 0.8,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    ocr_used INTEGER DEFAULT 0,
                    manual_override INTEGER DEFAULT 0,
                    full_text TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
            if "manual_override" not in cols:
                conn.execute("ALTER TABLE documents ADD COLUMN manual_override INTEGER DEFAULT 0;")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_file_hash ON documents(file_hash);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_categoria ON documents(categoria);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS document_tags (
                    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    tag TEXT NOT NULL,
                    PRIMARY KEY (doc_id, tag)
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_document_tags_tag ON document_tags(tag);"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding BLOB
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(doc_id);"
            )

            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    content,
                    chunk_id UNINDEXED,
                    doc_id UNINDEXED,
                    tokenize='unicode61'
                );
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scan_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    message TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )

    def get_by_path(self, file_path: str) -> dict[str, Any] | None:
        """Recupera un documento dal file_path comprensivo di tags."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM documents WHERE file_path = ?", (file_path,)
            )
            row = cursor.fetchone()
            if not row:
                return None
            doc_dict = dict(row)
            doc_dict["ocr_used"] = bool(doc_dict["ocr_used"])
            doc_dict["manual_override"] = bool(doc_dict.get("manual_override", 0))
            doc_dict["manual_override"] = bool(doc_dict.get("manual_override", 0))
            tags_cursor = conn.execute(
                "SELECT tag FROM document_tags WHERE doc_id = ?", (doc_dict["id"],)
            )
            doc_dict["tags"] = [r["tag"] for r in tags_cursor.fetchall()]
            return doc_dict

    def get_by_hash(self, file_hash: str) -> list[dict[str, Any]]:
        """Recupera tutti i documenti corrispondenti a un hash."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM documents WHERE file_hash = ?", (file_hash,)
            )
            rows = cursor.fetchall()
            results = []
            for r in rows:
                d = dict(r)
                d["ocr_used"] = bool(d["ocr_used"])
                d["manual_override"] = bool(d.get("manual_override", 0))
                tags_cursor = conn.execute(
                    "SELECT tag FROM document_tags WHERE doc_id = ?", (d["id"],)
                )
                d["tags"] = [t["tag"] for t in tags_cursor.fetchall()]
                results.append(d)
            return results

    def upsert_document(
        self,
        record_data: dict[str, Any],
        tags: list[str],
        chunks: list[tuple[str, bytes | None]],
    ) -> int:
        """Inserisce o aggiorna un documento, i suoi tag e i chunk associati."""
        with self._get_connection() as conn:
            file_path = record_data["file_path"]
            existing = conn.execute(
                "SELECT id FROM documents WHERE file_path = ?", (file_path,)
            ).fetchone()

            now_iso = datetime.now().isoformat()
            data = {k: v for k, v in record_data.items() if k in ALLOWED_DOCUMENT_COLUMNS}
            data["ocr_used"] = 1 if data.get("ocr_used") else 0
            if "manual_override" in data:
                data["manual_override"] = 1 if data["manual_override"] else 0
            data["updated_at"] = now_iso

            if existing:
                doc_id = existing["id"]
                data.pop("id", None)
                data.pop("created_at", None)
                fields = ", ".join([f"{k} = ?" for k in data.keys()])
                values = list(data.values()) + [doc_id]
                conn.execute(f"UPDATE documents SET {fields} WHERE id = ?", values)

                # Pulizia tag e chunk esistenti
                conn.execute("DELETE FROM document_tags WHERE doc_id = ?", (doc_id,))
                # Pulizia da chunks_fts e chunks
                chunk_ids = [
                    r["id"]
                    for r in conn.execute(
                        "SELECT id FROM chunks WHERE doc_id = ?", (doc_id,)
                    ).fetchall()
                ]
                if chunk_ids:
                    conn.executemany(
                        "DELETE FROM chunks_fts WHERE chunk_id = ?",
                        [(str(cid),) for cid in chunk_ids],
                    )
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            else:
                data.setdefault("created_at", now_iso)
                cols = ", ".join(data.keys())
                placeholders = ", ".join(["?"] * len(data))
                cursor = conn.execute(
                    f"INSERT INTO documents ({cols}) VALUES ({placeholders})",
                    list(data.values()),
                )
                doc_id = cursor.lastrowid

            # Inserimento tag
            for tag in set(tags):
                if tag.strip():
                    conn.execute(
                        "INSERT OR IGNORE INTO document_tags (doc_id, tag) VALUES (?, ?)",
                        (doc_id, tag.strip()),
                    )

            # Inserimento chunks
            for idx, (content, embedding) in enumerate(chunks):
                c_cursor = conn.execute(
                    """
                    INSERT INTO chunks (doc_id, chunk_index, content, embedding)
                    VALUES (?, ?, ?, ?)
                    """,
                    (doc_id, idx, content, embedding),
                )
                chunk_id = c_cursor.lastrowid
                conn.execute(
                    """
                    INSERT INTO chunks_fts (content, chunk_id, doc_id)
                    VALUES (?, ?, ?)
                    """,
                    (content, str(chunk_id), str(doc_id)),
                )

            return doc_id

    def update_document_metadata(
        self, doc_id: int, updates: dict[str, Any]
    ) -> DocumentRecord | None:
        """Aggiorna i metadati di un documento esistente."""
        with self._get_connection() as conn:
            existing = conn.execute(
                "SELECT id FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
            if not existing:
                return None

            upd = dict(updates)
            tags = upd.pop("tags", None)
            invalid_cols = set(upd.keys()) - ALLOWED_DOCUMENT_COLUMNS
            if invalid_cols:
                raise ValueError(f"Colonne non consentite: {sorted(invalid_cols)}")

            upd["updated_at"] = datetime.now().isoformat()
            if "ocr_used" in upd:
                upd["ocr_used"] = 1 if upd["ocr_used"] else 0
            if "manual_override" in upd:
                upd["manual_override"] = 1 if upd["manual_override"] else 0

            if upd:
                fields = ", ".join([f"{k} = ?" for k in upd.keys()])
                values = list(upd.values()) + [doc_id]
                conn.execute(f"UPDATE documents SET {fields} WHERE id = ?", values)

            if tags is not None:
                conn.execute("DELETE FROM document_tags WHERE doc_id = ?", (doc_id,))
                for t in set(tags):
                    if t.strip():
                        conn.execute(
                            "INSERT OR IGNORE INTO document_tags (doc_id, tag) VALUES (?, ?)",
                            (doc_id, t.strip()),
                        )

        return self.get_document(doc_id)

    def get_document(self, doc_id: int) -> DocumentRecord | None:
        """Restituisce il DocumentRecord corrispondente a doc_id."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
            if not row:
                return None
            doc_dict = dict(row)
            doc_dict["ocr_used"] = bool(doc_dict["ocr_used"])
            doc_dict["manual_override"] = bool(doc_dict.get("manual_override", 0))
            tags_rows = conn.execute(
                "SELECT tag FROM document_tags WHERE doc_id = ?", (doc_id,)
            ).fetchall()
            doc_dict["tags"] = [r["tag"] for r in tags_rows]
            # Rimuovi eventuale full_text che non fa parte del modello DocumentRecord
            doc_dict.pop("full_text", None)
            return DocumentRecord(**doc_dict)

    def list_documents(
        self,
        category: str | None = None,
        tag: str | None = None,
        persona: str | None = None,
        year: str | None = None,
        status: str | None = None,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DocumentRecord]:
        """Elenca i documenti filtrati secondo i parametri specificati."""
        query = "SELECT d.* FROM documents d WHERE 1=1"
        params: list[Any] = []

        if category:
            query += " AND d.categoria = ?"
            params.append(category)

        if tag:
            query += " AND d.id IN (SELECT doc_id FROM document_tags WHERE tag = ?)"
            params.append(tag)

        if persona:
            query += " AND d.persona = ?"
            params.append(persona)

        if year:
            query += " AND substr(d.data_documento, 1, 4) = ?"
            params.append(str(year))

        if status:
            query += " AND d.status = ?"
            params.append(status)

        if search:
            query += " AND (d.titolo_parlante LIKE ? OR d.sintesi LIKE ? OR d.file_name LIKE ?)"
            like_term = f"%{search}%"
            params.extend([like_term, like_term, like_term])

        query += " ORDER BY d.id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            results = []
            for r in rows:
                doc_dict = dict(r)
                doc_dict["ocr_used"] = bool(doc_dict["ocr_used"])
                doc_dict["manual_override"] = bool(doc_dict.get("manual_override", 0))
                tags_rows = conn.execute(
                    "SELECT tag FROM document_tags WHERE doc_id = ?", (doc_dict["id"],)
                ).fetchall()
                doc_dict["tags"] = [t["tag"] for t in tags_rows]
                doc_dict.pop("full_text", None)
                results.append(DocumentRecord(**doc_dict))
            return results

    def get_status_counts(self) -> dict[str, int]:
        """Restituisce i conteggi scomposti per stato dei documenti in archivio."""
        counts = {"total": 0, "ok": 0, "needs_review": 0, "error": 0}
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) as cnt FROM documents GROUP BY status"
            ).fetchall()
            for r in rows:
                st = r["status"]
                cnt = int(r["cnt"])
                counts["total"] += cnt
                if st in counts:
                    counts[st] = cnt
        return counts

    def delete_document(self, doc_id: int) -> bool:
        """Elimina un documento e tutti i relativi tag, chunk e voci FTS5."""
        with self._get_connection() as conn:
            existing = conn.execute(
                "SELECT id FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
            if not existing:
                return False
            conn.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (str(doc_id),))
            conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            return True

    def accept_all_needs_review(self) -> int:
        """Imposta status='ok' su tutti i documenti attualmente 'needs_review'."""
        now_iso = datetime.now().isoformat()
        with self._get_connection() as conn:
            cur = conn.execute(
                "UPDATE documents SET status = 'ok', updated_at = ? WHERE status = 'needs_review'",
                (now_iso,),
            )
            return int(cur.rowcount or 0)

    def reset_archive(self) -> None:
        """Azzera completamente i metadati e gli indici nel database (mantiene i file su disco)."""
        with self._get_connection() as conn:
            conn.execute("DELETE FROM chunks_fts;")
            conn.execute("DELETE FROM chunks;")
            conn.execute("DELETE FROM document_tags;")
            conn.execute("DELETE FROM documents;")
            conn.execute("DELETE FROM scan_logs;")

    def list_all_paths(self) -> list[tuple[int, str]]:
        """Restituisce tutte le coppie (id, file_path) presenti in archivio."""
        with self._get_connection() as conn:
            rows = conn.execute("SELECT id, file_path FROM documents").fetchall()
            return [(int(r["id"]), str(r["file_path"])) for r in rows]

    def get_indexed_map(self) -> dict[str, dict[str, Any]]:
        """Carica in una sola query la mappa file_path -> metadati base per il pre-check."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT id, file_path, mtime, file_hash, status, manual_override FROM documents"
            ).fetchall()
            res: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                d["manual_override"] = bool(d.get("manual_override", 0))
                res[str(d["file_path"])] = d
            return res

    def get_expiring_documents(self, days: int = 60) -> list[DocumentRecord]:
        """Restituisce documenti con data_scadenza tra 1 anno fa e i prossimi N giorni."""
        query = """
            SELECT * FROM documents
            WHERE data_scadenza IS NOT NULL
              AND data_scadenza != ''
              AND data_scadenza >= date('now', '-1 year')
              AND data_scadenza <= date('now', '+' || ? || ' days')
            ORDER BY data_scadenza ASC
        """
        with self._get_connection() as conn:
            rows = conn.execute(query, (days,)).fetchall()
            results = []
            for r in rows:
                doc_dict = dict(r)
                doc_dict["ocr_used"] = bool(doc_dict["ocr_used"])
                doc_dict["manual_override"] = bool(doc_dict.get("manual_override", 0))
                tags_rows = conn.execute(
                    "SELECT tag FROM document_tags WHERE doc_id = ?", (doc_dict["id"],)
                ).fetchall()
                doc_dict["tags"] = [t["tag"] for t in tags_rows]
                doc_dict.pop("full_text", None)
                results.append(DocumentRecord(**doc_dict))
            return results

    def get_duplicates(self) -> list[dict[str, Any]]:
        """Restituisce i file duplicati raggruppati per file_hash con count > 1."""
        query = """
            SELECT file_hash, COUNT(*) as count
            FROM documents
            GROUP BY file_hash
            HAVING count > 1
            ORDER BY count DESC
        """
        with self._get_connection() as conn:
            rows = conn.execute(query).fetchall()
            results = []
            for r in rows:
                f_hash = r["file_hash"]
                files_rows = conn.execute(
                    "SELECT id, file_path, file_name, file_size FROM documents WHERE file_hash = ?",
                    (f_hash,),
                ).fetchall()
                results.append(
                    {
                        "file_hash": f_hash,
                        "count": r["count"],
                        "files": [dict(fr) for fr in files_rows],
                    }
                )
            return results

    def fts_search(
        self,
        query: str,
        limit: int = 10,
        category: str | None = None,
        year: str | None = None,
        persona: str | None = None,
    ) -> list[dict[str, Any]]:
        """Esegue ricerca full-text con ranking FTS5 su chunks_fts con filtri opzionali."""
        if not query.strip():
            return []

        clean_query = query.strip()
        where_extra = []
        extra_params: list[Any] = []
        if category:
            where_extra.append("d.categoria = ?")
            extra_params.append(category)
        if year:
            where_extra.append("substr(d.data_documento, 1, 4) = ?")
            extra_params.append(str(year))
        if persona:
            where_extra.append("d.persona LIKE ?")
            extra_params.append(f"%{persona}%")

        extra_sql = (" AND " + " AND ".join(where_extra)) if where_extra else ""
        sql = f"""
            SELECT f.doc_id, f.chunk_id, snippet(chunks_fts, 0, '<b>', '</b>', '...', 25) AS snippet,
                   f.rank, d.file_path, d.file_name, d.titolo_parlante, d.categoria
            FROM chunks_fts f
            JOIN documents d ON CAST(f.doc_id AS INTEGER) = d.id
            WHERE chunks_fts MATCH ?{extra_sql}
            ORDER BY rank
            LIMIT ?
        """
        with self._get_connection() as conn:
            try:
                rows = conn.execute(sql, (clean_query, *extra_params, limit)).fetchall()
            except sqlite3.OperationalError:
                # Fallback sintassi sicura tokenizzando termini
                safe_query = " ".join([f'"{word}"' for word in clean_query.split() if word])
                if not safe_query:
                    return []
                rows = conn.execute(sql, (safe_query, *extra_params, limit)).fetchall()

            return [dict(r) for r in rows]

    def vector_search(
        self,
        query_vec: bytes,
        limit: int = 10,
        category: str | None = None,
        year: str | None = None,
        persona: str | None = None,
    ) -> list[dict[str, Any]]:
        """Calcola cosine similarity tra query_vec e gli embedding salvati con filtri opzionali."""
        q_arr = np.frombuffer(query_vec, dtype=np.float32)
        q_norm = np.linalg.norm(q_arr)
        if q_norm == 0:
            return []

        where_extra = ["c.embedding IS NOT NULL"]
        params: list[Any] = []
        if category:
            where_extra.append("d.categoria = ?")
            params.append(category)
        if year:
            where_extra.append("substr(d.data_documento, 1, 4) = ?")
            params.append(str(year))
        if persona:
            where_extra.append("d.persona LIKE ?")
            params.append(f"%{persona}%")

        sql = f"""
            SELECT c.id AS chunk_id, c.doc_id, c.chunk_index, c.content, c.embedding,
                   d.file_path, d.file_name, d.titolo_parlante, d.categoria
            FROM chunks c
            JOIN documents d ON c.doc_id = d.id
            WHERE {' AND '.join(where_extra)}
        """
        scored_results: list[dict[str, Any]] = []
        with self._get_connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            for r in rows:
                emb_bytes = r["embedding"]
                if not emb_bytes:
                    continue
                v_arr = np.frombuffer(emb_bytes, dtype=np.float32)
                if len(v_arr) != len(q_arr):
                    continue
                v_norm = np.linalg.norm(v_arr)
                score = 0.0 if v_norm == 0 else float(np.dot(q_arr, v_arr) / (q_norm * v_norm))
                scored_results.append(
                    {
                        "chunk_id": r["chunk_id"],
                        "doc_id": r["doc_id"],
                        "chunk_index": r["chunk_index"],
                        "content": r["content"],
                        "file_path": r["file_path"],
                        "file_name": r["file_name"],
                        "titolo_parlante": r["titolo_parlante"],
                        "categoria": r["categoria"],
                        "score": score,
                    }
                )

        scored_results.sort(key=lambda x: x["score"], reverse=True)
        return scored_results[:limit]

    def execute_readonly_sql(self, sql: str, max_rows: int = 1000) -> list[dict[str, Any]]:
        """Esegue una query SQL readonly previa rigida validazione, authorizer SQLite e URI mode=ro."""
        cleaned = sql.strip()
        if not cleaned:
            raise ValueError("Query SQL vuota.")

        # Blocca commenti SQL per evitare offuscamento o smuggling di statement
        if "--" in cleaned or "/*" in cleaned or "*/" in cleaned:
            raise ValueError("Commenti SQL non consentiti nella query readonly.")

        # Rilevamento parole chiave DML/DDL/transazionali vietate
        forbidden = re.compile(
            r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|ATTACH|DETACH|PRAGMA|CREATE|REPLACE|"
            r"TRUNCATE|EXEC|VACUUM|REINDEX|ANALYZE|BEGIN|COMMIT|ROLLBACK|SAVEPOINT|"
            r"RELEASE|LOAD_EXTENSION)\b",
            re.IGNORECASE,
        )
        if forbidden.search(cleaned):
            raise ValueError("Query non consentita: rilevata operazione DDL/DML vietata.")

        # Deve iniziare esclusivamente con SELECT o WITH
        if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
            raise ValueError("Solo query SELECT o WITH sono consentite.")

        # Controllo multipli statement: nessun ';' prima della fine
        body_without_trailing_semicolon = cleaned.rstrip("; \t\r\n")
        if ";" in body_without_trailing_semicolon:
            raise ValueError("Query multiple o statement concatenati non ammessi.")

        # Authorizer SQLite di difesa in profondità: ammette solo lettura/SELECT/funzioni sicure
        def _readonly_authorizer(
            action_code: int,
            arg1: str | None,
            arg2: str | None,
            db_name: str | None,
            trigger_name: str | None,
        ) -> int:
            if action_code in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ):
                return sqlite3.SQLITE_OK
            if action_code == sqlite3.SQLITE_FUNCTION:
                if arg2 and arg2.lower() == "load_extension":
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        # Progress handler anti-DoS (es. CTE ricorsive infinite)
        step_counter = {"ticks": 0}

        def _progress_guard() -> int:
            step_counter["ticks"] += 1
            return 1 if step_counter["ticks"] > 500 else 0

        # Connessione URI read-only con percent-encoding sicuro (gestisce spazi, #, ?, Windows)
        uri_path = f"{self.db_path.resolve().as_uri()}?mode=ro"
        with contextlib.closing(sqlite3.connect(uri_path, uri=True)) as ro_conn:
            ro_conn.row_factory = sqlite3.Row
            ro_conn.set_authorizer(_readonly_authorizer)
            ro_conn.set_progress_handler(_progress_guard, 1000)
            cursor = ro_conn.execute(cleaned)
            rows = cursor.fetchmany(max_rows)
            return [dict(r) for r in rows]

    def log_scan_event(self, file_path: str, status: str, message: str = "") -> None:
        """Registra un evento nella tabella scan_logs."""
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO scan_logs (file_path, status, message, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (file_path, status, message, datetime.now().isoformat()),
            )
