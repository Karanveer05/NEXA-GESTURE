"""
Reading PDFs and Word files — robustly. (The leading underscore keeps the action loader from
treating this file as a tool; file_processor.py uses it.)

Why this exists
  * PDFs: the old code needed pdfplumber or PyPDF2 and silently returned nothing when neither was
    installed — which was the case on this PC. Now several readers are tried in turn (PyMuPDF first,
    then pdfplumber, pypdf, PyPDF2), password-protected files are reported as such, and pages with no
    text (scans) are read with OCR when an OCR engine is available.
  * Word: only the plain paragraphs were read. Tables (a quarter of a typical report), headers/footers
    and text boxes were ignored, and everything after 40,000 characters was dropped. Now the body is read
    in document order including tables, and long documents are summarised in chunks instead of cut off.
  * The real file type is decided from the file's first bytes, not just its extension: a PDF saved as
    ".docx" still works, and an old binary ".doc" gets an honest explanation.
"""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

MAX_OCR_PAGES = 12
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass
class Doc:
    text: str = ""
    pages: int = 0
    method: str = ""
    notes: list = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.text.strip()) and not self.error


# ── file sniffing ────────────────────────────────────────────────────────────

def sniff(path: Path) -> str:
    """'pdf' | 'docx' | 'doc' | 'text' | 'unknown' from the file's first bytes."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "unknown"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
            if "word/document.xml" in names:
                return "docx"
        except zipfile.BadZipFile:
            return "unknown"
        return "unknown"
    if head.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        return "doc"
    return "text"


def _tidy(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _limit(doc: Doc, max_chars: int) -> Doc:
    if max_chars and len(doc.text) > max_chars:
        doc.notes.append(f"Only the first {max_chars:,} of {len(doc.text):,} characters were read.")
        doc.text = doc.text[:max_chars]
    return doc


# ── PDF ──────────────────────────────────────────────────────────────────────

def _import_mupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        try:
            import fitz
            return fitz
        except ImportError:
            return None


class _Locked(Exception):
    pass


def _pages_mupdf(path: Path):
    mu = _import_mupdf()
    if mu is None:
        raise ImportError("PyMuPDF is not installed")
    doc = mu.open(str(path))
    try:
        if doc.needs_pass:
            raise _Locked()
        return [pg.get_text() for pg in doc]
    finally:
        doc.close()


def _pages_pdfplumber(path: Path):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return [(pg.extract_text() or "") for pg in pdf.pages]


def _pages_pypdf(path: Path):
    try:
        from pypdf import PdfReader
    except ImportError:
        from PyPDF2 import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise _Locked()
        except Exception:
            raise _Locked()
    return [(pg.extract_text() or "") for pg in reader.pages]


_BACKENDS = [("PyMuPDF", _pages_mupdf), ("pdfplumber", _pages_pdfplumber), ("pypdf", _pages_pypdf)]


def _ocr_page(path: Path, index: int) -> str:
    """OCR one page (rendered at 2x). Returns '' if no OCR engine / PyMuPDF is available."""
    mu = _import_mupdf()
    if mu is None:
        return ""
    try:
        from rapidocr_onnxruntime import RapidOCR
        import numpy as np
        doc = mu.open(str(path))
        try:
            pix = doc[index].get_pixmap(matrix=mu.Matrix(2, 2), alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        finally:
            doc.close()
        result, _ = RapidOCR()(img)
        return "\n".join(r[1] for r in (result or []))
    except Exception:
        return ""


def read_pdf(path: Path, max_chars: int = 200_000, ocr: bool = True) -> Doc:
    path = Path(path)
    pages: list[str] | None = None
    method, last_error, locked = "", "", False
    for name, fn in _BACKENDS:
        try:
            pages = fn(path)
            method = name
            break
        except _Locked:
            locked = True
            break
        except ImportError:
            continue
        except Exception as e:                       # corrupt for this reader — try the next one
            last_error = f"{type(e).__name__}: {e}"
            continue
    if locked:
        return Doc(error="This PDF is password-protected, so I can't read it. Remove the password and try again.")
    if pages is None:
        reason = last_error or "no PDF reader is installed (install PyMuPDF: pip install pymupdf)"
        return Doc(error=f"I couldn't open that PDF: {reason}.")

    doc = Doc(pages=len(pages), method=method)
    blank = [i for i, t in enumerate(pages) if len(t.strip()) < 30]
    if blank and ocr and len(blank) * 2 >= len(pages):                   # at least half the pages are scans
        todo = blank[:MAX_OCR_PAGES]
        read = 0
        for i in todo:
            text = _ocr_page(path, i)
            if text.strip():
                pages[i] = text
                read += 1
        if read:
            doc.method += "+OCR"
            doc.notes.append(f"{read} scanned page(s) were read with OCR"
                             + (f" (the first {MAX_OCR_PAGES} of {len(blank)})" if len(blank) > len(todo) else "") + ".")
        else:
            doc.notes.append(f"{len(blank)} page(s) are scanned images and no OCR engine could read them.")
    elif blank:
        doc.notes.append(f"{len(blank)} page(s) contain no text (images only).")
    doc.text = _tidy("\n\n".join(pages))
    if not doc.text:
        doc.error = ("That PDF has no text I can read — it looks like scanned images"
                     + (" and OCR is not available." if ocr else "."))
    return _limit(doc, max_chars)


# ── Word ─────────────────────────────────────────────────────────────────────

def _cell_row(cells) -> str:
    out = []
    for c in cells:
        t = re.sub(r"\s+", " ", c.text).strip()
        if not out or t != out[-1]:                    # merged cells repeat the same text
            out.append(t)
    return " | ".join(x for x in out if x)


def _docx_via_library(path: Path) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    document = Document(str(path))
    lines: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            p = Paragraph(child, document)
            t = p.text.strip()
            if not t:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            lines.append(("## " + t) if style.lower().startswith(("heading", "title")) else t)
        elif tag == "tbl":
            for row in Table(child, document).rows:
                line = _cell_row(row.cells)
                if line:
                    lines.append(line)
    seen = set(lines)
    for section in document.sections:                  # headers / footers, once each
        for part in (section.header, section.footer):
            for p in part.paragraphs:
                t = p.text.strip()
                if t and t not in seen and not re.fullmatch(r"[\d\s/ofPage-]*", t):
                    seen.add(t)
                    lines.append(f"[{'header' if part is section.header else 'footer'}] {t}")
    return "\n".join(lines)


def _docx_raw_xml(path: Path) -> str:
    """Every paragraph of word/document.xml, text boxes included (the fallback)."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    lines = []
    for p in root.iter(_W + "p"):
        parts = []
        for el in p.iter():
            if el.tag == _W + "t" and el.text:
                parts.append(el.text)
            elif el.tag in (_W + "tab", _W + "br"):
                parts.append(" ")
        t = "".join(parts).strip()
        if t:
            lines.append(t)
    return "\n".join(lines)


def read_docx(path: Path, max_chars: int = 200_000) -> Doc:
    path = Path(path)
    kind = sniff(path)
    if kind == "pdf":
        return read_pdf(path, max_chars)
    if kind == "doc":
        return Doc(error=("That is an old-style .doc file, which I can't read directly. Open it in Word and "
                          "use Save As → .docx (or PDF), then try again."))
    if kind != "docx":
        return Doc(error="That file is not a valid Word document (it may be damaged or a different format).")
    lib_text, raw_text, err = "", "", ""
    try:
        lib_text = _docx_via_library(path)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    try:
        raw_text = _docx_raw_xml(path)
    except Exception as e:
        err = err or f"{type(e).__name__}: {e}"
    doc = Doc(method="python-docx")
    # python-docx is the better read (order, tables, headings); the raw XML also sees text boxes.
    if len(lib_text) >= 0.6 * len(raw_text) and lib_text.strip():
        doc.text = lib_text
    elif raw_text.strip():
        doc.text, doc.method = raw_text, "xml"
        doc.notes.append("Read from the raw document XML (tables and headings may be flattened).")
    elif lib_text.strip():
        doc.text = lib_text
    doc.text = _tidy(doc.text)
    if not doc.text:
        doc.error = ("That Word file has no text I can read" + (f" ({err})." if err else
                     " — it may contain only images."))
    return _limit(doc, max_chars)


def read_document(path: Path, max_chars: int = 200_000) -> Doc:
    """PDF or Word, decided by the file's content."""
    kind = sniff(Path(path))
    if kind == "pdf":
        return read_pdf(path, max_chars)
    return read_docx(path, max_chars)


# ── long documents ───────────────────────────────────────────────────────────

def split_chunks(text: str, size: int = 30_000) -> list[str]:
    """Pieces of about `size` characters, cut at paragraph (or sentence) boundaries."""
    chunks, current, length = [], [], 0
    for para in re.split(r"\n{2,}|\n", text):
        while len(para) > size:                          # one giant paragraph: cut at a sentence
            cut = para.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            para, rest = para[:cut], para[cut:]
            current.append(para)
            chunks.append("\n".join(current))
            current, length, para = [], 0, rest.strip()
        if length + len(para) > size and current:
            chunks.append("\n".join(current))
            current, length = [], 0
        current.append(para)
        length += len(para) + 1
    if current:
        chunks.append("\n".join(current))
    return [c for c in chunks if c.strip()]


def summarise_long(text: str, ask, task: str = "Summarize this document concisely", limit: int = 40_000,
                   max_chunks: int = 8) -> str:
    """
    `ask(prompt) -> str` answers one prompt. Short text is one call; long text is summarised part by part
    and the partial summaries combined, so nothing after the first `limit` characters is silently lost.
    """
    if len(text) <= limit:
        return ask(f"{task}:\n\n{text}")
    chunks = split_chunks(text, 30_000)
    skipped = 0
    if len(chunks) > max_chunks:
        skipped = len(chunks) - max_chunks
        chunks = chunks[:max_chunks]
    partials = []
    for i, ch in enumerate(chunks, 1):
        partials.append(f"Part {i} of {len(chunks)}:\n" + ask(
            f"This is part {i} of {len(chunks)} of a long document. {task} — only this part, keeping the "
            f"important facts, names, numbers and conclusions:\n\n{ch}"))
    combined = "\n\n".join(partials)
    final = ask(f"These are summaries of consecutive parts of one long document. Combine them into one "
                f"coherent answer to this request: {task}.\n\n{combined}")
    if skipped:
        final += f"\n\n(Note: the document is very long; the last {skipped} part(s) were not included.)"
    return final
