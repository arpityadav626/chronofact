"""
Turn any uploaded exhibit into plain text that BOTH the AI analyst and the citation gate read.

The vault keeps the original bytes untouched (hashes are over those bytes). This module is only a reader:
the same function feeds the model and the verifier, so a quote is always checked against exactly the text the model saw.

Supported: txt/csv/log/eml/md (decoded), json (Telegram/WhatsApp-style chat exports are flattened to one message per line),
html, docx (stdlib zip+xml), pdf (needs the optional `pypdf` package; without it the exhibit is vaulted but unreadable).
"""
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, List

MAX_CHARS = 2_000_000
TEXT_NOTE_NO_PDF = ""  # no placeholder text: an unreadable PDF contributes nothing the model could cite


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if data[:3] == b"\xef\xbb\xbf":
        data = data[3:]
    return data.decode("utf-8", errors="replace")


class _Strip(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article"}

    def __init__(self):
        super().__init__()
        self.out: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and not self._skip:
            self.out.append(" | ")
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def _html(data: bytes) -> str:
    p = _Strip()
    p.feed(_decode(data))
    text = "".join(p.out)
    text = re.sub(r"[ \t]*\|[ \t]*\n", "\n", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError):
        return ""
    xml = re.sub(r"</w:p>\s*</w:tc>", "</w:tc>", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    xml = re.sub(r"</w:tr>", "\n", xml)
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r" \| \n", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    xml = xml.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
    return re.sub(r"\n{3,}", "\n\n", xml).strip()


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
OCR_LANG = os.getenv("CHRONOFACT_OCR_LANG", "eng")


def ocr_engine():
    """Name of the OCR engine that is installed, or None. rapidocr = pip only; tesseract = separate program."""
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return "rapidocr"
    except ImportError:
        pass
    return "tesseract" if shutil.which("tesseract") else None


_rapid = None


def _ocr_image(data: bytes) -> str:
    """Best-effort text from an image. OCR can misread characters: callers label the result as OCR."""
    global _rapid
    eng = ocr_engine()
    try:
        if eng == "rapidocr":
            from rapidocr_onnxruntime import RapidOCR
            _rapid = _rapid or RapidOCR()
            res, _ = _rapid(data)
            if not res:
                return ""
            rows = sorted(res, key=lambda r: (round(r[0][0][1] / 12), r[0][0][0]))
            return "\n".join(r[1] for r in rows).strip()
        if eng == "tesseract":
            r = subprocess.run(["tesseract", "stdin", "stdout", "-l", OCR_LANG], input=data, capture_output=True, timeout=120)
            return r.stdout.decode("utf-8", errors="replace").strip()
    except Exception:
        return ""
    return ""


def _pdf_ocr(data: bytes) -> str:
    """Scanned PDF: render pages to images (needs pypdfium2) and OCR them."""
    if not ocr_engine():
        return ""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return ""
    try:
        pdf = pdfium.PdfDocument(data)
        out = []
        for i in range(min(len(pdf), 30)):
            img = pdf[i].render(scale=2).to_pil()
            buf = io.BytesIO(); img.save(buf, format="PNG")
            out.append(_ocr_image(buf.getvalue()))
        return "\n".join(t for t in out if t).strip()
    except Exception:
        return ""


def _pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader  # optional dependency
    except ImportError:
        return TEXT_NOTE_NO_PDF
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:400]).strip()
    except Exception:
        return ""


def _flatten_msg_text(t: Any) -> str:
    if isinstance(t, str):
        return t
    if isinstance(t, list):  # Telegram: list of strings / {"type":..,"text":..}
        return "".join(x if isinstance(x, str) else str(x.get("text", "")) for x in t if isinstance(x, (str, dict)))
    return str(t or "")


def _json(data: bytes) -> str:
    raw = _decode(data)
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    msgs = obj.get("messages") if isinstance(obj, dict) else obj if isinstance(obj, list) else None
    if isinstance(msgs, list) and msgs and all(isinstance(m, dict) for m in msgs[:5]):
        lines = []
        for m in msgs:
            when = m.get("date") or m.get("timestamp") or m.get("time") or ""
            who = m.get("from") or m.get("sender") or m.get("author") or m.get("sender_name") or ""
            text = _flatten_msg_text(m.get("text", m.get("body", m.get("content", ""))))
            if text or who:
                lines.append(f"[{when}] {who}: {text}".strip())
        if lines:
            return "\n".join(lines)
    return json.dumps(obj, indent=1, ensure_ascii=False)


def extract_text(filename: str, data: bytes) -> str:
    return extract_text_ex(filename, data)[0]


def extract_text_ex(filename: str, data: bytes):
    """(text, method). method is "text", "ocr" (read from pixels, may contain mistakes) or "" (nothing readable)."""
    ext = Path(filename or "").suffix.lower()
    method = "text"
    try:
        if ext in IMAGE_EXT:
            text, method = _ocr_image(data), "ocr"
        elif ext == ".pdf" or data[:5] == b"%PDF-":
            text = _pdf(data)
            if len(text.strip()) < 20:
                ocr = _pdf_ocr(data)
                if ocr:
                    text, method = ocr, "ocr"
        elif ext == ".docx" or (data[:2] == b"PK" and ext in ("", ".docx")):
            text = _docx(data)
        elif ext in (".html", ".htm"):
            text = _html(data)
        elif ext == ".json":
            text = _json(data)
        else:
            text = _decode(data)
    except Exception:
        text = ""
    return text[:MAX_CHARS], (method if text.strip() else "")
