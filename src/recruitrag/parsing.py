"""Read resumes from PDF, DOCX, TXT or MD and normalise the text."""

from __future__ import annotations

import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

SUPPORTED = {".pdf", ".docx", ".txt", ".md"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_TOTAL_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_DOCX_ENTRIES = 1000
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024


def read_file(path: str | Path) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Unsupported file type: {ext} ({p.name}). Use {sorted(SUPPORTED)}")
    if p.stat().st_size > MAX_UPLOAD_BYTES:
        raise ValueError(f"{p.name} exceeds the {MAX_UPLOAD_BYTES // 1024 // 1024} MB file limit.")
    if ext == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import FileNotDecryptedError, PdfReadError

        try:
            reader = PdfReader(str(p))
            if len(reader.pages) > MAX_PDF_PAGES:
                raise ValueError(f"{p.name} exceeds the {MAX_PDF_PAGES}-page PDF limit.")
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except (FileNotDecryptedError, PdfReadError) as error:
            raise ValueError(f"{p.name} is not a readable PDF document.") from error
    elif ext == ".docx":
        import docx
        from docx.opc.exceptions import PackageNotFoundError

        try:
            with ZipFile(p) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_DOCX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError(f"{p.name} contains too much uncompressed document data.")
        except BadZipFile as e:
            raise ValueError(f"{p.name} is not a valid DOCX document.") from e
        try:
            d = docx.Document(str(p))
        except PackageNotFoundError as error:
            raise ValueError(f"{p.name} is not a valid DOCX document.") from error
        text = "\n".join(par.text for par in d.paragraphs)
    else:
        text = p.read_text(encoding="utf-8", errors="ignore")
    return clean_text(text)


def read_bytes(name: str, data: bytes) -> str:
    """Read an uploaded file (used by the API and the UI)."""
    import tempfile

    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError(f"Unsupported file type: {suffix} ({Path(name).name}). Use {sorted(SUPPORTED)}")
    if not data:
        raise ValueError(f"{Path(name).name} is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"{Path(name).name} exceeds the {MAX_UPLOAD_BYTES // 1024 // 1024} MB file limit.")
    with tempfile.TemporaryDirectory(prefix="recruitrag-") as temp_dir:
        path = Path(temp_dir) / f"resume{suffix}"
        path.write_bytes(data)
        return read_file(path)


def clean_text(text: str) -> str:
    text = text.replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def load_folder(folder: str | Path) -> dict[str, str]:
    """Return {candidate_id: raw_text} for every supported file in a folder."""
    out: dict[str, str] = {}
    for p in sorted(Path(folder).iterdir()):
        if p.suffix.lower() in SUPPORTED and p.is_file():
            out[p.stem] = read_file(p)
    return out
