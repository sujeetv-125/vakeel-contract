from pathlib import Path

from pypdf import PdfReader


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

        text = path.read_text(
            encoding="utf-8-sig"
        )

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