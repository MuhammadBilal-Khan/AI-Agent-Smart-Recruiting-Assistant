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


_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _docx_children(element, tag: str):
    """Rows or cells of a table, including those inside content controls."""
    for child in element:
        if child.tag == _WORD + tag:
            yield child
        elif child.tag in {_WORD + "sdt", _WORD + "sdtContent", _WORD + "ins", _WORD + "customXml"}:
            yield from _docx_children(child, tag)


def _docx_paragraph(element, boxes: list) -> str:
    text = ""
    for child in element:
        if child.tag in {_FALLBACK, _WORD + "del", _WORD + "moveFrom", _WORD + "pPr", _WORD + "rPr"}:
            continue  # duplicates, deleted text and formatting
        if child.tag == _WORD + "txbxContent":
            boxes.append(child)
        elif child.tag == _WORD + "t":
            text += child.text or ""
        elif child.tag in {_WORD + "tab", _WORD + "ptab"}:
            text += "\t"
        elif child.tag in {_WORD + "br", _WORD + "cr"}:
            text += "\n"
        elif child.tag == _WORD + "noBreakHyphen":
            text += "-"
        else:
            text += _docx_paragraph(child, boxes)
    return text


def _docx_lines(container) -> list[str]:
    """Text in reading order, including tables, text boxes, content controls and tracked insertions."""
    lines: list[str] = []
    for block in container:
        if block.tag == _WORD + "p":
            boxes: list = []
            text = _docx_paragraph(block, boxes)
            for box in boxes:
                lines.extend(_docx_lines(box))
            lines.append(text)
        elif block.tag == _WORD + "tbl":
            for row in _docx_children(block, "tr"):
                cells = [[line for line in _docx_lines(cell) if line.strip()] for cell in _docx_children(row, "tc")]
                cells = [cell for cell in cells if cell]
                if all(len(cell) == 1 for cell in cells):
                    lines.append(" | ".join(cell[0] for cell in cells))
                else:
                    lines.extend(line for cell in cells for line in cell)
        elif block.tag in {_WORD + "sdt", _WORD + "sdtContent", _WORD + "ins", _WORD + "customXml"}:
            lines.extend(_docx_lines(block))
    return lines


def _docx_margins(document, kind: str) -> list[str]:
    """Header or footer lines, once each; contact details are often kept there."""
    lines: list[str] = []
    for section in document.sections:
        parts = [getattr(section, kind)]
        if section.different_first_page_header_footer:
            parts.insert(0, getattr(section, f"first_page_{kind}"))
        if document.settings.odd_and_even_pages_header_footer:
            parts.append(getattr(section, f"even_page_{kind}"))
        for part in parts:
            if not part.is_linked_to_previous:
                lines.extend(_docx_lines(part._element))
    lines = [line for line in dict.fromkeys(lines) if line.strip()]
    return [line for line in lines if not re.fullmatch(r"\W*(?:page\s*)?\d*(?:\s*(?:of|/)\s*\d+)?\W*", line, re.I)]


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
        lines = _docx_margins(document, "header") + _docx_lines(document.element.body) + _docx_margins(document, "footer")
        return "\n".join(lines)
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
