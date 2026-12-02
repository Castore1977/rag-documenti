"""Query Engine ibrido: classificazione intenti, NL-to-SQL e RAG ibrido (FTS5 + vettoriale)."""

import json
import logging
import re
from typing import Any

from app.db import Database
from app.embeddings import EmbeddingService
from app.llm_provider import LLMProvider
from app.models import QueryResponse, SourceCitation

logger = logging.getLogger(__name__)

SQL_INTENT_PATTERN = re.compile(
    r"\b(quanto|quanti|quante|somma|totale|totali|media|massimo|minimo|elenco|lista|elencami|mostrami|tutti|tutte|tutto|ultima volta|ultimo|ultimi|prima volta|primo|primi|speso|spesa|spese|pagato|pagamenti)\b"
    r"|\b(?:nel|del|nell'anno|anno|dal|al)\s+(?:19|20)\d{2}\b"
    r"|\b(?:19|20)\d{2}\b",
    re.IGNORECASE,
)


class QueryEngine:
    """Motore di interrogazione intelligente ibrido (SQL + RAG)."""

    def __init__(self, db: Database, llm: LLMProvider, embedder: EmbeddingService) -> None:
        self.db = db
        self.llm = llm
        self.embedder = embedder

    def classify_intent(self, question: str) -> str:
        """Classifica l'intento della domanda in 'sql' o 'rag'."""
        if SQL_INTENT_PATTERN.search(question):
            return "sql"
        return "rag"

    async def answer(
        self,
        question: str,
        limit: int = 10,
        category: str | None = None,
        year: str | None = None,
        persona: str | None = None,
    ) -> QueryResponse:
        """Risponde a una domanda in linguaggio naturale con modalità SQL o RAG (anche filtrata)."""
        intent = self.classify_intent(question)

        if intent == "sql":
            sql_response = await self._handle_sql(
                question, limit=limit, category=category, year=year, persona=persona
            )
            if sql_response is not None:
                return sql_response
            # Fallback su RAG se la query SQL fallisce o non produce righe
            logger.info("Fallback da SQL a modalità RAG per: %s", question)

        return await self._handle_rag(
            question, limit=limit, category=category, year=year, persona=persona
        )

    async def _handle_sql(
        self,
        question: str,
        limit: int = 10,
        category: str | None = None,
        year: str | None = None,
        persona: str | None = None,
    ) -> QueryResponse | None:
        """Genera ed esegue una query SQL read-only per rispondere alla domanda."""
        system_prompt = (
            "Sei un assistente esperto SQL specializzato in SQLite.\n"
            "Traduci la domanda dell'utente in una singola query SQL SELECT valida e sicura (solo lettura).\n\n"
            "Schema del database:\n"
            "Tabella `documents`:\n"
            "  - id (INTEGER PRIMARY KEY)\n"
            "  - file_path (TEXT)\n"
            "  - file_name (TEXT)\n"
            "  - file_hash (TEXT)\n"
            "  - file_size (INTEGER)\n"
            "  - mtime (REAL)\n"
            "  - categoria (TEXT)\n"
            "  - titolo_parlante (TEXT)\n"
            "  - sintesi (TEXT)\n"
            "  - data_documento (TEXT YYYY-MM-DD o YYYY)\n"
            "  - data_scadenza (TEXT YYYY-MM-DD)\n"
            "  - importo (REAL)\n"
            "  - valuta (TEXT)\n"
            "  - beneficiario (TEXT)\n"
            "  - causale (TEXT)\n"
            "  - persona (TEXT)\n"
            "  - confidenza (REAL)\n"
            "  - status (TEXT)\n"
            "Tabella `document_tags`:\n"
            "  - doc_id (INTEGER REFERENCES documents(id))\n"
            "  - tag (TEXT)\n\n"
            "Regole per la query:\n"
            "1. Usa ESCLUSIVAMENTE clausole SELECT (o WITH ... SELECT).\n"
            "2. Non modificare dati. Includi sempre le colonne rilevanti (es. id, titolo_parlante, data_documento, importo).\n"
            f"3. Aggiungi sempre LIMIT {limit} se non è una funzione aggregata globale (es. SUM, COUNT).\n"
            "4. Rispondi con un JSON valido con le seguenti chiavi:\n"
            '   {"sql": "SELECT ...", "explanation": "Breve spiegazione del razionale"}'
        )

        scope_parts = []
        if category:
            scope_parts.append(f"categoria = '{category}'")
        if year:
            scope_parts.append(f"substr(data_documento, 1, 4) = '{year}'")
        if persona:
            scope_parts.append(f"persona LIKE '%{persona}%'")
        scope_note = (
            f"\nVincoli di filtro obbligatori da includere in WHERE: {' AND '.join(scope_parts)}"
            if scope_parts
            else ""
        )
        user_prompt = f"Domanda utente: {question}{scope_note}"

        try:
            raw_json = await self.llm.chat_completion(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_mode=True,
            )
            cleaned = self.llm._extract_json_block(raw_json)
            parsed = json.loads(cleaned)
            sql_query = parsed.get("sql", "").strip()
            if not sql_query:
                return None

            rows = self.db.execute_readonly_sql(sql_query)
            if not rows:
                return None

            # Sintesi finale della risposta tramite LLM
            answer_system_prompt = (
                "Sei un assistente per l'archivio documentale.\n"
                "Rispondi alla domanda dell'utente in italiano chiaro e conciso basandoti ESCLUSIVAMENTE "
                "sui dati estratti dalla query SQL fornita.\n"
                "Includi i valori esatti (es. date, importi, nominativi, titoli) ricavati dai dati."
            )
            answer_user_prompt = (
                f"Domanda: {question}\n\n"
                f"Query SQL eseguita: {sql_query}\n\n"
                f"Risultati estratti:\n{json.dumps(rows, ensure_ascii=False, default=str)}"
            )

            final_answer = await self.llm.chat_completion(
                system_prompt=answer_system_prompt,
                user_prompt=answer_user_prompt,
                json_mode=False,
            )

            citations: list[SourceCitation] = []
            seen_doc_ids: set[int] = set()

            for r in rows:
                doc_id = r.get("id") or r.get("doc_id")
                if doc_id and isinstance(doc_id, int) and doc_id not in seen_doc_ids:
                    seen_doc_ids.add(doc_id)
                    doc_rec = self.db.get_document(doc_id)
                    if doc_rec:
                        snippet = f"{doc_rec.titolo_parlante} - {doc_rec.sintesi}"
                        citations.append(
                            SourceCitation(
                                doc_id=doc_rec.id,
                                file_name=doc_rec.file_name,
                                file_path=doc_rec.file_path,
                                titolo_parlante=doc_rec.titolo_parlante,
                                snippet=snippet,
                                data_documento=doc_rec.data_documento,
                                importo=doc_rec.importo,
                            )
                        )

            return QueryResponse(
                answer=final_answer.strip(),
                mode="sql",
                sql_used=sql_query,
                citations=citations,
            )

        except Exception as e:
            logger.warning("Esecuzione o generazione SQL fallita (%s).", e)
            return None

    async def _handle_rag(
        self,
        question: str,
        limit: int = 10,
        category: str | None = None,
        year: str | None = None,
        persona: str | None = None,
    ) -> QueryResponse:
        """Esegue ricerca ibrida FTS5 + vettoriale e genera risposta con citazioni."""
        # 1. Ricerca FTS5
        fts_matches = self.db.fts_search(
            question, limit=limit, category=category, year=year, persona=persona
        )

        # 2. Ricerca Vettoriale
        vector_matches: list[dict[str, Any]] = []
        q_vec = self.embedder.embed_query(question)
        if q_vec:
            vector_matches = self.db.vector_search(
                q_vec, limit=limit, category=category, year=year, persona=persona
            )

        # Unione e deduplicazione documenti pertinenti
        candidate_docs: dict[int, dict[str, Any]] = {}

        for item in fts_matches:
            d_id = int(item["doc_id"])
            candidate_docs[d_id] = {
                "doc_id": d_id,
                "snippet": item.get("snippet", ""),
                "score": float(item.get("rank", 0.0)),
            }

        for item in vector_matches:
            d_id = int(item["doc_id"])
            if d_id not in candidate_docs:
                candidate_docs[d_id] = {
                    "doc_id": d_id,
                    "snippet": item.get("content", "")[:300],
                    "score": float(item.get("score", 0.0)),
                }

        # Fallback a ricerca LIKE nei metadati se nessun chunk trovato
        if not candidate_docs:
            like_matches = self.db.list_documents(
                search=question, category=category, year=year, persona=persona, limit=limit
            )
            for d in like_matches:
                candidate_docs[d.id] = {
                    "doc_id": d.id,
                    "snippet": d.sintesi,
                    "score": 0.5,
                }

        if not candidate_docs:
            return QueryResponse(
                answer="Non ho trovato documenti pertinenti nell'archivio per rispondere alla tua richiesta.",
                mode="rag",
                sql_used=None,
                citations=[],
            )

        # Costruzione contesto e citazioni
        context_blocks: list[str] = []
        citations: list[SourceCitation] = []

        for d_id, meta in list(candidate_docs.items())[:limit]:
            doc_rec = self.db.get_document(d_id)
            if not doc_rec:
                continue

            snippet = meta.get("snippet", doc_rec.sintesi)
            # Rimuove eventuali tag HTML residui da snippet FTS5
            clean_snippet = re.sub(r"<[^>]+>", "", snippet)

            citations.append(
                SourceCitation(
                    doc_id=doc_rec.id,
                    file_name=doc_rec.file_name,
                    file_path=doc_rec.file_path,
                    titolo_parlante=doc_rec.titolo_parlante,
                    snippet=clean_snippet[:300],
                    data_documento=doc_rec.data_documento,
                    importo=doc_rec.importo,
                )
            )

            context_blocks.append(
                f"[Doc #{doc_rec.id}] Titolo: {doc_rec.titolo_parlante} | Categoria: {doc_rec.categoria} | "
                f"Data: {doc_rec.data_documento or 'N/D'} | Importo: {doc_rec.importo or 'N/D'} {doc_rec.valuta} | "
                f"Beneficiario: {doc_rec.beneficiario or 'N/D'} | Persona: {doc_rec.persona or 'N/D'}\n"
                f"Sintesi: {doc_rec.sintesi}\n"
                f"Estratto testo: {clean_snippet}"
            )

        system_prompt = (
            "Sei un assistente per la consultazione di documenti personali e aziendali.\n"
            "Rispondi alla domanda dell'utente in italiano basandoti rigorosamente ed esclusivamente sul contesto fornito.\n"
            "Cita sempre i documenti pertinenti con il loro ID (es. [Doc #1]) e titolo parlante.\n"
            "Se il contesto non contiene dettagli sufficienti, esponi ciò che è noto e segnala chiaramente cosa manca."
        )

        user_prompt = (
            f"Domanda utente: {question}\n\n"
            f"Documenti disponibili:\n\n" + "\n\n---\n\n".join(context_blocks)
        )

        try:
            answer = await self.llm.chat_completion(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                json_mode=False,
            )
        except Exception as e:
            logger.error("Errore chat_completion RAG: %s", e)
            answer = "Si è verificato un errore durante l'elaborazione della risposta con il modello linguistico."

        return QueryResponse(
            answer=answer.strip(),
            mode="rag",
            sql_used=None,
            citations=citations,
        )
