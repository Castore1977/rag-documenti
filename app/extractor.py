"""Modulo per l'estrazione testuale, OCR e chunking dei documenti."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from PIL import Image
import pymupdf as fitz  # PyMuPDF
import docx
import striprtf.striprtf
import pytesseract

from app.config import EXCLUDED_EXTENSIONS, EXCLUDED_PATH_PATTERNS


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tiff", ".bmp"}
TEXT_EXTENSIONS = {".txt", ".md", ".csv"}


def _check_exclusion_rules(rel_path: Path) -> tuple[bool, str]:
    """Verifica le regole di esclusione su un percorso relativo alla cartella sorgente."""
    # Controllo file o cartelle nascoste (solo rispetto alla cartella sorgente)
    if any(part.startswith(".") and part not in {".", ".."} for part in rel_path.parts):
        return True, "File o cartella nascosta"

    # Controllo estensione
    ext = rel_path.suffix.lower()
    if ext in EXCLUDED_EXTENSIONS:
        return True, f"Estensione esclusa: {ext}"

    # Controllo path patterns (solo sul percorso relativo)
    path_str = rel_path.as_posix().lower()
    for pattern in EXCLUDED_PATH_PATTERNS:
        if pattern.lower() in path_str:
            return True, f"Pattern escluso: {pattern}"

    return False, ""


def should_exclude(path: Path, source_dir: Path) -> tuple[bool, str]:
    """Determina se un file debba essere escluso dalla scansione."""
    # Calcola percorso relativo a source_dir per evitare falsi positivi sulle cartelle antenate
    try:
        rel_path = path.relative_to(source_dir)
    except ValueError:
        try:
            rel_path = path.resolve().relative_to(source_dir.resolve())
        except (ValueError, OSError):
            rel_path = path

    excluded, reason = _check_exclusion_rules(rel_path)
    if excluded:
        return True, reason

    # Protezione symlink: blocca link simbolici che puntano fuori da source_dir o a target esclusi
    if path.is_symlink():
        try:
            resolved_target = path.resolve()
            resolved_root = source_dir.resolve()
            target_rel = resolved_target.relative_to(resolved_root)
        except (ValueError, OSError):
            return True, "Symlink esterno alla cartella sorgente"
        target_excluded, target_reason = _check_exclusion_rules(target_rel)
        if target_excluded:
            return True, f"Symlink verso target escluso ({target_reason})"

    return False, ""


def compute_sha256(path: Path) -> str:
    """Calcola l'hash SHA256 di un file a blocchi di 64KB."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def extract_text(
    path: Path, ocr_lang: str = "ita+eng", min_native_chars: int = 80
) -> tuple[str, bool, str | None]:
    """Estrae testo da PDF, immagini, docx, rtf, odt o file di testo.

    Ritorna:
        (testo_estratto, ocr_used, error_message)
    """
    ext = path.suffix.lower()

    try:
        # 1. PDF (anche se il nome file ha estensione malformata es. "...2012pdf" con magic bytes %PDF-)
        is_pdf = ext == ".pdf"
        if not is_pdf and ext not in IMAGE_EXTENSIONS and ext not in TEXT_EXTENSIONS:
            try:
                with open(path, "rb") as f:
                    is_pdf = f.read(5) == b"%PDF-"
            except OSError:
                is_pdf = False

        if is_pdf:
            doc = fitz.open(path)
            extracted_pages = []
            for page in doc:
                extracted_pages.append(page.get_text())
            full_native_text = "\n".join(extracted_pages).strip()

            if len(full_native_text) >= min_native_chars:
                return full_native_text, False, None

            # Fallback OCR (max prime 6 pagine a 140 DPI, parallelizzato sui core CPU)
            max_pages = min(6, len(doc))
            page_images: list[Image.Image] = []
            for page_idx in range(max_pages):
                pix = doc[page_idx].get_pixmap(dpi=140)
                page_images.append(
                    Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                )

            def _ocr_single(img: Image.Image) -> str:
                try:
                    return pytesseract.image_to_string(img, lang=ocr_lang).strip()
                except Exception:
                    return pytesseract.image_to_string(img, lang="eng").strip()

            if len(page_images) <= 1:
                ocr_pages = [_ocr_single(img) for img in page_images]
            else:
                with ThreadPoolExecutor(max_workers=min(4, len(page_images))) as pool:
                    ocr_pages = list(pool.map(_ocr_single, page_images))

            ocr_full_text = "\n\n".join(p for p in ocr_pages if p).strip()
            return ocr_full_text, True, None

        # 2. Immagini
        if ext in IMAGE_EXTENSIONS:
            with Image.open(path) as img:
                try:
                    text = pytesseract.image_to_string(img, lang=ocr_lang)
                except Exception:
                    text = pytesseract.image_to_string(img, lang="eng")
            return text.strip(), True, None

        # 3. File di testo (txt, md, csv)
        if ext in TEXT_EXTENSIONS:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return f.read().strip(), False, None
            except UnicodeDecodeError:
                with open(path, "r", encoding="latin-1") as f:
                    return f.read().strip(), False, None

        # 4. Documenti DOCX
        if ext == ".docx":
            doc = docx.Document(path)
            paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_text:
                        paragraphs.append(row_text)
            return "\n".join(paragraphs).strip(), False, None

        # 5. RTF
        if ext == ".rtf":
            try:
                with open(path, "r", encoding="utf-8") as f:
                    raw = f.read()
            except UnicodeDecodeError:
                with open(path, "r", encoding="latin-1") as f:
                    raw = f.read()
            text = striprtf.striprtf.rtf_to_text(raw)
            return text.strip(), False, None

        # 6. ODT
        if ext == ".odt":
            with zipfile.ZipFile(path) as z:
                xml_data = z.read("content.xml")
            tree = ET.fromstring(xml_data)
            # Estrae tutto il testo dai paragrafi e titoli inclusi i tag figli (span, link, ecc.)
            paragraphs = []
            for elem in tree.iter():
                if elem.tag.endswith(("}p", "}h")) or elem.tag in {"p", "h"}:
                    para_text = "".join(elem.itertext()).strip()
                    if para_text:
                        paragraphs.append(para_text)
            return "\n".join(paragraphs).strip(), False, None

        # 7. DOC (formato binario legacy via LibreOffice headless / antiword / catdoc)
        if ext == ".doc":
            soffice = shutil.which("soffice") or shutil.which("libreoffice")
            if soffice:
                with tempfile.TemporaryDirectory() as tmp:
                    subprocess.run(
                        [
                            soffice,
                            "--headless",
                            f"-env:UserInstallation=file://{tmp}/profile",
                            "--convert-to",
                            "txt:Text",
                            "--outdir",
                            tmp,
                            str(path),
                        ],
                        check=True,
                        capture_output=True,
                        timeout=30,
                    )
                    txt_file = Path(tmp) / f"{path.stem}.txt"
                    if txt_file.exists():
                        text = txt_file.read_text(encoding="utf-8", errors="replace")
                        return text.lstrip("\ufeff").strip(), False, None
            for tool in ("antiword", "catdoc"):
                if shutil.which(tool):
                    res = subprocess.run(
                        [tool, str(path)],
                        check=True,
                        capture_output=True,
                        timeout=30,
                    )
                    return res.stdout.decode("utf-8", errors="replace").strip(), False, None
            return "", False, "Nessun convertitore disponibile per .doc (soffice/antiword)"

        # Formato non supportato
        return "", False, f"Formato non supportato: {ext}"

    except Exception as e:
        return "", False, str(e)


def chunk_text(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    """Suddivide il testo in chunk di lunghezza fissa con overlap."""
    cleaned = text.strip()
    if not cleaned:
        return []

    if len(cleaned) <= chunk_size:
        return [cleaned]

    step = max(1, chunk_size - overlap)
    chunks: list[str] = []
    start = 0

    while start < len(cleaned):
        end = min(start + chunk_size, len(cleaned))
        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(cleaned):
            break
        start += step

    return chunks
