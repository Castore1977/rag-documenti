"""Configurazione dell'applicazione RAG Documenti."""

import json
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

CATEGORIES: list[str] = [
    "Pagamenti",
    "Alimenti",
    "Garanzie",
    "Documenti di identità",
    "Condominio",
    "Casa",
    "Certificati",
    "Scontrini",
    "Fisco e Tasse",
    "Salute e Sanità",
    "Utenze e Bollette",
    "Auto e Multe",
    "Banca e Finanza",
    "Assicurazioni",
    "Lavoro e Previdenza",
    "Contratti e Legale",
    "Manuali e Documentazione",
    "Ricette",
    "Altro",
]

EXCLUDED_EXTENSIONS: set[str] = {
    ".gddoc",
    ".zip",
    ".novabackup",
    ".awp",
    ".pdt",
    ".pages",
    ".exe",
    ".dll",
    ".bin",
    ".tmp",
}

EXCLUDED_PATH_PATTERNS: list[str] = [
    "psw_",
    "password",
    ".git",
    "__pycache__",
    "node_modules",
]


class Settings(BaseSettings):
    """Impostazioni di configurazione dell'applicazione."""

    model_config = SettingsConfigDict(
        env_prefix="RAG_",
        extra="ignore",
    )

    source_dir: Path = Field(default_factory=lambda: Path.home() / "Documents")
    db_path: Path = Path("data/rag_documenti.db")
    llm_provider: Literal["local", "gemini"] = "local"
    local_llm_url: str = "http://127.0.0.1:8081/v1"
    local_llm_model: str = "qwen3-coder-30b"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    ocr_lang: str = "ita+eng"
    min_native_chars: int = 80
    scan_on_startup: bool = True
    max_workers: int = 2
    config_file: Path = Path("config.auto.json")


def load_settings(config_path: Path | str | None = None) -> Settings:
    """Carica i settings considerando file JSON di override se presente."""
    target_file = Path(config_path) if config_path else Path("config.auto.json")
    overrides = {}
    if target_file.exists():
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                overrides = json.load(f)
        except Exception:
            overrides = {}

    settings = Settings(**overrides)
    if config_path:
        settings.config_file = Path(config_path)
    return settings


def save_user_settings(updates: dict, config_path: Path | str | None = None) -> Settings:
    """Aggiorna e salva le impostazioni utente su file JSON."""
    current = load_settings(config_path=config_path)
    target_file = Path(config_path) if config_path else current.config_file

    data = {}
    if target_file.exists():
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}

    data.update(updates)

    # Assicura esistenza cartella padre se necessario
    if target_file.parent and str(target_file.parent) != ".":
        target_file.parent.mkdir(parents=True, exist_ok=True)

    with open(target_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    return load_settings(config_path=target_file)
