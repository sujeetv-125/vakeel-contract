import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.service.document_parser import extract_text


class TextExtractionTests(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.directory = Path(self._temp_dir.name)

    def tearDown(self):
        self._temp_dir.cleanup()

    def _write(self, name: str, content: bytes) -> Path:
        path = self.directory / name
        path.write_bytes(content)
        return path

    def test_utf8_text(self):
        path = self._write("utf8.txt", "Café contract — naïve".encode("utf-8"))
        self.assertEqual(extract_text(path), "Café contract — naïve")

    def test_utf8_bom_text(self):
        path = self._write(
            "bom.txt",
            "BOM contract".encode("utf-8-sig"),
        )
        self.assertEqual(extract_text(path), "BOM contract")

    def test_windows_1252_smart_quotes(self):
        source = "“Smart quotes” and don’t forget the em dash — café"
        path = self._write("windows.txt", source.encode("cp1252"))
        self.assertEqual(extract_text(path), source)

    def test_ascii_text(self):
        path = self._write("ascii.txt", b"Plain ASCII contract")
        self.assertEqual(extract_text(path), "Plain ASCII contract")

    def test_undecodable_text_returns_controlled_error(self):
        path = self._write("binary.txt", b"\x81\x00\xff")
        with self.assertRaisesRegex(ValueError, "Could not decode"):
            extract_text(path)

    def test_empty_text_file_is_rejected(self):
        path = self._write("empty.txt", b"   \n")
        with self.assertRaisesRegex(ValueError, "No extractable text"):
            extract_text(path)

    def test_pdf_extraction_behavior_is_preserved(self):
        path = self._write("sample.pdf", b"%PDF-1.4 fake")

        class FakePage:
            def __init__(self, text):
                self._text = text

            def extract_text(self):
                return self._text

        class FakeReader:
            is_encrypted = False

            def __init__(self, _path):
                self.pages = [FakePage("Page one"), FakePage(None), FakePage("Page two")]

        with patch("app.service.document_parser.PdfReader", FakeReader):
            self.assertEqual(extract_text(path), "Page one\n\nPage two")

    def test_encrypted_pdf_is_rejected(self):
        path = self._write("locked.pdf", b"%PDF-1.4 fake")

        class FakeReader:
            is_encrypted = True
            pages = []

            def __init__(self, _path):
                pass

        with patch("app.service.document_parser.PdfReader", FakeReader):
            with self.assertRaisesRegex(ValueError, "Encrypted PDF"):
                extract_text(path)


if __name__ == "__main__":
    unittest.main()
