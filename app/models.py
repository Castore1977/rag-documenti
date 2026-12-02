"""Modelli Pydantic per RAG Documenti."""

from typing import Literal
from pydantic import BaseModel, Field


class DocumentExtraction(BaseModel):
    """Estrazione strutturata generata dall'LLM per un documento."""

    categoria: str
    tags: list[str] = Field(default_factory=list)
    titolo_parlante: str
    sintesi: str
    data_documento: str | None = None
    data_scadenza: str | None = None
    importo: float | None = None
    valuta: str = "EUR"
    beneficiario: str | None = None
    causale: str | None = None
    persona: str | None = None
    confidenza: float = 0.8


class DocumentRecord(DocumentExtraction):
    """Record persistito nel database con metadati completi del file."""

    id: int
    file_path: str
    file_name: str
    file_hash: str
    file_size: int
    mtime: float
    status: Literal["ok", "needs_review", "skipped", "error"]
    error_message: str | None = None
    ocr_used: bool = False
    manual_override: bool = False
    created_at: str
    updated_at: str


class ScanProgress(BaseModel):
    """Stato di avanzamento della scansione ed indicizzazione."""

    running: bool
    paused: bool = False
    total_files: int
    processed_files: int
    skipped_files: int
    error_files: int
    session_needs_review: int = 0
    current_file: str = ""
    current_stage: str = "idle"
    started_at: str | None = None
    eta_seconds: int | None = None


class QueryRequest(BaseModel):
    """Richiesta di query dell'utente."""

    question: str
    limit: int = 10
    category: str | None = None
    year: str | None = None
    persona: str | None = None


class SourceCitation(BaseModel):
    """Citazione di una fonte documentale associata a una risposta."""

    doc_id: int
    file_name: str
    file_path: str
    titolo_parlante: str
    snippet: str
    data_documento: str | None = None
    importo: float | None = None


class QueryResponse(BaseModel):
    """Risposta sintetizzata con fonti e metadati di esecuzione."""

    answer: str
    mode: Literal["sql", "rag", "hybrid"]
    sql_used: str | None = None
    citations: list[SourceCitation] = Field(default_factory=list)


class HardwareProfile(BaseModel):
    """Profilo hardware del sistema per auto-tuning del motore locale."""

    os_name: str
    cpu_cores: int
    ram_gb: float
    gpu_name: str | None = None
    vram_mb: int = 0
    has_tesseract: bool = False
    has_pdftotext: bool = False
    has_llama_server: bool = False
    has_ollama: bool = False
    recommended_provider: Literal["local", "gemini"]
    recommended_local_model: str
    recommended_workers: int
