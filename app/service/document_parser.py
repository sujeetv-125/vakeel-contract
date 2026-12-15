from pathlib import Path

from charset_normalizer import from_bytes
from pypdf import PdfReader
from pypdf.errors import PyPdfError


class DocumentParseError(ValueError):
    """A document cannot be parsed. The message is safe to show to API clients."""


_SNIFF_BYTES = 8192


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


def extract_text(file_path: str | Path, *, max_pages: int | None = None) -> str:
    """
    Extract text from a PDF or TXT document.

    Args:
        file_path: Path to the uploaded document.
        max_pages: Optional page cap for PDFs; larger documents are rejected
            before any text is extracted.

    Returns:
        Extracted text as a string.

    Raises:
        FileNotFoundError: If the document does not exist.
        DocumentParseError (a ValueError): If the file is unsupported, invalid,
            encrypted, too large, or contains no extractable text.
    """

    path = Path(file_path)

    # 1. Validate file existence
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Document not found: {path}")

    # 2. Identify file type
    extension = path.suffix.lower()

    # 3. Extract text from TXT
    if extension == ".txt":
        text = _decode_text_file(path)

    # 4. Extract text from PDF
    elif extension == ".pdf":
        try:
            reader = PdfReader(str(path))

            # Check whether PDF is encrypted
            if reader.is_encrypted:
                raise DocumentParseError("Encrypted PDF files are not supported.")

            if max_pages is not None and len(reader.pages) > max_pages:
                raise DocumentParseError(
                    f"The PDF has {len(reader.pages)} pages; the limit is {max_pages}."
                )

            extracted_pages = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    extracted_pages.append(page_text)
        except PyPdfError as exc:
            raise DocumentParseError(
                "The PDF could not be read; it may be corrupt."
            ) from exc

        text = "\n\n".join(extracted_pages)

    else:
        raise DocumentParseError("Unsupported file format. Only PDF and TXT are supported.")

    # 5. Validate extracted text
    text = text.strip()

    if not text:
        raise DocumentParseError("No extractable text found in the document.")

    return text
