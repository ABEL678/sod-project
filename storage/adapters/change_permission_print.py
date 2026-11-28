"""W5-2-b: печатная форма 9/9а по ГОСТ Р 21.101-2026 (вариант а владельца).

HTML-версия живёт в ``storage/adapters/templates/storage/change_permission_print.html``;
PDF собирается здесь (reportlab) с той же геометрией: книжная A4 210×297,
графы 1–3 — шапка НАД таблицей в 2 строки, таблица данных — только
колонки 4–8 (15/15/100/15/40 мм), подписной блок 9–11 строками, графы
13–16 — вертикальный блок вплотную под верхним (margin-top:0), графы
17/18 из build_change_permission_pages (18 всегда, 17 — со второго листа).
В печатную область не попадает ничего кроме формы и её реквизитов
(строка «Согласования / нормоконтроль / … · Форма 9» убрана).
"""

from __future__ import annotations

from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)

from storage.domain.models import ChangePermission

# Ориентация — книжная 210×297 (решение владельца, вариант а аудита W4 п.1).
PAGE_WIDTH, PAGE_HEIGHT = A4  # 595.27 × 841.89 pt
LEFT_MARGIN = 8 * mm
RIGHT_MARGIN = 8 * mm
TOP_MARGIN = 8 * mm
BOTTOM_MARGIN = 8 * mm

# Графы 4–8 таблицы данных (ширины в мм, сумма 185 в пределах 190 мм страницы).
COLUMNS_4_8 = [15 * mm, 15 * mm, 100 * mm, 15 * mm, 40 * mm]

# Графы 1–3 — шапка НАД таблицей (не колонки): 30/60/100 мм в сумме 190 мм.
HEADER_1_3 = [30 * mm, 60 * mm, 100 * mm]

# Подписной блок: 6 колонок по оригиналу (Изм. внес / Лист / Листов /
# Составил / ГИП / Утв.). 17/18 заполняются из данных страниц.
SIGNATURE_COLS = [46 * mm, 26 * mm, 30 * mm, 59 * mm, 58 * mm, 58 * mm]

# Графы 13–16 — вертикальный блок (Согласовано / Н.контр.), 4 колонки.
APPROVAL_COLS = [47.5 * mm, 47.5 * mm, 47.5 * mm, 47.5 * mm]


def _header_table(data: dict) -> Table:
    """Шапка граф 1–3 над таблицей в 2 строки (не колонки таблицы)."""
    code = data.get('code') or '—'
    designations = data.get('designations') or '—'
    project_name = data.get('project_name') or '—'
    table = Table(
        [
            ['1', '2', '3'],
            [code, designations, project_name],
        ],
        colWidths=HEADER_1_3,
    )
    table.setStyle(
        TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 6.5),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 1 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1 * mm),
        ])
    )
    return table


def _data_table(page: list[dict]) -> Table:
    """Таблица данных — только колонки 4–8 (15/15/100/15/40 мм)."""
    header = ['4', '5', '6', '7', '8']
    header2 = ['Изм.', 'Лист', 'Содержание изменения', 'Код', 'Примечание']
    rows = [header, header2]
    for row in page:
        rows.append([
            row.get('change_number') or '—',
            row.get('sheets') or '—',
            _content_cell(row),
            row.get('reason_code') or '—',
            row.get('note') or '—',
        ])
    table = Table(rows, colWidths=COLUMNS_4_8, repeatRows=2)
    table.setStyle(
        TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('BACKGROUND', (0, 0), (-1, 1), colors.white),
            ('ALIGN', (0, 0), (-1, 1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 6.5),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 1 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1 * mm),
        ])
    )
    return table


def _content_cell(row: dict) -> Paragraph:
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph as P

    doc_code = row.get('document_code') or '—'
    content = row.get('content') or ''
    style = getSampleStyleSheet()['Normal']
    style.fontSize = 7
    style.leading = 8.5
    text = f'<u>{doc_code}</u><br/>{content}'
    return P(text, style)


def _signatures_table(data: dict, page: list[dict]) -> Table:
    """Подписной блок 9–11 строками по оригиналу; 17/18 из данных страниц."""
    p17 = page.get('17') if isinstance(page, dict) else None
    p18 = page.get('18') if isinstance(page, dict) else None
    author = data.get('author')
    author_name = (
        author.get_full_name() or author.username if author else '—'
    )
    created = data.get('created_at')
    created_str = created.strftime('%d.%m.%y') if created else '—'
    gip = data.get('gip')
    gip_name = gip.get_full_name() or gip.username if gip else '—'
    gip_date = (
        data.get('approved_at').strftime('%d.%m.%y')
        if data.get('approved_at') else '—'
    )
    approved_by = data.get('approved_by')
    approved_name = (
        approved_by.get_full_name() or approved_by.username
        if approved_by else '—'
    )
    approved_date = (
        data.get('approved_at').strftime('%d.%m.%y')
        if data.get('approved_at') else '—'
    )
    rows = [
        ['Изм. внес', 'Лист', 'Листов', 'Составил', 'ГИП', 'Утв.'],
        [
            author_name,
            p17 if p17 else '—',
            p18 if p18 else '—',
            f'{author_name}<br/>{created_str}',
            f'{gip_name}<br/>{gip_date}',
            f'{approved_name}<br/>{approved_date}',
        ],
    ]
    table = Table(rows, colWidths=SIGNATURE_COLS)
    table.setStyle(
        TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 6.5),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 1 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1 * mm),
        ])
    )
    return table


def _approvals_table() -> Table:
    """Графы 13–16 — вертикальный блок (Согласовано / Н.контр.), прочерки.

    margin-top:0 в HTML; здесь — без отступа перед блоком (вплотную под
    верхним блоком, без зазора — п.5 аудита W4).
    """
    rows = [
        ['13', '14', '15', '16'],
        ['—', '—', '—', '—'],
    ]
    table = Table(rows, colWidths=APPROVAL_COLS)
    table.setStyle(
        TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 6.5),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 1 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1 * mm),
        ])
    )
    return table


def _page_decorations(canvas, doc):
    """Печатная область — только форма и её реквизиты (без протекающей строки)."""
    canvas.saveState()
    canvas.restoreState()


def build_change_permission_pages(data: dict) -> list[list[dict]]:
    """Разбивает строки формы на страницы (форма 9 — первый лист, 9а — далее)."""
    rows = data.get('rows') or [{}]
    per_page = max(1, int(data.get('per_page', 12)))
    pages = [rows[i:i + per_page] for i in range(0, len(rows), per_page)]
    if not pages:
        pages = [[{}]]
    # Графа 18 — всегда общее число страниц; 17 — со второго листа.
    total = len(pages)
    for index, page in enumerate(pages):
        if isinstance(page, list):
            page = {'rows': page, '17': str(index + 1) if index > 0 else '—',
                    '18': str(total)}
        else:
            page['17'] = str(index + 1) if index > 0 else '—'
            page['18'] = str(total)
        pages[index] = page
    return pages


def build_change_permission_pdf(data: dict) -> BytesIO:
    """Собирает PDF формы 9/9а (reportlab) с той же геометрией, что HTML."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=LEFT_MARGIN,
        rightMargin=RIGHT_MARGIN,
        topMargin=TOP_MARGIN,
        bottomMargin=BOTTOM_MARGIN,
        title='Форма 9/9а',
        author=data.get('author').username if data.get('author') else 'СОД',
    )
    story = []
    pages = build_change_permission_pages(data)
    for index, page in enumerate(pages):
        if index > 0:
            story.append(PageBreak())
        story.append(Paragraph('Форма 9' if index == 0 else 'Форма 9а',
                               _form_line_style()))
        story.append(Paragraph('Разрешение на внесение изменений',
                               _title_style()))
        story.append(_header_table(data))
        story.append(_data_table(page.get('rows', page) if isinstance(page, dict) else page))
        story.append(_signatures_table(data, page))
        story.append(_approvals_table())
    doc.build(story, onFirstPage=_page_decorations, onLaterPages=_page_decorations)
    buffer.seek(0)
    return buffer


def _form_line_style():
    from reportlab.lib.styles import getSampleStyleSheet
    style = getSampleStyleSheet()['Normal']
    style.fontSize = 8
    style.alignment = 2  # right
    return style


def _title_style():
    from reportlab.lib.styles import getSampleStyleSheet
    style = getSampleStyleSheet()['Heading2']
    style.fontSize = 11
    style.alignment = 1  # center
    return style