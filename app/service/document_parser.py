from dataclasses import dataclass, field
from pathlib import Path
import re

from charset_normalizer import from_bytes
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


def _normalize_page_text(raw: str) -> str:
    cleaned = raw.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{4,}", "\n\n\n", cleaned)


def detect_content_mismatch(path: str | Path, extension: str) -> str | None:
    """Return a user-facing message when the file content contradicts its extension.

    Extensions are trivially spoofed, so the first bytes are checked as well: a PDF
    must carry the ``%PDF-`` header and a text file must not look binary.
    """

    with Path(path).open("rb") as handle:
        head = handle.read(_SNIFF_BYTES)

    if extension == ".pdf":
        if b"%PDF-" not in head[:1024]:
            return "The file is not a valid PDF document."
    elif extension == ".txt":
        if b"\x00" in head:
            return "The file looks like binary data, not a text document."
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
                    # Strip leading/trailing newlines so joining pages with "\n\n"
                    # can never produce 4+ newlines that shift orchestrator offsets.
                    normalized = _normalize_page_text(page_text).strip("\n")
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

    raise DocumentParseError("Unsupported file format. Only PDF and TXT are supported.")


def extract_text(file_path: str | Path, *, max_pages: int | None = None) -> str:
    """Extract text from a PDF or TXT document."""

    return extract_document(file_path, max_pages=max_pages).text
