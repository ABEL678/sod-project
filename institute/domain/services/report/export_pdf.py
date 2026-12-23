"""PDF-экспорт ведомости сверки (S-34, FR-15): reportlab/platypus.

Шрифт с кириллицей — существующий контур регистрации TTF
(``ai_checks.domain.services._register_cyrillic_font``: GolosText/DejaVuSans,
без шрифта — честная ошибка экспорта). Структура совпадает с DOCX/XLSX:
титульный блок + сводка → четыре обязательные части; разрывы страниц перед
частями 3 и 4; нижний колонтитул — область/форма/дата и номер страницы.
"""

from __future__ import annotations

import io


def _esc(text) -> str:
    return (
        str('' if text is None else text)
        .replace('&', '&amp;')
        .replace('<', '&lt;')
        .replace('>', '&gt;')
        .replace('\n', '<br/>')
    )


def report_pdf(report) -> bytes:
    """Ведомость сверки в PDF (reportlab); возвращает байты файла."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    from ai_checks.domain.services import _register_cyrillic_font

    from .common import (
        NO_TASKS,
        RESULTS_EMPTY,
        RUNS_EMPTY,
        STEPS_EMPTY,
        UNCHECKED_EMPTY,
        fmt_dt,
    )
    from .tables import (
        RUN_STEP_HEADERS,
        SKILL_STEP_HEADERS,
        SUMMARY_HEADERS,
        UNCHECKED_HEADERS,
        finding_rows,
        run_step_rows,
        skill_step_rows,
        summary_rows,
        unchecked_rows,
    )

    font, font_bold = _register_cyrillic_font()
    accent = colors.HexColor('#3D5A98')
    grid = colors.HexColor('#B9C2CC')
    light = colors.HexColor('#F2F5F8')

    styles = {
        'title': ParagraphStyle(
            'rv_title', fontName=font_bold, fontSize=16, leading=20,
            spaceAfter=6,
        ),
        'meta': ParagraphStyle(
            'rv_meta', fontName=font, fontSize=9.2, leading=12.5,
            textColor=colors.HexColor('#444444'),
        ),
        'h1': ParagraphStyle(
            'rv_h1', fontName=font_bold, fontSize=13, leading=17,
            spaceBefore=12, spaceAfter=4,
        ),
        'h2': ParagraphStyle(
            'rv_h2', fontName=font_bold, fontSize=11, leading=14,
            spaceBefore=8, spaceAfter=3,
        ),
        'h3': ParagraphStyle(
            'rv_h3', fontName=font_bold, fontSize=9.8, leading=13,
            spaceBefore=6, spaceAfter=2,
        ),
        'body': ParagraphStyle(
            'rv_body', fontName=font, fontSize=9.3, leading=12.8,
        ),
        'cell': ParagraphStyle(
            'rv_cell', fontName=font, fontSize=8, leading=10.4,
        ),
        'cell_label': ParagraphStyle(
            'rv_cell_label', fontName=font_bold, fontSize=8, leading=10.4,
        ),
        'cell_head': ParagraphStyle(
            'rv_cell_head', fontName=font_bold, fontSize=8, leading=10.4,
            textColor=colors.white,
        ),
    }

    def _p(text, style):
        return Paragraph(_esc(text), styles[style])

    def _table_style(header=True):
        commands = [
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('GRID', (0, 0), (-1, -1), 0.4, grid),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 2.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
        ]
        if header:
            commands.extend([
                ('BACKGROUND', (0, 0), (-1, 0), accent),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1),
                 [colors.white, light]),
            ])
        return TableStyle(commands)

    def _kv(rows):
        data = [
            [_p(label, 'cell_label'), _p(value, 'cell')]
            for label, value in rows
        ]
        table = Table(data, colWidths=[42 * mm, 136 * mm])
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('GRID', (0, 0), (-1, -1), 0.4, grid),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BACKGROUND', (0, 0), (0, -1), light),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 2.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
        ]))
        return table

    def _data(headers, rows, widths):
        data = [[_p(header, 'cell_head') for header in headers]]
        for row in rows:
            data.append([_p(cell, 'cell') for cell in row])
        table = Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(_table_style(header=True))
        return table

    generated_at = fmt_dt(report.generated_at)
    buffer = io.BytesIO()

    def _footer(canvas, _document):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor('#777777'))
        left = (
            f'{report.title} · {report.scope_title}'
            f' · форма {report.form_version} · {generated_at}'
        )
        if len(left) > 110:
            left = left[:107] + '...'
        canvas.drawString(16 * mm, 9 * mm, left)
        canvas.drawRightString(
            A4[0] - 16 * mm, 9 * mm, f'Стр. {canvas.getPageNumber()}',
        )
        canvas.restoreState()

    pdf_doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=18 * mm,
        title=f'{report.title} — {report.scope_title}',
        author=report.generated_by,
        subject=report.scope_title,
        creator=f'Stream-CAD СОД, форма {report.form_version}',
    )

    summary = report.summary
    story = [
        _p(report.title, 'title'),
        _p(f'Область: {report.scope_title}', 'meta'),
        _p(
            f'Дата формирования: {generated_at}'
            f' · Сформировал: {report.generated_by}',
            'meta',
        ),
        _p(
            f'Форма отчёта: {report.form_version}'
            f' · Задач: {summary.get("tasks", 0)}'
            f' · Находок: {summary.get("findings", 0)}'
            f' · Непроверенных позиций: {summary.get("unchecked", 0)}',
            'meta',
        ),
        Spacer(1, 5),
        _data(
            SUMMARY_HEADERS, summary_rows(report), [110 * mm, 68 * mm],
        ),
    ]

    # 1. Исходные данные.
    story.append(_p('1. Исходные данные', 'h1'))
    if not report.tasks:
        story.append(_p(NO_TASKS, 'body'))
    for task_section in report.tasks:
        story.append(_p(f'Задача сверки №{task_section.task_id}', 'h2'))
        story.append(_kv(task_section.source_rows))

    # 2. Применённый инструмент.
    story.append(_p('2. Применённый инструмент', 'h1'))
    if not report.tasks:
        story.append(_p(NO_TASKS, 'body'))
    for task_section in report.tasks:
        story.append(_p(f'Задача сверки №{task_section.task_id}', 'h2'))
        story.append(_kv(task_section.tool_rows))
        story.append(_p('Шаги скилла', 'h3'))
        if task_section.skill_steps:
            story.append(_data(
                SKILL_STEP_HEADERS, skill_step_rows(task_section),
                [16 * mm, 34 * mm, 33 * mm, 35 * mm, 44 * mm, 16 * mm],
            ))
        else:
            story.append(_p(STEPS_EMPTY, 'body'))
        story.append(_p('Прогоны и трасса шагов', 'h3'))
        if task_section.run_steps:
            story.append(_data(
                RUN_STEP_HEADERS, run_step_rows(task_section),
                [26 * mm, 20 * mm, 38 * mm, 28 * mm, 66 * mm],
            ))
        else:
            story.append(_p(RUNS_EMPTY, 'body'))

    # 3. Результат.
    story.append(PageBreak())
    story.append(_p('3. Результат', 'h1'))
    for task_section in report.tasks:
        story.append(_p(f'Задача сверки №{task_section.task_id}', 'h2'))
        if not task_section.result:
            story.append(_p(RESULTS_EMPTY, 'body'))
            continue
        for view in task_section.result:
            story.append(_p(
                f'Находка №{view["finding_id"]} — {view["candidate_label"]}',
                'h3',
            ))
            story.append(_kv(finding_rows(view)))
    if not report.tasks:
        story.append(_p(RESULTS_EMPTY, 'body'))

    # 4. Список непроверенного.
    story.append(PageBreak())
    story.append(_p('4. Список непроверенного', 'h1'))
    all_unchecked = report.all_unchecked
    if all_unchecked:
        story.append(_data(
            UNCHECKED_HEADERS, unchecked_rows(report),
            [14 * mm, 26 * mm, 34 * mm, 66 * mm, 38 * mm],
        ))
    else:
        story.append(_p(UNCHECKED_EMPTY, 'body'))

    pdf_doc.build(
        story, onFirstPage=_footer, onLaterPages=_footer,
    )
    return buffer.getvalue()
