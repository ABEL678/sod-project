"""Типы, исключения и предохранители детерминированных парсеров (S-18a)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# --- предохранители безопасности -------------------------------------------
MAX_FILE_SIZE = 50 * 1024 * 1024            # 50 МиБ — сырой файл
MAX_ZIP_ENTRIES = 4096                        # записей в OPC-контейнере
MAX_ZIP_UNCOMPRESSED_SIZE = 128 * 1024 * 1024  # 128 МиБ — суммарно после распаковки
MAX_ZIP_ENTRY_SIZE = 64 * 1024 * 1024          # 64 МиБ — одна запись
MAX_ZIP_COMPRESSION_RATIO = 200               # для записей >= ZIP_RATIO_MIN_SIZE
ZIP_RATIO_MIN_SIZE = 1024 * 1024              # 1 МиБ — порог проверки ratio
MAX_ZIP_NAME_LENGTH = 512

REASON_NO_TEXT_LAYER = 'no_text_layer'
REASON_NO_TEXT = 'no_text'
REASON_NO_PAGES = 'no_pages'

FORMAT_MIMES = {
    'pdf': 'application/pdf',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}
MIME_FORMATS = {mime: fmt for fmt, mime in FORMAT_MIMES.items()}
EXTENSION_FORMATS = {'.pdf': 'pdf', '.docx': 'docx', '.xlsx': 'xlsx'}


# --- исключения -------------------------------------------------------------
class DocumentParseError(Exception):
    """Базовая ошибка детерминированного парсера документа."""


class DocumentReadError(DocumentParseError):
    """Источник не удалось прочитать (нет файла, не бинарный поток)."""


class DocumentTooLargeError(DocumentParseError):
    """Файл или ZIP-контейнер превышает предохранители размера."""


class UnsupportedFormatError(DocumentParseError):
    """Формат не входит в поддерживаемые (PDF с текстом, DOCX, XLSX)."""


class FormatMismatchError(DocumentParseError):
    """Имя файла/MIME противоречит фактическому содержимому."""


class EmptyDocumentError(DocumentParseError):
    """Пустой файл (0 байт)."""


class CorruptDocumentError(DocumentParseError):
    """Битый или неразбираемый файл."""


class EncryptedDocumentError(DocumentParseError):
    """Зашифрованный документ — чтение без пароля невозможно."""


class UnsafeDocumentError(DocumentParseError):
    """Подозрительная структура контейнера (zip-bomb, опасные пути и т.п.)."""


class InsufficientTextError(Exception):
    """``require_text``: документ валиден, но текста для обработки нет."""

    def __init__(self, reason_code: str | None, message: str | None = None):
        self.reason_code = reason_code
        super().__init__(message or 'Документ не содержит извлекаемого текста')


# --- модель результата -------------------------------------------------------
class ParseStatus(str, Enum):
    OK = 'ok'
    INSUFFICIENT_DATA = 'insufficient_data'


@dataclass(frozen=True)
class DocumentMetadata:
    format: str
    filename: str | None
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int | None
    sheet_count: int | None


@dataclass(frozen=True)
class DocumentBlock:
    order: int
    kind: str  # 'paragraph' | 'table'
    text: str
    style: str | None = None
    heading_level: int | None = None
    page: int | None = None
    rows: tuple[tuple[str, ...], ...] | None = None


@dataclass(frozen=True)
class DocumentSection:
    index: int
    title: str | None
    heading_level: int | None
    page_from: int | None
    page_to: int | None
    blocks: tuple[DocumentBlock, ...]
    text: str


@dataclass(frozen=True)
class DocumentPage:
    number: int
    text: str
    has_text: bool
    ocr_confidence: float | None = None


@dataclass(frozen=True)
class SheetCell:
    row: int
    column: int
    coordinate: str
    value: str
    value_type: str


@dataclass(frozen=True)
class SheetRow:
    row: int
    cells: tuple[SheetCell, ...]

    @property
    def text(self) -> str:
        return '\t'.join(cell.value for cell in self.cells)


@dataclass(frozen=True)
class DocumentSheet:
    index: int
    name: str
    state: str
    rows: tuple[SheetRow, ...]
    text: str


@dataclass(frozen=True)
class ExtractedDocument:
    format: str
    status: ParseStatus
    reason_code: str | None
    message: str | None
    metadata: DocumentMetadata
    pages: tuple[DocumentPage, ...] = ()
    sections: tuple[DocumentSection, ...] = ()
    sheets: tuple[DocumentSheet, ...] = ()
    has_text: bool = False
    ocr_confidence: float | None = None

    @property
    def is_insufficient(self) -> bool:
        return self.status is ParseStatus.INSUFFICIENT_DATA

    def full_text(self) -> str:
        """Весь извлечённый текст в порядке следования (без OCR)."""
        if self.format == 'pdf':
            return '\n'.join(page.text.rstrip('\n') for page in self.pages)
        if self.format == 'docx':
            return '\n'.join(
                block.text for section in self.sections for block in section.blocks
            )
        return '\n'.join(sheet.text for sheet in self.sheets if sheet.text)
