"""XLSX-экспорт ведомости сверки (S-34, FR-15): openpyxl, несколько листов.

Листы: «Сводка», «1. Исходные данные», «2. Инструмент», «Шаги скилла»,
«Шаги прогонов», «3. Результат», «4. Непроверенное». Пустые состояния
отражаются явными строками; текст экранируется от формул (значение,
начинающееся с «=», остаётся строкой) и управляющих символов.
"""

from __future__ import annotations

import io

from .common import (
    NO_DATA,
    NO_TASKS,
    RESULTS_EMPTY,
    RUNS_EMPTY,
    SOURCE_LABELS,
    STEPS_EMPTY,
    TOOL_LABELS,
    UNCHECKED_EMPTY,
    fmt_dt,
)
from .tables import (
    SKILL_STEP_HEADERS,
    SUMMARY_HEADERS,
    UNCHECKED_HEADERS,
    summary_rows,
    unchecked_rows,
)

MAX_CELL = 32767
HEADER_FILL = '3D5A98'

FINDING_HEADERS = (
    'Задача', 'Находка', 'Машинный статус', 'Код статуса',
    'Сигнал сборщика', 'Сигнал верификатора', 'Цитата', 'Документ НТД',
    'Пункт НТД', 'Редакция НТД', 'Страница', 'Раздел', 'Место',
    'SHA-256 фрагмента', 'Уверенность OCR', 'Конфликты источников',
    'Причина абстенции', 'Сборщик', 'Верификатор',
    'Решение человека (последнее)', 'Комментарий', 'Автор решения',
    'Роль автора', 'Время решения', 'История решений', 'Создана',
)
RUN_STEP_SHEET_HEADERS = (
    'Задача', 'Прогон', 'Шаг', 'Вид', 'Действие', 'Промпт', 'Статус',
    'Модель', 'Провайдер', 'Начало', 'Конец', 'Латентность, мс',
    'Токены промпта', 'Токены ответа', 'Стоимость, USD', 'Корреляция',
)
SKILL_STEP_SHEET_HEADERS = ('Задача',) + SKILL_STEP_HEADERS


def _safe(value):
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    if value is None:
        return ''
    if not isinstance(value, str):
        return value
    text = ILLEGAL_CHARACTERS_RE.sub('', value)
    return text[:MAX_CELL] if len(text) > MAX_CELL else text


def _put(ws, row, col, value):
    from openpyxl.styles import Alignment

    cell = ws.cell(row=row, column=col)
    safe = _safe(value)
    cell.value = safe
    if isinstance(safe, str) and safe.startswith('='):
        # Защита от внедрения формул: текст из данных не исполняется Excel.
        cell.data_type = 's'
    cell.alignment = Alignment(wrap_text=True, vertical='top')
    return cell


def _write_table(ws, start_row, headers, rows, *, widths=None, freeze=True):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col)
        cell.value = str(header)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor=HEADER_FILL)
        cell.alignment = Alignment(wrap_text=True, vertical='center')
    row_index = start_row
    for row in rows:
        row_index += 1
        for col, value in enumerate(row, start=1):
            _put(ws, row_index, col, value)
    for col, header in enumerate(headers, start=1):
        longest = len(str(header))
        for row in rows:
            if col - 1 < len(row):
                longest = max(
                    longest, min(len(str(row[col - 1] or '')), 80),
                )
        width = (
            widths[col - 1] if widths and col - 1 < len(widths)
            else min(max(10, longest + 2), 60)
        )
        ws.column_dimensions[get_column_letter(col)].width = width
    if freeze:
        ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
    return row_index


def _empty_row(headers, text):
    return [text] + [''] * (len(headers) - 1)


def _write_summary(ws, report):
    from openpyxl.styles import Font

    ws['A1'] = report.title
    ws['A1'].font = Font(bold=True, size=14, color='1F2A44')
    meta = (
        ('Область', report.scope_title),
        ('Дата формирования', fmt_dt(report.generated_at)),
        ('Сформировал', report.generated_by),
        ('Форма отчёта', report.form_version),
    )
    row = 3
    for label, value in meta:
        ws.cell(row=row, column=1, value=label).font = Font(bold=True)
        _put(ws, row, 2, value)
        row += 1
    _write_table(
        ws, row + 1, SUMMARY_HEADERS, summary_rows(report),
        widths=(46, 70), freeze=False,
    )


def _findings_rows(report):
    rows = []
    for task_section in report.tasks:
        for view in task_section.result:
            latest = view['latest_decision']
            rows.append([
                f'№{task_section.task_id}', f'№{view["finding_id"]}',
                view['candidate_label'], view['candidate_status'],
                view['collector_label'], view['verifier_label'],
                view['quote'], view['norm_document'], view['norm_clause'],
                view['norm_revision'],
                view['page_number'] if view['page_number'] is not None else '—',
                view['section'] or '—', view['place'], view['fragment_hash'],
                view['ocr_display'], view['conflicts_display'],
                view['abstention_label'], view['collector_text'],
                view['verifier_text'],
                latest['decision_label'] if latest else 'нет решения',
                (latest['comment'] or '—') if latest else '—',
                latest['author'] if latest else '—',
                latest['author_role'] if latest else '—',
                latest['decided_at'] if latest else '—',
                view['decision_history'], view['created_at'],
            ])
    return rows


def _run_step_sheet_rows(report):
    rows = []
    for task_section in report.tasks:
        for step in task_section.run_steps:
            rows.append([
                f'№{task_section.task_id}', f'№{step["run_id"]}',
                step['step_id'], step['kind'], step['action'],
                step['prompt_ref'], step['status_label'], step['model'],
                step['provider'], step['started_at'], step['finished_at'],
                step['latency_ms'] if step['latency_ms'] is not None else '—',
                step['prompt_tokens'], step['completion_tokens'],
                step['cost_est'] or '—', step['correlation_id'] or '—',
            ])
    return rows


def _skill_step_sheet_rows(report):
    rows = []
    for task_section in report.tasks:
        for step in task_section.skill_steps:
            rows.append([
                f'№{task_section.task_id}', step['step_id'], step['kind'],
                step['action'], step['prompt_ref'], step['tools'],
                step['requires_citations'],
            ])
    return rows


def report_xlsx(report) -> bytes:
    """Ведомость сверки в XLSX (openpyxl); возвращает байты файла."""
    from openpyxl import Workbook

    workbook = Workbook()
    summary_ws = workbook.active
    summary_ws.title = 'Сводка'
    _write_summary(summary_ws, report)

    headers = [label for _key, label in SOURCE_LABELS]
    rows = [
        [section.source.get(key, NO_DATA) for key, _label in SOURCE_LABELS]
        for section in report.tasks
    ]
    if not rows:
        rows = [_empty_row(headers, NO_TASKS)]
    _write_table(
        workbook.create_sheet('1. Исходные данные'), 1, headers, rows,
    )

    headers = ['Задача'] + [label for _key, label in TOOL_LABELS]
    rows = [
        [f'№{section.task_id}']
        + [section.tool.get(key, NO_DATA) for key, _label in TOOL_LABELS]
        for section in report.tasks
    ]
    if not rows:
        rows = [_empty_row(headers, NO_TASKS)]
    _write_table(workbook.create_sheet('2. Инструмент'), 1, headers, rows)

    headers = list(SKILL_STEP_SHEET_HEADERS)
    rows = _skill_step_sheet_rows(report) or [
        _empty_row(headers, STEPS_EMPTY),
    ]
    _write_table(
        workbook.create_sheet('Шаги скилла'), 1, headers, rows,
    )

    headers = list(RUN_STEP_SHEET_HEADERS)
    rows = _run_step_sheet_rows(report) or [
        _empty_row(headers, RUNS_EMPTY),
    ]
    _write_table(
        workbook.create_sheet('Шаги прогонов'), 1, headers, rows,
    )

    headers = list(FINDING_HEADERS)
    rows = _findings_rows(report) or [_empty_row(headers, RESULTS_EMPTY)]
    _write_table(
        workbook.create_sheet('3. Результат'), 1, headers, rows,
        widths=(
            8, 8, 18, 18, 18, 18, 40, 18, 10, 12, 8, 14, 14, 34,
            12, 18, 26, 40, 40, 16, 28, 18, 14, 16, 36, 16,
        ),
    )

    headers = list(UNCHECKED_HEADERS)
    rows = unchecked_rows(report) or [_empty_row(headers, UNCHECKED_EMPTY)]
    _write_table(
        workbook.create_sheet('4. Непроверенное'), 1, headers, rows,
        widths=(10, 24, 34, 60, 30),
    )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
