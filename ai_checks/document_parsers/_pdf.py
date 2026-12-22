"""PDF: постраничное извлечение текста через существующий pdfium_tools."""

from __future__ import annotations

import io
from dataclasses import replace

from ai_checks import pdfium_tools

from ._types import (
    REASON_NO_PAGES,
    REASON_NO_TEXT_LAYER,
    CorruptDocumentError,
    DocumentMetadata,
    DocumentPage,
    EncryptedDocumentError,
    ExtractedDocument,
    ParseStatus,
)


def _is_encrypted(data: bytes) -> bool:
    """Шифрование PDF: pypdf видит /Encrypt даже там, где pdfium не открыл."""
    try:
        from pypdf import PdfReader
        return bool(PdfReader(io.BytesIO(data)).is_encrypted)
    except Exception:  # noqa: BLE001 — диагностика не должна маскировать ошибку
        return False


def parse_pdf(data: bytes, metadata: DocumentMetadata) -> ExtractedDocument:
    try:
        pdf = pdfium_tools.open_pdf(data)
    except pdfium_tools.PdfiumError as exc:
        message = str(exc)
        if _is_encrypted(data) or 'password' in message.lower() or 'парол' in message.lower():
            raise EncryptedDocumentError(
                'PDF защищён паролем — извлечение текста невозможно',
            ) from exc
        raise CorruptDocumentError(f'Не удалось открыть PDF: {message}') from exc
    pages: list[DocumentPage] = []
    with pdf:
        for index in range(len(pdf)):
            try:
                view = pdfium_tools.PdfPageView(pdf, index)
            except Exception as exc:  # noqa: BLE001 — ошибка библиотеки -> typed
                raise CorruptDocumentError(
                    f'Не удалось прочитать страницу PDF {index + 1}: {exc}',
                ) from exc
            try:
                text = view.get_text()
            except Exception as exc:  # noqa: BLE001
                raise CorruptDocumentError(
                    f'Не удалось извлечь текст страницы PDF {index + 1}: {exc}',
                ) from exc
            finally:
                view.close()
            pages.append(DocumentPage(
                number=index + 1,
                text=text,
                has_text=bool(text.strip()),
                ocr_confidence=None,
            ))
    metadata = replace(metadata, page_count=len(pages))
    has_text = any(page.has_text for page in pages)
    if not pages:
        return ExtractedDocument(
            format='pdf', status=ParseStatus.INSUFFICIENT_DATA,
            reason_code=REASON_NO_PAGES,
            message='PDF не содержит страниц — извлекать нечего; OCR не выполняется',
            metadata=metadata, pages=tuple(pages), has_text=False,
        )
    if not has_text:
        return ExtractedDocument(
            format='pdf', status=ParseStatus.INSUFFICIENT_DATA,
            reason_code=REASON_NO_TEXT_LAYER,
            message='PDF не содержит текстового слоя (вероятно скан); '
                    'OCR не выполняется (S-18b)',
            metadata=metadata, pages=tuple(pages), has_text=False,
        )
    return ExtractedDocument(
        format='pdf', status=ParseStatus.OK, reason_code=None, message=None,
        metadata=metadata, pages=tuple(pages), has_text=True,
    )
