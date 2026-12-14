"""Read resumes from PDF, DOCX, TXT or MD and normalise the text."""

from __future__ import annotations

import re
from pathlib import Path

SUPPORTED = {".pdf", ".docx", ".txt", ".md"}


def read_file(path: str | Path) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"Unsupported file type: {ext} ({p.name}). Use {sorted(SUPPORTED)}")
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(p))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    elif ext == ".docx":
        import docx

        d = docx.Document(str(p))
        text = "\n".join(par.text for par in d.paragraphs)
    else:
        text = p.read_text(encoding="utf-8", errors="ignore")
    return clean_text(text)


def read_bytes(name: str, data: bytes) -> str:
    """Read an uploaded file (used by the API and the UI)."""
    import tempfile

    suffix = Path(name).suffix.lower()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        return read_file(tmp.name)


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
