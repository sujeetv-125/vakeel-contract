from pathlib import Path

from charset_normalizer import from_bytes
from pypdf import PdfReader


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
        raise ValueError(
            "Could not decode the text file. Save it as UTF-8 or Windows-1252 "
            "and try again."
        ) from exc


def extract_text(file_path: str | Path) -> str:
    """
    Extract text from a PDF or TXT document.

    Args:
        file_path: Path to the uploaded document.

    Returns:
        Extracted text as a string.

    Raises:
        FileNotFoundError: If the document does not exist.
        ValueError: If the file is unsupported, invalid,
                    encrypted, or contains no extractable text.
    """

    path = Path(file_path)

    # 1. Validate file existence
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(
            f"Document not found: {path}"
        )

    # 2. Identify file type
    extension = path.suffix.lower()

    # 3. Extract text from TXT
    if extension == ".txt":
        text = _decode_text_file(path)

    # 4. Extract text from PDF
    elif extension == ".pdf":

        reader = PdfReader(str(path))

        # Check whether PDF is encrypted
        if reader.is_encrypted:
            raise ValueError(
                "Encrypted PDF files are not supported."
            )

        extracted_pages = []

        for page in reader.pages:

            page_text = page.extract_text()

            if page_text:
                extracted_pages.append(page_text)

        text = "\n\n".join(extracted_pages)

    else:
        raise ValueError(
            "Unsupported file format. Only PDF and TXT are supported."
        )

    # 5. Validate extracted text
    text = text.strip()

    if not text:
        raise ValueError(
            "No extractable text found in the document."
        )

    return text
