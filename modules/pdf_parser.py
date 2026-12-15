"""Bounded extraction. No data is transmitted to external services."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from pypdf import PdfReader
from docx import Document

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 150_000

def extract_text(content: bytes, filename: str) -> str:
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Choose a non-empty resume under 5 MB.")
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".pdf":
            if not content.startswith(b"%PDF-"):
                raise ValueError("The file is not a valid PDF.")
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("Please upload an unlocked PDF.")
            if len(reader.pages) > 30:
                raise ValueError("Please upload a resume of 30 pages or fewer.")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        elif suffix == ".docx":
            with ZipFile(BytesIO(content)) as archive:
                entries = archive.infolist()
                if len(entries) > 500 or sum(e.file_size for e in entries) > 25 * MAX_BYTES:
                    raise ValueError("The DOCX is too large after decompression.")
                if "word/document.xml" not in archive.namelist():
                    raise ValueError("The file is not a valid DOCX.")
            doc = Document(BytesIO(content))
            text = "\n".join(p.text for p in doc.paragraphs)
            text += "\n" + "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
        elif suffix == ".txt":
            text = content.decode("utf-8-sig")
            if "\x00" in text:
                raise ValueError("Please use a UTF-8 text file.")
        else:
            raise ValueError("Supported formats: PDF, DOCX and TXT.")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("The resume could not be read. Try a text-based PDF, DOCX or UTF-8 TXT.") from exc
    text = text.strip()
    if len(text) < 10:
        raise ValueError("No readable text found. Scanned PDFs need OCR before upload.")
    if len(text) > MAX_TEXT:
        raise ValueError("The resume contains too much text.")
    return text
