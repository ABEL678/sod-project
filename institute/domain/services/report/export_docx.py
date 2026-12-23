"""DOCX-экспорт ведомости сверки (S-34, FR-15): python-docx.

Структура: титульный блок (область, дата, автор, форма, сводка) → четыре
обязательные части с заголовками 1–3 уровней, таблицами и разрывами
страниц; нижний колонтитул — форма/дата и нумерация страниц.
"""

from __future__ import annotations

import io

from .common import (
    NO_TASKS,
    REPORT_TITLE,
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

BODY_PT = 9.5
TABLE_PT = 8.0
LABEL_COL_CM = 4.4
VALUE_COL_CM = 13.4


def _cell_text(cell, text, *, bold=False, size=TABLE_PT):
    from docx.shared import Pt

    cell.text = ''
    paragraph = cell.paragraphs[0]
    lines = str('' if text is None else text).split('\n')
    for index, line in enumerate(lines):
        run = paragraph.add_run(line)
        run.bold = bold
        run.font.size = Pt(size)
        if index < len(lines) - 1:
            run.add_break()
    return cell


def _kv_table(docx_out, rows):
    from docx.shared import Cm

    table = docx_out.add_table(rows=0, cols=2)
    table.style = 'Table Grid'
    table.autofit = False
    for label, value in rows:
        cells = table.add_row().cells
        cells[0].width = Cm(LABEL_COL_CM)
        cells[1].width = Cm(VALUE_COL_CM)
        _cell_text(cells[0], label, bold=True)
        _cell_text(cells[1], value)
    return table


def _data_table(docx_out, headers, rows, widths=None):
    from docx.shared import Cm

    table = docx_out.add_table(rows=1, cols=len(headers))
    table.style = 'Table Grid'
    table.autofit = False
    for index, header in enumerate(headers):
        cell = table.rows[0].cells[index]
        if widths:
            cell.width = Cm(widths[index])
        _cell_text(cell, header, bold=True)
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            if widths:
                cells[index].width = Cm(widths[index])
            _cell_text(cells[index], value)
    return table


def _add_field(paragraph, instruction: str):
    """Поле Word (PAGE / NUMPAGES): значение вычисляет сам Word."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    begin = OxmlElement('w:fldChar')
    begin.set(qn('w:fldCharType'), 'begin')
    instr = OxmlElement('w:instrText')
    instr.set(qn('xml:space'), 'preserve')
    instr.text = f' {instruction} '
    separate = OxmlElement('w:fldChar')
    separate.set(qn('w:fldCharType'), 'separate')
    end = OxmlElement('w:fldChar')
    end.set(qn('w:fldCharType'), 'end')
    for element in (begin, instr, separate, end):
        run._r.append(element)
    return run


def _footer(docx_out, report):
    from docx.shared import Pt, RGBColor

    footer = docx_out.sections[0].footer
    paragraph = footer.paragraphs[0]
    paragraph.text = ''
    prefix = (
        f'{REPORT_TITLE} · {report.scope_title} · форма {report.form_version}'
        f' · {fmt_dt(report.generated_at)} · стр. '
    )
    run = paragraph.add_run(prefix)
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    _add_field(paragraph, 'PAGE')
    middle = paragraph.add_run(' из ')
    middle.font.size = Pt(8)
    _add_field(paragraph, 'NUMPAGES')
    for item in paragraph.runs:
        item.font.size = Pt(8)
        item.font.color.rgb = RGBColor(0x66, 0x66, 0x66)


def report_docx(report) -> bytes:
    """Ведомость сверки в DOCX (python-docx); возвращает байты файла."""
    from docx import Document as DocxDocument
    from docx.shared import Cm, Pt

    docx_out = DocxDocument()
    section = docx_out.sections[0]
    section.left_margin = Cm(1.6)
    section.right_margin = Cm(1.6)
    section.top_margin = Cm(1.4)
    section.bottom_margin = Cm(1.6)
    normal = docx_out.styles['Normal']
    normal.font.name = 'Calibri'
    normal.font.size = Pt(BODY_PT)

    props = docx_out.core_properties
    props.title = f'{report.title} — {report.scope_title}'
    props.author = report.generated_by
    props.subject = report.scope_title
    props.comments = f'Форма отчёта {report.form_version}; область: {report.scope}'
    props.created = report.generated_at

    docx_out.add_heading(report.title, level=0)
    docx_out.add_paragraph(f'Область: {report.scope_title}')
    docx_out.add_paragraph(
        f'Дата формирования: {fmt_dt(report.generated_at)}'
        f' · Сформировал: {report.generated_by}',
    )
    summary = report.summary
    docx_out.add_paragraph(
        f'Форма отчёта: {report.form_version}'
        f' · Задач: {summary.get("tasks", 0)}'
        f' · Находок: {summary.get("findings", 0)}'
        f' · Непроверенных позиций: {summary.get("unchecked", 0)}',
    )
    docx_out.add_heading('Сводка', level=2)
    _data_table(
        docx_out, SUMMARY_HEADERS, summary_rows(report), widths=(9.0, 8.8),
    )

    # 1. Исходные данные.
    docx_out.add_heading('1. Исходные данные', level=1)
    if not report.tasks:
        docx_out.add_paragraph(NO_TASKS)
    for task_section in report.tasks:
        docx_out.add_heading(
            f'Задача сверки №{task_section.task_id}', level=2,
        )
        _kv_table(docx_out, task_section.source_rows)

    # 2. Применённый инструмент.
    docx_out.add_heading('2. Применённый инструмент', level=1)
    if not report.tasks:
        docx_out.add_paragraph(NO_TASKS)
    for task_section in report.tasks:
        docx_out.add_heading(
            f'Задача сверки №{task_section.task_id}', level=2,
        )
        _kv_table(docx_out, task_section.tool_rows)
        docx_out.add_heading('Шаги скилла', level=3)
        if task_section.skill_steps:
            _data_table(
                docx_out, SKILL_STEP_HEADERS,
                skill_step_rows(task_section),
                widths=(1.6, 3.0, 3.6, 3.8, 4.2, 1.6),
            )
        else:
            docx_out.add_paragraph(STEPS_EMPTY)
        docx_out.add_heading('Прогоны и трасса шагов', level=3)
        if task_section.run_steps:
            _data_table(
                docx_out, RUN_STEP_HEADERS,
                run_step_rows(task_section),
                widths=(2.6, 2.0, 3.8, 2.8, 6.6),
            )
        else:
            docx_out.add_paragraph(RUNS_EMPTY)

    # 3. Результат.
    docx_out.add_page_break()
    docx_out.add_heading('3. Результат', level=1)
    for task_section in report.tasks:
        docx_out.add_heading(
            f'Задача сверки №{task_section.task_id}', level=2,
        )
        if not task_section.result:
            docx_out.add_paragraph(RESULTS_EMPTY)
            continue
        for view in task_section.result:
            docx_out.add_heading(
                f'Находка №{view["finding_id"]} — {view["candidate_label"]}',
                level=3,
            )
            _kv_table(docx_out, finding_rows(view))
    if not report.tasks:
        docx_out.add_paragraph(RESULTS_EMPTY)

    # 4. Список непроверенного.
    docx_out.add_page_break()
    docx_out.add_heading('4. Список непроверенного', level=1)
    all_unchecked = report.all_unchecked
    if all_unchecked:
        _data_table(
            docx_out, UNCHECKED_HEADERS, unchecked_rows(report),
            widths=(1.4, 2.6, 3.6, 6.6, 3.6),
        )
    else:
        docx_out.add_paragraph(UNCHECKED_EMPTY)

    _footer(docx_out, report)
    buffer = io.BytesIO()
    docx_out.save(buffer)
    return buffer.getvalue()
