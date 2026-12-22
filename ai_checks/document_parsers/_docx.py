"""DOCX: абзацы и таблицы в порядке документа, разделы по заголовкам, страницы по разрывам."""

from __future__ import annotations

import io
import re

from ._types import (
    REASON_NO_TEXT,
    CorruptDocumentError,
    DocumentBlock,
    DocumentMetadata,
    DocumentPage,
    DocumentParseError,
    DocumentSection,
    ExtractedDocument,
    ParseStatus,
)

_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_W_P = _W + 'p'
_W_TBL = _W + 'tbl'
_W_SDT = _W + 'sdt'
_W_SDT_CONTENT = _W + 'sdtContent'
_W_CUSTOM_XML = _W + 'customXml'
_W_SMART_TAG = _W + 'smartTag'
# Блоковые обёртки WordprocessingML: их содержимое (p/tbl/вложенные обёртки)
# должно оставаться в обходе тела в исходном порядке.
_BLOCK_WRAPPERS = frozenset({_W_CUSTOM_XML, _W_SMART_TAG, _W_SDT_CONTENT})
_W_PPR = _W + 'pPr'
_W_T = _W + 't'
_W_TAB = _W + 'tab'
_W_PTAB = _W + 'ptab'
_W_BR = _W + 'br'
_W_CR = _W + 'cr'
_W_TYPE = _W + 'type'
_W_VAL = _W + 'val'
_W_OUTLINE_LVL = _W + 'outlineLvl'
_W_PAGE_BREAK_BEFORE = _W + 'pageBreakBefore'
_W_LAST_RENDERED_PAGE_BREAK = _W + 'lastRenderedPageBreak'
_W_NO_BREAK_HYPHEN = _W + 'noBreakHyphen'
_W_SOFT_HYPHEN = _W + 'softHyphen'
_W_RPR = _W + 'rPr'
# Содержимое этих элементов не является видимым текстом абзаца.
_DOCX_SKIP_TAGS = frozenset({
    _W_PPR, _W_RPR,
    _W + 'drawing', _W + 'pict', _W + 'object', _W + 'txbxContent',
    _W + 'instrText', _W + 'delText', _W + 'del', _W + 'moveFrom',
    _W + 'annotationRef', _W + 'commentReference',
})
_HEADING_RE = re.compile(r'^heading\s*([1-9])$', re.IGNORECASE)


def _iter_block_elements(parent):
    """Порождает блоковые ``w:p``/``w:tbl`` по порядку, разворачивая обёртки.

    ``w:sdt`` (content control, оглавление Word) раскрывается только через
    ``w:sdtContent``; ``w:customXml``/``w:smartTag``/``w:sdtContent`` — по
    детям. Вложенные обёртки обходятся рекурсивно; в ``w:p``/``w:tbl``
    функция не заходит. Пустой ``w:sdt`` (без ``w:sdtContent`` или с пустым
    содержимым) ничего не добавляет.
    """
    for child in parent.iterchildren():
        if child.tag in (_W_P, _W_TBL):
            yield child
        elif child.tag == _W_SDT:
            content = child.find(_W_SDT_CONTENT)
            if content is not None:
                yield from _iter_block_elements(content)
        elif child.tag in _BLOCK_WRAPPERS:
            yield from _iter_block_elements(child)


def _walk_paragraph(element, out: list[tuple[str, str]]) -> None:
    """Собирает текст абзаца и маркеры разрывов в порядке документа.

    out: ('text', строка) | ('break', 'page'). Разрыв страницы — только
    ``w:br w:type="page"`` и ``w:lastRenderedPageBreak``.
    """
    for child in element:
        tag = child.tag
        if tag in _DOCX_SKIP_TAGS:
            continue
        if tag == _W_T:
            out.append(('text', child.text or ''))
        elif tag == _W_TAB or tag == _W_PTAB:
            out.append(('text', '\t'))
        elif tag == _W_BR:
            if child.get(_W_TYPE) == 'page':
                out.append(('break', 'page'))
            else:
                out.append(('text', '\n'))
        elif tag == _W_CR:
            out.append(('text', '\n'))
        elif tag == _W_LAST_RENDERED_PAGE_BREAK:
            out.append(('break', 'page'))
        elif tag == _W_NO_BREAK_HYPHEN:
            out.append(('text', '-'))
        elif tag == _W_SOFT_HYPHEN:
            out.append(('text', '\u00ad'))
        else:
            _walk_paragraph(child, out)


def _outline_level(element) -> int | None:
    """Уровень заголовка 1..9 из w:outlineLvl (0..8); 9 = обычный текст."""
    if element is None:
        return None
    node = element.find(f'{_W_PPR}/{_W_OUTLINE_LVL}')
    if node is None:
        return None
    try:
        value = int(node.get(_W_VAL, ''))
    except ValueError:
        return None
    if value == 9:
        return None
    return value + 1 if 0 <= value <= 8 else None


def _heading_level(paragraph) -> int | None:
    direct = _outline_level(paragraph._p)
    if direct is not None:
        return direct
    style = getattr(paragraph, 'style', None)
    if style is None:
        return None
    for candidate in (style.name or '', style.style_id or ''):
        match = _HEADING_RE.match(candidate.strip())
        if match:
            return int(match.group(1))
    return _outline_level(getattr(style, 'element', None))


def _page_break_before(paragraph) -> bool:
    node = paragraph._p.find(f'{_W_PPR}/{_W_PAGE_BREAK_BEFORE}')
    if node is None:
        return False
    return (node.get(_W_VAL) or 'true').lower() not in ('0', 'false', 'off')


def _cell_text(cell) -> str:
    from docx.text.paragraph import Paragraph
    parts = []
    for element in _iter_block_elements(cell._tc):
        if element.tag != _W_P:
            continue
        text = Paragraph(element, cell).text.strip()
        if text:
            parts.append(text)
    return '\n'.join(part for part in parts if part)


def _table_rows(table) -> tuple[tuple[str, ...], ...]:
    rows = []
    for row in table.rows:
        rows.append(tuple(_cell_text(cell) for cell in row.cells))
    return tuple(rows)


def _section_from_blocks(
    index: int, title: str | None, heading_level: int | None,
    blocks: list[DocumentBlock],
) -> DocumentSection:
    first_page = blocks[0].page if blocks else None
    last_page = blocks[-1].page if blocks else None
    return DocumentSection(
        index=index,
        title=title,
        heading_level=heading_level,
        page_from=first_page,
        page_to=last_page,
        blocks=tuple(blocks),
        text='\n'.join(block.text for block in blocks),
    )


def parse_docx(data: bytes, metadata: DocumentMetadata) -> ExtractedDocument:
    try:
        from docx import Document as DocxDocument
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        document = DocxDocument(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 — библиотека -> typed ошибка
        raise CorruptDocumentError(f'Не удалось разобрать DOCX: {exc}') from exc

    # Первый проход: сырые элементы тела в порядке документа.
    raw: list[tuple] = []
    has_breaks = False
    try:
        for child in _iter_block_elements(document.element.body):
            if child.tag == _W_P:
                paragraph = Paragraph(child, document)
                parts: list[tuple[str, str]] = []
                _walk_paragraph(child, parts)
                break_before = _page_break_before(paragraph)
                if break_before or any(kind == 'break' for kind, _ in parts):
                    has_breaks = True
                style = getattr(paragraph, 'style', None)
                raw.append((
                    'paragraph', parts, style.name if style is not None else None,
                    _heading_level(paragraph), break_before,
                ))
            elif child.tag == _W_TBL:
                rows = _table_rows(Table(child, document))
                text = '\n'.join('\t'.join(row) for row in rows).strip()
                raw.append(('table', rows, text))
    except DocumentParseError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CorruptDocumentError(
            f'Не удалось прочитать структуру DOCX: {exc}',
        ) from exc

    # Второй проход: блоки с порядком и (если есть маркеры) страницами.
    blocks: list[DocumentBlock] = []
    page_texts: dict[int, list[str]] = {}
    page: int | None = 1 if has_breaks else None
    dirty = False  # был ли непустой текст на текущей странице с прошлого разрыва
    order = 0

    def emit_paragraph(text: str, style: str | None, level: int | None,
                       page_number: int | None) -> None:
        nonlocal order, dirty
        blocks.append(DocumentBlock(
            order=order, kind='paragraph', text=text, style=style,
            heading_level=level, page=page_number, rows=None,
        ))
        order += 1
        dirty = True
        if page_number is not None:
            page_texts.setdefault(page_number, []).append(text)

    for item in raw:
        if item[0] == 'table':
            _, rows, text = item
            if not text:
                continue
            blocks.append(DocumentBlock(
                order=order, kind='table', text=text, style=None,
                heading_level=None, page=page, rows=rows,
            ))
            order += 1
            dirty = True
            if page is not None:
                page_texts.setdefault(page, []).append(text)
            continue
        _, parts, style_name, heading_level, break_before = item
        if break_before and has_breaks and dirty:
            page = (page or 1) + 1
            dirty = False
        buffer: list[str] = []
        for kind, value in parts:
            if kind == 'text':
                buffer.append(value)
                continue
            text = ''.join(buffer).strip()
            if text:
                emit_paragraph(text, style_name, heading_level, page)
            buffer = []
            if has_breaks and dirty:
                page = (page or 1) + 1
                dirty = False
        tail = ''.join(buffer).strip()
        if tail:
            emit_paragraph(tail, style_name, heading_level, page)

    sections: list[DocumentSection] = []
    current: list[DocumentBlock] = []
    current_title: str | None = None
    current_level: int | None = None
    for block in blocks:
        if block.heading_level is not None:
            if current:
                sections.append(_section_from_blocks(
                    len(sections) + 1, current_title, current_level, current,
                ))
            current = [block]
            current_title = block.text
            current_level = block.heading_level
        else:
            current.append(block)
    if current:
        sections.append(_section_from_blocks(
            len(sections) + 1, current_title, current_level, current,
        ))

    pages: tuple[DocumentPage, ...] = ()
    if has_breaks and page_texts:
        pages = tuple(
            DocumentPage(
                number=number, text='\n'.join(page_texts[number]),
                has_text=True, ocr_confidence=None,
            )
            for number in sorted(page_texts)
        )

    has_text = bool(blocks)
    if not has_text:
        return ExtractedDocument(
            format='docx', status=ParseStatus.INSUFFICIENT_DATA,
            reason_code=REASON_NO_TEXT,
            message='DOCX не содержит текста в абзацах и таблицах',
            metadata=metadata, pages=pages, sections=tuple(sections),
            has_text=False,
        )
    return ExtractedDocument(
        format='docx', status=ParseStatus.OK, reason_code=None, message=None,
        metadata=metadata, pages=pages, sections=tuple(sections),
        has_text=True,
    )
