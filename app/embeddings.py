"""Servizio per la generazione e gestione degli embeddings vettoriali."""

import logging
import numpy as np

logger = logging.getLogger(__name__)


class EmbeddingService:
    """Gestione lazy-loaded degli embeddings testuali con fallback silenzioso."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
        self.model_name = model_name
        self._model = None
        self._init_failed = False

    def _get_model(self):
        """Lazy loader del modello TextEmbedding."""
        if self._model is not None:
            return self._model
        if self._init_failed:
            return None

        try:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self.model_name)
            return self._model
        except Exception as e:
            logger.warning(
                "Inizializzazione fastembed fallita (%s). Fallback silenzioso a modalità FTS5-only.",
                e,
            )
            self._init_failed = True
            return None

    def embed_texts(self, texts: list[str]) -> list[bytes | None]:
        """Genera embeddings per una lista di testi, serializzati in bytes float32.

        Se il modello non è disponibile o fallisce, restituisce None per ciascun testo.
        """
        if not texts:
            return []

        model = self._get_model()
        if model is None:
            return [None] * len(texts)

        try:
            embeddings_gen = model.embed(texts)
            results: list[bytes | None] = []
            for emb in embeddings_gen:
                results.append(np.array(emb, dtype=np.float32).tobytes())
            return results
        except Exception as e:
            logger.warning("Errore durante il calcolo degli embeddings: %s", e)
            return [None] * len(texts)

    def embed_query(self, text: str) -> bytes | None:
        """Genera l'embedding serializzato per una singola query."""
        results = self.embed_texts([text])
        return results[0] if results else None
