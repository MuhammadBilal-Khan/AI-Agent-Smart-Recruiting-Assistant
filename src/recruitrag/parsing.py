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


def _read_pdf(p: Path) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    # Damaged files surface as many exception types inside pypdf.
    unreadable = (PyPdfError, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError)
    try:
        reader = PdfReader(str(p))
        page_count = len(reader.pages)
    except unreadable as error:
        raise ValueError(f"{p.name} is not a readable PDF document.") from error
    if page_count > MAX_PDF_PAGES:
        raise ValueError(f"{p.name} exceeds the {MAX_PDF_PAGES}-page PDF limit.")
    try:
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except unreadable as error:
        raise ValueError(f"{p.name} is not a readable PDF document.") from error


def _docx_lines(container, seen: set) -> list[str]:
    """Paragraphs and table cells in reading order; many resumes are laid out in tables."""
    from docx.table import Table

    lines: list[str] = []
    for block in container.iter_inner_content():
        if not isinstance(block, Table):
            lines.append(block.text)
            continue
        for row in block.rows:
            cells: list[list[str]] = []
            for cell in row.cells:
                if cell._tc in seen:  # merged cells are reported once per grid column
                    continue
                seen.add(cell._tc)
                content = [line for line in _docx_lines(cell, seen) if line.strip()]
                if content:
                    cells.append(content)
            if all(len(cell) == 1 for cell in cells):
                lines.append(" | ".join(cell[0] for cell in cells))
            else:
                lines.extend(line for cell in cells for line in cell)
    return lines


def _read_docx(p: Path) -> str:
    import docx
    from docx.opc.exceptions import PackageNotFoundError
    from lxml.etree import LxmlError

    try:
        with ZipFile(p) as archive:
            entries = archive.infolist()
    except BadZipFile as error:
        raise ValueError(f"{p.name} is not a valid DOCX document.") from error
    if len(entries) > MAX_DOCX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
        raise ValueError(f"{p.name} contains too much uncompressed document data.")
    try:
        document = docx.Document(str(p))
        seen: set = set()
        lines: list[str] = []
        for section in document.sections:  # contact details are often in the page header
            if not section.header.is_linked_to_previous:
                lines.extend(_docx_lines(section.header, seen))
        return "\n".join(lines + _docx_lines(document, seen))
    except (PackageNotFoundError, BadZipFile, LxmlError, KeyError, ValueError, AttributeError, RecursionError) as error:
        raise ValueError(f"{p.name} is not a valid DOCX document.") from error


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="ignore")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="ignore")


def read_file(path: str | Path) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Unsupported file type: {ext} ({p.name}). Use {sorted(SUPPORTED)}")
    if p.stat().st_size > MAX_UPLOAD_BYTES:
        raise ValueError(f"{p.name} exceeds the {MAX_UPLOAD_BYTES // 1024 // 1024} MB file limit.")
    if ext == ".pdf":
        text = _read_pdf(p)
    elif ext == ".docx":
        text = _read_docx(p)
    else:
        text = _decode_text(p.read_bytes())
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
