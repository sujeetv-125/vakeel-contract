from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any
import zipfile

from charset_normalizer import from_bytes
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from pypdf import PdfReader
from pypdf.errors import PyPdfError


class DocumentParseError(ValueError):
    """A document cannot be parsed. The message is safe to show to API clients."""


@dataclass(frozen=True)
class ParsedDocument:
    """Extracted contract text along with optional 1-based PDF page spans."""

    text: str
    page_offsets: list[dict[str, int]] = field(default_factory=list)


_SNIFF_BYTES = 8192
_DOCX_XML_MEMBER = "word/document.xml"
_MAX_DOCX_XML_BYTES = 50 * 1024 * 1024  # 50 MB uncompressed XML cap (zip-bomb guard)
_MAX_DOCX_COMPRESSION_RATIO = 100.0
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_STANDALONE_PAGE_NUM_RE = re.compile(
    r"^\s*[-–—]?\s*(?:page\s+)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?\s*[-–—]?\s*$",
    re.IGNORECASE,
)
_RUNNING_PAGE_FOOTER_RE = re.compile(
    r"^[^\n]{0,160}\bpage\s+\d{1,4}\s+of\s+\d{1,4}\s*$",
    re.IGNORECASE,
)


def _normalize_page_text(raw: str) -> str:
    cleaned = raw.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{4,}", "\n\n\n", cleaned)


def _is_page_artifact_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    return bool(
        _STANDALONE_PAGE_NUM_RE.match(stripped)
        or _RUNNING_PAGE_FOOTER_RE.match(stripped)
    )


def _strip_page_artifacts(page_text: str) -> str:
    """Remove standalone page numbers and running ``Page X of Y`` lines at page edges."""

    lines = page_text.split("\n")
    while lines and (not lines[0].strip() or _is_page_artifact_line(lines[0])):
        lines.pop(0)
    while lines and (not lines[-1].strip() or _is_page_artifact_line(lines[-1])):
        lines.pop()
    return "\n".join(lines)


def detect_content_mismatch(path: str | Path, extension: str) -> str | None:
    """Return a user-facing message when the file content contradicts its extension.

    Extensions are trivially spoofed, so the file signature is checked as well:
    a PDF must carry ``%PDF-``, a TXT must not look binary, and a DOCX must be a
    valid ZIP archive containing ``word/document.xml``.
    """

    target = Path(path)
    with target.open("rb") as handle:
        head = handle.read(_SNIFF_BYTES)

    if extension == ".pdf":
        if b"%PDF-" not in head[:1024]:
            return "The file is not a valid PDF document."
    elif extension == ".txt":
        if b"\x00" in head:
            return "The file looks like binary data, not a text document."
    elif extension == ".docx":
        if not head.startswith(b"PK\x03\x04"):
            return "The file is not a valid DOCX document."
        try:
            with zipfile.ZipFile(target, "r") as archive:
                if _DOCX_XML_MEMBER not in archive.namelist():
                    return "The file is not a valid DOCX document."
        except (zipfile.BadZipFile, OSError):
            return "The file is not a valid DOCX document."
    return None


def _decode_text_file(path: Path) -> str:
    """Decode a TXT file using UTF-8, charset detection, then cp1252."""

    raw = path.read_bytes()

    # 1. UTF-8 with optional BOM (also covers plain ASCII)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass

    # 2. Let charset-normalizer detect the encoding.
    detected = None
    try:
        best = from_bytes(raw).best()
        detected = best.encoding if best is not None else None
    except Exception:  # noqa: BLE001 - detector must never mask the real decode error
        detected = None

    if detected:
        try:
            return raw.decode(detected)
        except (UnicodeDecodeError, LookupError):
            pass

    # 3. Windows-1252 is the common fallback for legacy text files.
    try:
        return raw.decode("cp1252")
    except UnicodeDecodeError as exc:
        raise DocumentParseError(
            "Could not decode the text file. Save it as UTF-8 or Windows-1252 "
            "and try again."
        ) from exc


def _paragraph_text(paragraph: Any) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        tag = node.tag
        if tag == f"{_WORD_NS}t" and node.text:
            parts.append(node.text)
        elif tag == f"{_WORD_NS}tab":
            parts.append("\t")
        elif tag in (f"{_WORD_NS}br", f"{_WORD_NS}cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _table_lines(table: Any) -> list[str]:
    rows: list[str] = []
    for row in table.findall(f"{_WORD_NS}tr"):
        cells: list[str] = []
        for cell in row.findall(f"{_WORD_NS}tc"):
            cell_parts = [
                text
                for p in cell.findall(f"{_WORD_NS}p")
                if (text := _paragraph_text(p))
            ]
            cell_text = " ".join(cell_parts).strip()
            if cell_text:
                cells.append(cell_text)
        if cells:
            rows.append(" | ".join(cells))
    return rows


def _extract_docx(path: Path) -> str:
    """Safely extract paragraphs and tables in reading order from a DOCX archive."""

    try:
        with zipfile.ZipFile(path, "r") as archive:
            try:
                info = archive.getinfo(_DOCX_XML_MEMBER)
            except KeyError as exc:
                raise DocumentParseError("The DOCX file is missing document content.") from exc

            if info.file_size > _MAX_DOCX_XML_BYTES:
                raise DocumentParseError("The DOCX content exceeds safe decompression limits.")
            if (
                info.compress_size > 0
                and info.file_size > 5 * 1024 * 1024
                and (info.file_size / info.compress_size) > _MAX_DOCX_COMPRESSION_RATIO
            ):
                raise DocumentParseError("The DOCX archive exceeds safe compression limits.")

            with archive.open(info, "r") as member:
                raw_xml = member.read(_MAX_DOCX_XML_BYTES + 1)
    except DocumentParseError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, OSError) as exc:
        raise DocumentParseError("The DOCX file could not be read; it may be corrupt.") from exc

    if len(raw_xml) > _MAX_DOCX_XML_BYTES:
        raise DocumentParseError("The DOCX content exceeds safe decompression limits.")

    xml_head = raw_xml[:4096].upper()
    if b"<!DOCTYPE" in xml_head or b"<!ENTITY" in xml_head:
        raise DocumentParseError("The DOCX XML contains disallowed DTD or entity declarations.")

    try:
        root = ET.fromstring(raw_xml)
    except DefusedXmlException as exc:
        raise DocumentParseError(
            "The DOCX XML contains disallowed DTD or entity declarations."
        ) from exc
    except ET.ParseError as exc:
        raise DocumentParseError("The DOCX XML could not be parsed; it may be corrupt.") from exc

    body = root.find(f"{_WORD_NS}body")
    if body is None:
        raise DocumentParseError("No extractable text found in the document.")

    blocks: list[str] = []
    for child in body:
        if child.tag == f"{_WORD_NS}p":
            text = _paragraph_text(child)
            if text:
                blocks.append(text)
        elif child.tag == f"{_WORD_NS}tbl":
            rows = _table_lines(child)
            if rows:
                blocks.append("\n".join(rows))

    extracted = _normalize_page_text("\n\n".join(blocks)).strip()
    if not extracted:
        raise DocumentParseError("No extractable text found in the document.")
    return extracted


def extract_document(
    file_path: str | Path,
    *,
    max_pages: int | None = None,
) -> ParsedDocument:
    """Extract text and (for PDFs) per-page character offsets from a document."""

    path = Path(file_path)

    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Document not found: {path}")

    extension = path.suffix.lower()

    if extension == ".txt":
        text = _decode_text_file(path).strip()
        if not text:
            raise DocumentParseError("No extractable text found in the document.")
        return ParsedDocument(text=text, page_offsets=[])

    if extension == ".docx":
        return ParsedDocument(text=_extract_docx(path), page_offsets=[])

    if extension == ".pdf":
        try:
            reader = PdfReader(str(path))

            if reader.is_encrypted:
                raise DocumentParseError("Encrypted PDF files are not supported.")

            page_count = len(reader.pages)
            if max_pages is not None and page_count > max_pages:
                raise DocumentParseError(
                    f"The PDF has {page_count} pages; the limit is {max_pages}."
                )

            extracted_pages: list[tuple[int, str]] = []
            for page_number, page in enumerate(reader.pages, start=1):
                page_text = page.extract_text()
                if page_text:
                    normalized = _strip_page_artifacts(_normalize_page_text(page_text))
                    if normalized.strip():
                        extracted_pages.append((page_number, normalized))
        except PyPdfError as exc:
            raise DocumentParseError(
                "The PDF could not be read; it may be corrupt."
            ) from exc

        if not extracted_pages:
            if page_count > 0:
                raise DocumentParseError(
                    "No extractable text found in the document. "
                    "If this is a scanned or image-only PDF, run OCR before uploading."
                )
            raise DocumentParseError("No extractable text found in the document.")

        parts: list[str] = []
        raw_spans: list[tuple[int, int, int]] = []
        cursor = 0
        for index, (page_number, page_text) in enumerate(extracted_pages):
            if index > 0:
                parts.append("\n\n")
                cursor += 2
            start = cursor
            parts.append(page_text)
            cursor += len(page_text)
            raw_spans.append((page_number, start, cursor))

        joined = "".join(parts)
        lead_trim = len(joined) - len(joined.lstrip())
        text = joined.strip()
        if not text:
            raise DocumentParseError("No extractable text found in the document.")

        text_len = len(text)
        page_offsets: list[dict[str, int]] = []
        for page_number, raw_start, raw_end in raw_spans:
            adj_start = max(0, min(text_len, raw_start - lead_trim))
            adj_end = max(adj_start, min(text_len, raw_end - lead_trim))
            if adj_end > adj_start:
                page_offsets.append(
                    {"page": page_number, "start": adj_start, "end": adj_end}
                )

        return ParsedDocument(text=text, page_offsets=page_offsets)

    raise DocumentParseError("Unsupported file format. Only PDF, DOCX, and TXT are supported.")


def extract_text(file_path: str | Path, *, max_pages: int | None = None) -> str:
    """Extract text from a PDF, DOCX, or TXT document."""

    return extract_document(file_path, max_pages=max_pages).text
