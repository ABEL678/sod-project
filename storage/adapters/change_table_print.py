"""Форма 10 (приложение М) в PDF: таблица регистрации изменений.

Вынесено из ``storage/adapters/rvi_print.py`` правкой по аудиту R20
(файл переставал укладываться в правило «файл ≤ 800 строк», ``AGENTS.md``).
Публичное имя осталось по старому адресу: ``rvi_print`` реэкспортирует
:func:`build_document_change_table_pdf`, вьюха формы 10 импортирует его
оттуда же, как раньше.

Здесь же — **легенда двух знаков пустоты** (аудит R20, B-2 и M-1): в
печатной форме «нет данных» и прочерк означают разное, и человек,
получивший распечатку, не должен угадывать смысл прочерка. Тот же текст
печатает HTML-форма (``document_change_table.html``,
``data-role="change-table-sheets-legend"``).

Шрифт, экранирование и короткая дата живут в ``rvi_print``; импорт внутри
функции — чтобы не было цикла модулей (``rvi_print`` импортирует этот
модуль на уровне модуля).
"""

from io import BytesIO

# Графы формы 10, где возможны два знака пустоты (аудит R20, M-1).
CHANGE_TABLE_MARK_FIELDS = (
    'changed_sheets',
    'replaced_sheets',
    'new_sheets',
    'annulled_sheets',
    'total_sheets',
)

# Легенда двух знаков пустоты — тот же смысл, что в HTML-оговорке
# (``document_change_table.html``, ``data-role="change-table-sheets-legend"``).
# Печать уходит заказчику: человек не должен угадывать, что значит прочерк.
CHANGE_TABLE_EMPTY_NOTE = (
    'Версий, выпущенных по разрешению на внесение изменений, нет — строки '
    'таблицы не заполняются.'
)


def change_table_marks_legend() -> str:
    """Расшифровка двух знаков пустоты для печатной формы 10."""
    from storage.domain.services.change_registration import (
        SHEET_DATA_MISSING,
        SHEET_NONE_MARK,
    )

    return (
        f'«{SHEET_DATA_MISSING}» — сведения о листах не введены; '
        f'«{SHEET_NONE_MARK}» — данные введены, листов этого вида '
        'в изменении нет.'
    )


def change_table_needs_legend(rows) -> bool:
    """Нужна ли легенда: в графах есть «нет данных» или прочерк.

    Пустая таблица (документ без версий по РВИ) тоже печатает «нет данных»
    во всех клетках — значит, легенда нужна и ей.
    """
    from storage.domain.services.change_registration import (
        SHEET_DATA_MISSING,
        SHEET_NONE_MARK,
    )

    if not rows:
        return True
    for row in rows:
        for field in CHANGE_TABLE_MARK_FIELDS:
            if row.get(field) in (SHEET_DATA_MISSING, SHEET_NONE_MARK):
                return True
    return False


def build_form_not_applicable_pdf(
    document,
    reason: str,
    title: str = 'Форма 10 (приложение М)',
    subtitle: str = '',
) -> BytesIO:
    """PDF-ответ «форма не формируется» с явной причиной (Р20-v2).

    Решение владельца от 16.12.2026: для документа в статусе «В работе»
    (и для РВИ, вносящего изменения в такой документ) формы 10 и 9 не
    печатаются. Пустой бланк с прочерками читался бы как ошибка данных,
    поэтому печатается лист с причиной — человек получает документ, из
    которого понятно, почему таблицы нет. ``title``/``subtitle`` задаёт
    вызывающий; вызывающие — форма 10 (по документу) и форма 9/9а (по РВИ,
    ``storage/adapters/views/change_permissions.py``).
    """
    from storage.adapters.rvi_print import _escape, _pdf_fonts

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    font, font_bold = _pdf_fonts()
    title_style = ParagraphStyle(
        'na-title', fontName=font_bold, fontSize=11, leading=14,
    )
    body_style = ParagraphStyle(
        'na-body', fontName=font, fontSize=9, leading=12,
    )
    if not subtitle and getattr(document, 'project', None) is not None:
        subtitle = (
            f'{document.project.code} · {document.code} — {document.name}'
        )
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f'{title} — форма не формируется',
        author='СОД',
    )
    story = [Paragraph(_escape(title), title_style)]
    if subtitle:
        story.append(Paragraph(_escape(subtitle), body_style))
    story.extend([Spacer(1, 6 * mm), Paragraph(_escape(reason), body_style)])
    doc.build(story)
    buffer.seek(0)
    return buffer


def build_document_change_table_pdf(document, rows) -> BytesIO:
    """PDF формы 10 (таблица регистрации изменений, приложение М)."""
    from storage.adapters.rvi_print import _date_short, _escape, _pdf_fonts

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    font, font_bold = _pdf_fonts()
    styles = {
        'title': ParagraphStyle(
            'ct-title', fontName=font_bold, fontSize=11, leading=13,
        ),
        'subtitle': ParagraphStyle(
            'ct-subtitle', fontName=font, fontSize=8, leading=10,
        ),
        'head': ParagraphStyle(
            'ct-head', fontName=font_bold, fontSize=6.5, leading=7.5,
        ),
        'cell': ParagraphStyle(
            'ct-cell', fontName=font, fontSize=7, leading=8.4,
        ),
    }
    headers = [
        'Изм.',
        'Номер док.',
        'Дата',
        'Листы изменённые',
        'Листы заменённые',
        'Листы новые',
        'Листы аннулированные',
        'Всего листов в док.',
    ]
    table_data = [[Paragraph(header, styles['head']) for header in headers]]
    for row in rows:
        table_data.append([
            Paragraph(str(row['change_number']), styles['cell']),
            Paragraph(_escape(row['permission_code']), styles['cell']),
            Paragraph(_date_short(row['date']), styles['cell']),
            Paragraph(row['changed_sheets'], styles['cell']),
            Paragraph(row['replaced_sheets'], styles['cell']),
            Paragraph(row['new_sheets'], styles['cell']),
            Paragraph(row['annulled_sheets'], styles['cell']),
            Paragraph(row['total_sheets'], styles['cell']),
        ])
    if not rows:
        # Документ без версий по РВИ: «нет данных» вместо безмолвного
        # прочерка (аудит R20, B-2) — тот же знак, что в HTML-форме.
        from storage.domain.services.change_registration import (
            SHEET_DATA_MISSING,
        )

        table_data.append([
            Paragraph(SHEET_DATA_MISSING, styles['cell']) for _ in headers
        ])

    widths = [
        11 * mm, 24 * mm, 16 * mm, 25 * mm, 25 * mm, 21 * mm, 31 * mm, 24 * mm,
    ]
    table = Table(table_data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 1.2 * mm),
        ('RIGHTPADDING', (0, 0), (-1, -1), 1.2 * mm),
        ('TOPPADDING', (0, 0), (-1, -1), 0.8 * mm),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0.8 * mm),
    ]))

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title=f'Таблица регистрации изменений {document.code}',
        author='СОД',
    )
    story = [
        Paragraph('Таблица регистрации изменений', styles['title']),
        Paragraph(
            f'{document.project.code} · {document.code} — {document.name}',
            styles['subtitle'],
        ),
        Spacer(1, 3 * mm),
        table,
    ]
    # Два знака пустоты в печати различимы по смыслу, а не только по тексту
    # клетки: легенда печатается там, где эти знаки вообще встречаются
    # (аудит R20, M-1).
    if change_table_needs_legend(rows):
        if not rows:
            story.append(Spacer(1, 2 * mm))
            story.append(
                Paragraph(_escape(CHANGE_TABLE_EMPTY_NOTE), styles['subtitle']),
            )
        story.append(Spacer(1, 2 * mm))
        story.append(
            Paragraph(_escape(change_table_marks_legend()), styles['subtitle']),
        )
    doc.build(story)
    buffer.seek(0)
    return buffer
