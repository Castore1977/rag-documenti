#!/usr/bin/env python3
"""Script per rimuovere in sicurezza i file duplicati (mantiene 1 copia per hash SHA-256).

Uso:
  .venv/bin/python cleanup_duplicates.py           # Anteprima (dry-run, non elimina nulla)
  .venv/bin/python cleanup_duplicates.py --apply   # Sposta i duplicati nel cestino e aggiorna il DB
"""

import argparse
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import load_settings
from app.db import Database
from app.extractor import should_exclude

COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)(?=\.[^.]+$)|\bcopia\b", re.IGNORECASE)


def _trash_file(target_path: Path) -> str:
    """Sposta il file nel cestino di sistema (gio trash) o lo elimina."""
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


def _keeper_sort_key(file_info: dict[str, Any]) -> tuple[int, int, int]:
    """Ordina i candidati mettendo per primo il file migliore da conservare."""
    name = str(file_info.get("file_name") or "")
    path = str(file_info.get("file_path") or "")
    has_copy_marker = 1 if COPY_SUFFIX_RE.search(name) else 0
    return (has_copy_marker, len(path), int(file_info.get("id", 0)))


def cleanup_all_duplicates(
    db: Database, source_dir: Path, dry_run: bool = True
) -> dict[str, Any]:
    """Individua i duplicati SHA-256, conserva 1 copia per gruppo e rimuove le altre."""
    source_root = source_dir.resolve()
    groups = db.get_duplicates()
    removed: list[dict[str, Any]] = []
    errors: list[str] = []

    for g in groups:
        if g.get("file_hash") == "empty":
            continue
        files = sorted(g.get("files", []), key=_keeper_sort_key)
        if len(files) < 2:
            continue

        keeper = files[0]
        for dup in files[1:]:
            doc_id = int(dup["id"])
            raw_path = Path(dup["file_path"])
            try:
                target_path = raw_path.resolve()
                target_path.relative_to(source_root)
                is_excl, reason = should_exclude(target_path, source_root)
                if is_excl:
                    errors.append(f"Escluso ({reason}): {raw_path}")
                    continue
            except (ValueError, OSError) as exc:
                errors.append(f"Percorso non valido ({raw_path}): {exc}")
                continue

            if not dry_run:
                if target_path.is_file():
                    _trash_file(target_path)
                db.delete_document(doc_id)

            removed.append(
                {
                    "id": doc_id,
                    "removed_path": str(raw_path),
                    "kept_path": str(keeper["file_path"]),
                }
            )

    return {
        "dry_run": dry_run,
        "groups_checked": len(groups),
        "removed_count": len(removed),
        "removed": removed,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rimuove i file duplicati mantenendo 1 copia per hash SHA-256."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Esegue realmente lo spostamento nel cestino e la rimozione dal DB.",
    )
    args = parser.parse_args()

    settings = load_settings()
    db = Database(settings.db_path)
    result = cleanup_all_duplicates(db, Path(settings.source_dir), dry_run=not args.apply)

    mode = "ANTEPRIMA (dry-run)" if result["dry_run"] else "APPLICATO"
    print(f"[{mode}] Gruppi duplicati: {result['groups_checked']} | File da rimuovere: {result['removed_count']}")
    for item in result["removed"]:
        print(f"  - RIMUOVE: {item['removed_path']}")
        print(f"    MANTIENE: {item['kept_path']}")
    if result["errors"]:
        print("Errori/Saltati:")
        for err in result["errors"]:
            print(f"  ! {err}")
    if result["dry_run"] and result["removed_count"] > 0:
        print("\nEsegui con --apply per spostare i duplicati nel cestino.")


if __name__ == "__main__":
    main()
