"""Listing course files and turning them into text a model can read. Standard library plus pypdf, no network here."""
import html
import io
import json
import logging
import re
import zipfile
from xml.etree import ElementTree

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)  # it warns about every odd font, which only floods the logs

MAX_PAGES_PER_CALL = 5
PAGE_LONG_SIDE_PX = 1400  # readable handwriting and small print, still about 150-300 KB per page as JPEG

MAX_CHARS = 30_000  # per tool call; longer files are read in pieces with `offset`
MAX_ZIP_PART_BYTES = 30_000_000  # a docx/pptx that unpacks to more than this is refused

TEXT_EXTENSIONS = {
    "txt", "md", "csv", "tsv", "json", "xml", "yaml", "yml", "log", "ini", "tex", "rst",
    "py", "c", "h", "cpp", "hpp", "cc", "java", "js", "ts", "m", "sql", "sh", "r", "ipynb", "cs", "go", "rs",
}
HTML_EXTENSIONS = {"html", "htm"}


class Unreadable(Exception):
    """The file is a kind this tool cannot turn into text; the message says why."""


def file_id(module_id: int, f: dict) -> str:
    # Names repeat inside a course (every page has an index.html), so the id is module + path inside the module.
    return f"{module_id}:{f.get('filepath') or '/'}{f['filename']}"


def iter_files(sections: list):
    for section in sections:
        for module in section.get("modules", []):
            for f in module.get("contents") or []:
                if f.get("type") == "file":
                    yield section, module, f


def list_files(sections: list, search: str | None = None, limit: int = 100) -> dict:
    """A course can hold hundreds of files, so only the first `limit` are returned, with the total and a hint."""
    needle = (search or "").casefold()
    out = []
    for section, module, f in iter_files(sections):
        if needle and not any(needle in (x or "").casefold() for x in (f["filename"], module.get("name"), section.get("name"))):
            continue
        out.append({
            "file_id": file_id(module["id"], f), "name": f["filename"], "size_bytes": f.get("filesize"),
            "type": f.get("mimetype"), "section": section.get("name"), "activity": module.get("name"),
        })
    limit = max(1, limit)
    result = {"total": len(out), "files": out[:limit]}
    if len(out) > limit:
        result["note"] = f"Showing {limit} of {len(out)} files. Narrow it with `search`, or raise `limit`."
    return result


def find_file(sections: list, wanted_id: str):
    for section, module, f in iter_files(sections):
        if file_id(module["id"], f) == wanted_id:
            return f
    return None


def _extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].casefold() if "." in name else ""


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1255"):  # cp1255 is what Hebrew Windows tools often save as
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>|<br\s*/?>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def _zip_xml(zf: zipfile.ZipFile, name: str):
    info = zf.getinfo(name)
    if info.file_size > MAX_ZIP_PART_BYTES:
        raise Unreadable("This document unpacks to something too large to read safely.")
    return ElementTree.fromstring(zf.read(name))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _paragraphs(root) -> list[str]:
    """Text of every paragraph (w:p in Word, a:p in PowerPoint), joining its runs."""
    out = []
    for p in root.iter():
        if _local(p.tag) == "p":
            line = "".join(t.text or "" for t in p.iter() if _local(t.tag) == "t")
            if line.strip():
                out.append(line)
    return out


def _docx(data: bytes):
    zf = zipfile.ZipFile(io.BytesIO(data))
    yield "", "\n".join(_paragraphs(_zip_xml(zf, "word/document.xml")))


def _pptx(data: bytes):
    zf = zipfile.ZipFile(io.BytesIO(data))
    slides = sorted((n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]))
    for n, name in enumerate(slides, 1):
        yield f"--- slide {n} ---\n", "\n".join(_paragraphs(_zip_xml(zf, name)))


def _pdf(data: bytes):
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable("This PDF is password protected.")
    for n, page in enumerate(reader.pages, 1):
        yield f"--- page {n} ---\n", page.extract_text() or ""


def text_pieces(data: bytes, name: str, mimetype: str | None):
    """Yield (label, text) pieces (a PDF page, a slide) so a long file can stop being read early. The label is
    only a heading such as "--- page 3 ---"; it is kept apart so a scanned PDF of empty pages still counts as empty."""
    ext, mime = _extension(name), (mimetype or "").casefold()
    try:
        if ext == "pdf" or mime == "application/pdf":
            yield from _pdf(data)
        elif ext == "docx":
            yield from _docx(data)
        elif ext == "pptx":
            yield from _pptx(data)
        elif ext in HTML_EXTENSIONS or mime == "text/html":
            yield "", _html_to_text(_decode(data))
        elif ext == "json" or ext in TEXT_EXTENSIONS or mime.startswith("text/") or mime in ("application/json", "application/xml"):
            yield "", _decode(data)
        else:
            kind = mimetype if mimetype and mimetype != "document/unknown" else (ext or "unknown")
            raise Unreadable(f"Reading {kind} files as text is not supported (PDF, Word, PowerPoint, HTML and plain "
                             "text/code are).")
    except Unreadable:
        raise
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        raise Unreadable("This looks like a damaged or unusual document, so its text could not be read.") from None
    except Exception as e:  # pypdf raises many kinds of errors on odd PDFs
        raise Unreadable(f"The text of this file could not be read ({type(e).__name__}).") from None


def read_window(data: bytes, name: str, mimetype: str | None, offset: int = 0) -> dict:
    """Return up to MAX_CHARS characters starting at `offset`, and the offset to continue from (None at the end)."""
    offset = max(0, offset)
    text, has_content, more = "", False, False
    for label, body in text_pieces(data, name, mimetype):
        has_content = has_content or bool(body.strip())
        text += label + body + "\n"
        if len(text) > offset + MAX_CHARS:
            more = True
            break
    window = text[offset:offset + MAX_CHARS]
    if not has_content:
        raise Unreadable("No text found in this file. If it is scanned pages or images, it has no text layer to read.")
    return {"text": window, "offset": offset, "next_offset": offset + MAX_CHARS if more else None}


def render_pages(data: bytes, first_page: int, count: int) -> tuple[list[bytes], int]:
    """Render PDF pages (1-based) to JPEG. Returns the images and the PDF's total page count."""
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as e:  # damaged or password protected
        raise Unreadable(f"This PDF could not be opened ({type(e).__name__}); it may be damaged or password protected.") from None
    total = len(pdf)
    first = max(1, first_page)
    if first > total:
        raise ValueError(f"This PDF has {total} pages; first_page={first_page} is past the end.")
    out = []
    for i in range(first - 1, min(total, first - 1 + max(1, min(count, MAX_PAGES_PER_CALL)))):
        page = pdf[i]
        width, height = page.get_size()
        image = page.render(scale=PAGE_LONG_SIDE_PX / max(width, height)).to_pil().convert("RGB")
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=80)
        out.append(buf.getvalue())
    return out, total


def is_pdf(f: dict) -> bool:
    return _extension(f["filename"]) == "pdf" or (f.get("mimetype") or "").casefold() == "application/pdf"


# What each way of reading a file is good and bad at. Every tool's description repeats its own entry, the file list
# shows them all once, and a file the text tool cannot read points at the others.
READING_OPTIONS = {
    "moodle_get_file": {
        "gives": "the file's text",
        "good": "works in every app; cheap in tokens; lets you read a long file piece by piece; nothing to download",
        "bad": "loses pictures, diagrams, formulas and layout; scanned or handwritten PDFs have no text; "
               "old .ppt, video, zip and other formats are not supported",
        "use_when": "the file is a normal PDF, Word, PowerPoint, HTML or text/code file and the words are what matter",
    },
    "moodle_get_file_pages": {
        "gives": "pictures of up to 5 PDF pages per call",
        "good": "you see what a human sees: handwriting, diagrams, formulas, scanned pages; works in any app that shows "
                "images in tool results; nothing to download",
        "bad": "PDF only; each page costs many tokens, so read only the pages you need; a few pages per call",
        "use_when": "the PDF is scanned or handwritten, or a figure or formula matters more than the words",
    },
    "moodle_get_file_link": {
        "gives": "a private link, valid 10 minutes for 3 downloads, to the original file",
        "good": "any file type, byte-for-byte; no size or token cost; you can process it with your own tools",
        "bad": "only helps if you can download a URL and keep the file (a shell or code sandbox with web access); "
               "chat-only apps cannot use it; the link is a secret, so do not post it anywhere",
        "use_when": "you have a computer or sandbox, or the file is a zip, video, .ppt or another format the other tools cannot read",
    },
}


def reading_options(link_enabled: bool) -> dict:
    return {k: v for k, v in READING_OPTIONS.items() if link_enabled or k != "moodle_get_file_link"}


def alternatives(f: dict, link_enabled: bool) -> list[str]:
    """What to try when the text tool cannot read this file."""
    out = []
    if is_pdf(f):
        out.append("moodle_get_file_pages (shows the pages as images; works for scanned or handwritten PDFs)")
    if link_enabled:
        out.append("moodle_get_file_link (a private download link to the original file, if you can download files)")
    return out
