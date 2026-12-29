"""Извлечение текста PDF и чанкование для ИИ-индексации (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

from dataclasses import dataclass

from ai_checks import pdfium_tools

# Размер чанка и перекрытие (ТЗ Ф0.2: ~1000 символов, перекрытие 200).
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

# Документы базы знаний создаются через upload_document с шифром KB-*;
# в проектной таблице «Документы проекта» и переиндексации проекта они
# не участвуют (они индексируются в InternalChunk как стандарты).
KB_CODE_PREFIX = 'KB-'


@dataclass
class TextChunk:
    """Фрагмент текста с границами страниц."""

    text: str
    page_from: int | None
    page_to: int | None


def extract_pages(file_path: str) -> list[str]:
    """Извлечь текст по страницам (PDF) или по листам (XLSX/DOCX).

    PDF — через pypdfium2 (постранично). XLSX/DOCX — через
    ``document_parsers.parse_document`` (детерминированное извлечение
    текста: xlsx — строки листов, docx — параграфы). Формат определяется
    по содержимому файла, поэтому PDF-путь не меняется.
    """
    from pathlib import Path

    suffix = Path(str(file_path)).suffix.lower()
    if suffix in {'.xlsx', '.xlsm', '.docx'}:
        from ai_checks.document_parsers import parse_document

        extracted = parse_document(file_path)
        if extracted.format == 'xlsx':
            return [
                sheet.text
                for sheet in extracted.sheets
                if sheet.text and sheet.text.strip()
            ]
        if extracted.format == 'docx':
            text = extracted.full_text()
            return [text] if text.strip() else []
    with pdfium_tools.open_pdf(file_path) as pdf:
        pages: list[str] = []
        for index in range(len(pdf)):
            view = pdfium_tools.PdfPageView(pdf, index)
            try:
                pages.append(view.get_text())
            finally:
                view.close()
        return pages


def split_into_chunks(
    pages: list[str],
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[TextChunk]:
    """Режет текст PDF на чанки с перекрытием, сохраняя страницы.

    Страницы склеиваются через '\\n'; для каждого чанка page_from/page_to
    определяются по пересечению с диапазонами страниц.
    """
    if chunk_size <= 0:
        raise ValueError('chunk_size должен быть положительным')
    overlap = max(0, min(overlap, chunk_size - 1))

    parts: list[str] = []
    page_ranges: list[tuple[int, int, int]] = []  # (start, end, page_no)
    position = 0
    for page_no, text in enumerate(pages, start=1):
        page_ranges.append((position, position + len(text), page_no))
        parts.append(text)
        position += len(text) + 1  # + '\n'

    full_text = '\n'.join(parts)
    step = chunk_size - overlap
    chunks: list[TextChunk] = []
    start = 0
    while start < len(full_text):
        end = min(start + chunk_size, len(full_text))
        piece = full_text[start:end]
        if piece.strip():
            chunk_pages = [
                page_no
                for (page_start, page_end, page_no) in page_ranges
                if page_start < end and page_end > start
            ]
            chunks.append(TextChunk(
                text=piece,
                page_from=min(chunk_pages) if chunk_pages else None,
                page_to=max(chunk_pages) if chunk_pages else None,
            ))
        if end >= len(full_text):
            break
        start += step
    return chunks
