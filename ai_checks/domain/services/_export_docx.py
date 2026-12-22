"""Word-экспорт отчёта ГИПа (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

from django.utils import timezone

from ai_checks.domain.privacy import REPORT_SUMMARY_NOT_STORED_NOTICE

from ._reports import (
    ISSUE_GROUP_LABELS,
    ISSUE_GROUP_ORDER,
    _report_conclusions,
    _report_document_breakdown,
    _report_period,
    _report_rows,
    _report_title,
    _user_label,
)

def gip_report_docx(report) -> bytes:
    """Word-отчёт ГИПа (python-docx) — блок 6: структура как в PDF.

    Титульный блок → краткое резюме (LLM) → статистика → детализация
    по документам → ключевые проблемы → выводы и рекомендации →
    приложение (полный список замечаний).
    """
    import io

    from docx import Document as DocxDocument
    from docx.shared import Pt

    document = DocxDocument()
    payload = report.payload or {}
    period_start, period_end = _report_period(report)
    author = _user_label(report.created_by)
    by_status = payload.get('by_status', {})

    # Титульный блок.
    document.add_heading(_report_title(report), level=1)
    document.add_paragraph(
        f'Проект: {report.project.name} · шифр {report.project.code}',
    )
    document.add_paragraph(
        f'Период: {period_start.strftime("%d.%m.%Y")} — '
        f'{period_end.strftime("%d.%m.%Y")}',
    )
    document.add_paragraph(
        f'Дата формирования: {timezone.localdate().strftime("%d.%m.%Y")} · '
        f'Автор: {author}',
    )

    # Резюме модели в отчёте не хранится (FR-9): честная пометка.
    document.add_paragraph(REPORT_SUMMARY_NOT_STORED_NOTICE)

    # Статистика: по статусам + по ответственным.
    document.add_heading('Статистика', level=2)
    stats = document.add_table(rows=1, cols=2)
    stats.style = 'Table Grid'
    for cell, header in zip(stats.rows[0].cells, ('Показатель', 'Значение')):
        cell.text = header
    stats_rows = [('Всего замечаний', payload.get('total_issues', 0))]
    stats_rows.extend(
        (ISSUE_GROUP_LABELS[group], by_status.get(group, 0))
        for group in ISSUE_GROUP_ORDER
    )
    stats_rows.append(('Просрочено', payload.get('overdue_count', 0)))
    for name, count in stats_rows:
        cells = stats.add_row().cells
        cells[0].text = str(name)
        cells[1].text = str(count)

    if payload.get('by_assignee'):
        assignee = document.add_table(rows=1, cols=2)
        assignee.style = 'Table Grid'
        for cell, header in zip(
            assignee.rows[0].cells,
            ('Ответственный', 'Замечаний'),
        ):
            cell.text = header
        for name, count in payload['by_assignee'].items():
            cells = assignee.add_row().cells
            cells[0].text = str(name)
            cells[1].text = str(count)

    # Детализация по документам.
    document.add_heading('Детализация по документам', level=2)
    documents = _report_document_breakdown(report)
    if documents:
        document_table = document.add_table(rows=1, cols=3)
        document_table.style = 'Table Grid'
        for cell, header in zip(
            document_table.rows[0].cells,
            ('Документ', 'Замечаний', 'Статусы'),
        ):
            cell.text = header
        for item in documents:
            cells = document_table.add_row().cells
            cells[0].text = item['document']
            cells[1].text = str(item['total'])
            cells[2].text = item['statuses']
    else:
        document.add_paragraph('Замечаний за период нет.')

    # Ключевые проблемы (топ-10 из payload).
    document.add_heading('Ключевые проблемы', level=2)
    top_issues = payload.get('top_issues') or []
    if top_issues:
        for index, issue in enumerate(top_issues[:10], start=1):
            details = [issue.get('document', '')]
            if issue.get('page'):
                details.append(f"лист {issue['page']}")
            if issue.get('status'):
                details.append(issue['status'])
            if issue.get('due_date'):
                details.append(f"срок {issue['due_date']}")
            if issue.get('assignee'):
                details.append(f"ответственный: {issue['assignee']}")
            paragraph = document.add_paragraph(style='List Number')
            run = paragraph.add_run(str(issue.get('message', '')))
            run.font.size = Pt(10)
            document.add_paragraph(
                '    — ' + '; '.join(filter(None, details)),
            )
    else:
        document.add_paragraph('Ключевых проблем не выделено.')

    # Выводы и рекомендации (треб. 12).
    document.add_heading('Выводы и рекомендации', level=2)
    for conclusion in _report_conclusions(report):
        document.add_paragraph(conclusion, style='List Bullet')

    # Приложение: полный список замечаний.
    rows = _report_rows(report)
    if rows:
        document.add_heading('Приложение. Полный список замечаний', level=2)
        table = document.add_table(rows=1, cols=7)
        table.style = 'Table Grid'
        for cell, header in zip(
            table.rows[0].cells,
            ('№', 'Документ', 'Лист', 'Статус', 'Срок',
             'Ответственный', 'Замечание'),
        ):
            cell.text = header
        for row in rows:
            cells = table.add_row().cells
            for cell, value in zip(cells, row):
                cell.text = str(value)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
