import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from docx import Document
from docx.opc.exceptions import PackageNotFoundError as DocxPackageNotFoundError
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pptx import Presentation
from pptx.exc import PackageNotFoundError as PptxPackageNotFoundError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 20_000_000
MAX_ARCHIVE_EXPANDED_BYTES = 200 * 1024 * 1024
MAX_ARCHIVE_RATIO = 200
MAX_CHUNKS = 2_000

MIME_BY_EXTENSION = {
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@dataclass(frozen=True)
class TextSection:
    text: str
    metadata: dict[str, str | int]


def _validate_archive(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise ValueError("The uploaded Office document is invalid.") from exc

    expanded_bytes = sum(entry.file_size for entry in entries)
    if expanded_bytes > MAX_ARCHIVE_EXPANDED_BYTES:
        raise ValueError("The Office document expands beyond the supported size limit.")
    if any(
        entry.file_size > 0
        and (entry.compress_size == 0 or entry.file_size / entry.compress_size > MAX_ARCHIVE_RATIO)
        for entry in entries
    ):
        raise ValueError("The Office document has an unsupported compression ratio.")


def _normalise_text(value: str) -> str:
    return "\n".join(line.rstrip() for line in value.replace("\x00", "").splitlines()).strip()


def _word_sections(data: bytes) -> list[TextSection]:
    document = Document(io.BytesIO(data))
    sections: list[TextSection] = []
    current_heading = "Document"
    current_lines: list[str] = []

    def flush() -> None:
        text = _normalise_text("\n".join(current_lines))
        if text:
            sections.append(TextSection(text, {"heading": current_heading}))

    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        if paragraph.style and paragraph.style.name.startswith("Heading"):
            flush()
            current_heading = text[:500]
            current_lines.clear()
        current_lines.append(text)

    for table_index, table in enumerate(document.tables, start=1):
        rows = [
            " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            for row in table.rows
        ]
        table_text = "\n".join(row for row in rows if row)
        if table_text:
            current_lines.extend([f"Table {table_index}", table_text])
    flush()
    return sections


def _workbook_sections(data: bytes) -> list[TextSection]:
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sections: list[TextSection] = []
    total_cells = 0
    try:
        for worksheet in workbook.worksheets:
            total_cells += worksheet.max_row * worksheet.max_column
            if total_cells > 500_000:
                raise ValueError("The workbook exceeds the supported cell limit.")
            rows: list[str] = []
            for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
                cells = [
                    f"{column}={_cell_text(value)}"
                    for column, value in enumerate(row, start=1)
                    if value is not None and _cell_text(value)
                ]
                if cells:
                    rows.append(f"Row {row_number}: " + " | ".join(cells))
            text = _normalise_text("\n".join(rows))
            if text:
                sections.append(TextSection(text, {"sheet": worksheet.title}))
    finally:
        workbook.close()
    return sections


def _cell_text(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()


def _presentation_sections(data: bytes) -> list[TextSection]:
    presentation = Presentation(io.BytesIO(data))
    if len(presentation.slides) > 2_000:
        raise ValueError("The presentation exceeds the supported slide limit.")

    sections: list[TextSection] = []
    for slide_number, slide in enumerate(presentation.slides, start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines.extend(
                    paragraph.text.strip()
                    for paragraph in shape.text_frame.paragraphs
                    if paragraph.text.strip()
                )
            if shape.has_table:
                lines.extend(
                    " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    for row in shape.table.rows
                )
        text = _normalise_text("\n".join(lines))
        if text:
            sections.append(TextSection(text, {"slide": slide_number}))
    return sections


def _pdf_sections(data: bytes) -> list[TextSection]:
    try:
        document = PdfReader(io.BytesIO(data), strict=False)
        if document.is_encrypted:
            raise ValueError("Password-protected PDF files cannot be indexed.")
        if len(document.pages) > 5_000:
            raise ValueError("The PDF exceeds the supported page limit.")
        sections = [
            TextSection(_normalise_text(page.extract_text() or ""), {"page": page_number})
            for page_number, page in enumerate(document.pages, start=1)
        ]
    except PdfReadError as exc:
        raise ValueError("The PDF file is invalid or could not be opened.") from exc
    return [section for section in sections if section.text]


def extract_document_text(data: bytes, file_name: str, content_type: str) -> list[TextSection]:
    if not data or len(data) > MAX_FILE_BYTES:
        raise ValueError("The uploaded file is empty or exceeds the 50 MB limit.")

    extension = "." + file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    expected_type = MIME_BY_EXTENSION.get(extension)
    if expected_type is None:
        raise ValueError(
            "Indexing supports PDF, DOCX, XLSX, PPTX, CSV, Markdown, and plain text files. "
            "Convert legacy Office files before indexing."
        )
    if content_type != expected_type:
        raise ValueError("The file extension and recorded content type do not match.")

    if extension in {".docx", ".pptx", ".xlsx"}:
        _validate_archive(data)
    try:
        if extension == ".pdf":
            sections = _pdf_sections(data)
        elif extension == ".docx":
            sections = _word_sections(data)
        elif extension == ".xlsx":
            sections = _workbook_sections(data)
        elif extension == ".pptx":
            sections = _presentation_sections(data)
        elif extension == ".csv":
            sections = _extract_csv(data)
        else:
            sections = _extract_text(data)
    except (
        DocxPackageNotFoundError,
        InvalidFileException,
        PptxPackageNotFoundError,
        KeyError,
    ) as exc:
        raise ValueError("The Office document is invalid or could not be opened.") from exc

    sections = [section for section in sections if section.text]
    extracted_characters = sum(len(section.text) for section in sections)
    if extracted_characters > MAX_EXTRACTED_CHARACTERS:
        raise ValueError("The extracted text exceeds the supported processing limit.")
    if not sections:
        raise ValueError(
            "No searchable text was found. Scanned documents require OCR, which is not enabled yet."
        )
    return sections


def _extract_csv(data: bytes) -> list[TextSection]:
    try:
        rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        text = _normalise_text("\n".join(" | ".join(row) for row in rows))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("The CSV file could not be decoded as UTF-8.") from exc
    return [TextSection(text, {"section": "CSV"})]


def _extract_text(data: bytes) -> list[TextSection]:
    try:
        text = _normalise_text(data.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ValueError("The text file could not be decoded as UTF-8.") from exc
    return [TextSection(text, {"section": "Text"})]
