"""PDF-экспорт отчёта ГИПа и справки ИИ-поиска (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

import re

from django.utils import timezone

from ai_checks.domain.privacy import (
    RAG_ANSWER_NOT_STORED_NOTICE,
    REPORT_SUMMARY_NOT_STORED_NOTICE,
)

from ._export_fonts import _register_cyrillic_font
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

def gip_report_pdf(report) -> bytes:
    """PDF отчёта ГИПа (reportlab/platypus) — блоки 5–6 бэта-фиксов.

    Шрифт с кириллицей (GolosText/DejaVuSans TTF; без них — понятная
    ошибка, блок 3 зачистки).
    Структура (как у отчётов Аудитора):
    1) титульный блок (проект, период, дата, автор);
    2) краткое резюме (LLM);
    3) статистика (таблица по статусам + по ответственным);
    4) детализация по документам (таблица);
    5) ключевые проблемы (топ-10);
    6) выводы и рекомендации;
    7) приложение — полный список замечаний.
    """
    import io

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

    font, font_bold = _register_cyrillic_font()
    accent = colors.HexColor('#3D5A98')
    grid = colors.HexColor('#B9C2CC')

    styles = {
        'title': ParagraphStyle(
            'title', fontName=font_bold, fontSize=15, leading=20,
            spaceAfter=8,
        ),
        'meta': ParagraphStyle(
            'meta', fontName=font, fontSize=9.5, leading=13,
            textColor=colors.HexColor('#444444'),
        ),
        'h2': ParagraphStyle(
            'h2', fontName=font_bold, fontSize=12, leading=16,
            spaceBefore=12, spaceAfter=4,
        ),
        'body': ParagraphStyle(
            'body', fontName=font, fontSize=9.5, leading=13.5,
        ),
        'cell': ParagraphStyle(
            'cell', fontName=font, fontSize=8, leading=10.5,
        ),
        'cell_head': ParagraphStyle(
            'cell_head', fontName=font_bold, fontSize=8, leading=10.5,
            textColor=colors.white,
        ),
    }

    payload = report.payload or {}
    period_start, period_end = _report_period(report)
    author = _user_label(report.created_by)

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=_report_title(report),
        author=author,
    )

    def _para(text: str, style: str) -> Paragraph:
        return Paragraph(str(text), styles[style])

    def _table(data: list, widths: list) -> Table:
        table = Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.4, grid),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BACKGROUND', (0, 0), (-1, 0), accent),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1),
             [colors.white, colors.HexColor('#F2F5F8')]),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ]))
        return table

    def _header_cells(headers: tuple) -> list:
        return [_para(header, 'cell_head') for header in headers]

    story = []

    # 1) Титульный блок.
    story.append(_para(_report_title(report), 'title'))
    by_status = payload.get('by_status', {})
    story.append(_para(
        f'Проект: {report.project.name} · шифр {report.project.code}',
        'meta',
    ))
    story.append(_para(
        f'Период: {period_start.strftime("%d.%m.%Y")} — '
        f'{period_end.strftime("%d.%m.%Y")}',
        'meta',
    ))
    story.append(_para(
        f'Дата формирования: {timezone.localdate().strftime("%d.%m.%Y")} · '
        f'Автор: {author}',
        'meta',
    ))

    # 2) Резюме модели в отчёте не хранится (FR-9): честная пометка,
    # агрегаты и детерминированные выводы — ниже.
    story.append(_para(REPORT_SUMMARY_NOT_STORED_NOTICE, 'meta'))

    # 3) Статистика: по статусам + по ответственным.
    story.append(_para('Статистика', 'h2'))
    stats = [[
        _para('Показатель', 'cell_head'),
        _para('Значение', 'cell_head'),
    ]]
    stats.append([_para('Всего замечаний', 'body'),
                  _para(str(payload.get('total_issues', 0)), 'body')])
    for group in ISSUE_GROUP_ORDER:
        stats.append([
            _para(ISSUE_GROUP_LABELS[group], 'body'),
            _para(str(by_status.get(group, 0)), 'body'),
        ])
    stats.append([_para('Просрочено', 'body'),
                  _para(str(payload.get('overdue_count', 0)), 'body')])
    story.append(_table(stats, [110 * mm, 30 * mm]))

    if payload.get('by_assignee'):
        story.append(Spacer(1, 6))
        assignee_table = [[
            _para('Ответственный', 'cell_head'),
            _para('Замечаний', 'cell_head'),
        ]]
        for name, count in payload['by_assignee'].items():
            assignee_table.append([
                _para(name, 'body'), _para(str(count), 'body'),
            ])
        story.append(_table(assignee_table, [110 * mm, 30 * mm]))

    # 4) Детализация по документам.
    story.append(_para('Детализация по документам', 'h2'))
    documents = _report_document_breakdown(report)
    if documents:
        document_rows = [_header_cells(
            ('Документ', 'Замечаний', 'Статусы'),
        )]
        for item in documents:
            document_rows.append([
                _para(item['document'], 'cell'),
                _para(item['total'], 'cell'),
                _para(item['statuses'], 'cell'),
            ])
        story.append(_table(document_rows, [55 * mm, 25 * mm, 60 * mm]))
    else:
        story.append(_para('Замечаний за период нет.', 'body'))

    # 5) Ключевые проблемы (топ-10 из payload).
    story.append(_para('Ключевые проблемы', 'h2'))
    top_issues = payload.get('top_issues') or []
    if top_issues:
        for index, issue in enumerate(top_issues[:10], start=1):
            parts = [f"{index}. {issue.get('message', '')}"]
            details = [issue.get('document', '')]
            if issue.get('page'):
                details.append(f"лист {issue['page']}")
            if issue.get('status'):
                details.append(issue['status'])
            if issue.get('due_date'):
                details.append(f"срок {issue['due_date']}")
            if issue.get('assignee'):
                details.append(f"ответственный: {issue['assignee']}")
            story.append(_para(
                ' '.join(parts) + ' — ' + '; '.join(filter(None, details)),
                'body',
            ))
    else:
        story.append(_para('Ключевых проблем не выделено.', 'body'))

    # 6) Выводы и рекомендации (треб. 12; детерминированные, без LLM).
    story.append(_para('Выводы и рекомендации', 'h2'))
    for conclusion in _report_conclusions(report):
        story.append(_para(f'• {conclusion}', 'body'))

    # 7) Приложение: полный список замечаний.
    rows = _report_rows(report)
    if rows:
        story.append(PageBreak())
        story.append(_para('Приложение. Полный список замечаний', 'h2'))
        appendix = [_header_cells((
            '№', 'Документ', 'Лист', 'Статус', 'Срок',
            'Ответственный', 'Замечание',
        ))]
        for row in rows:
            appendix.append([
                _para(value, 'cell') for value in row
            ])
        story.append(_table(appendix, [
            8 * mm, 32 * mm, 12 * mm, 22 * mm, 20 * mm, 30 * mm, 48 * mm,
        ]))

    def _draw_page_number(canvas, _document) -> None:
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor('#777777'))
        canvas.drawCentredString(
            A4[0] / 2, 8 * mm, str(canvas.getPageNumber()),
        )
        canvas.restoreState()

    document.build(
        story,
        onFirstPage=_draw_page_number,
        onLaterPages=_draw_page_number,
    )
    return buffer.getvalue()


def rag_report_pdf(query) -> bytes:
    """Справка ИИ-поиска в PDF (треб. 6.3) — reportlab/platypus.

    FR-9/S-03: сырой текст ответа модели в БД не хранится, поэтому
    справка печатает вопрос, метаданные (автор, дата, модель), снимок
    источников query.sources (JSON) на момент запроса и честную пометку
    вместо ответа/выводов/рекомендаций LLM.

    Оформление:
    - Шапка в виде таблицы с фоном #E8ECF1;
    - Блок «Вопрос» — выделенный (backColor='#F5F7FA');
    - Источники — таблицей (№ | Документ | Лист/раздел | Цитата);
    - Подвал: «Сформировано автоматически… · Стр. N из M».
    """
    import io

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

    font, font_bold = _register_cyrillic_font()
    accent = colors.HexColor('#3D5A98')
    header_bg = colors.HexColor('#E8ECF1')
    question_bg = colors.HexColor('#F5F7FA')
    grid = colors.HexColor('#B9C2CC')

    styles = {
        'title': ParagraphStyle(
            'rag_title', fontName=font_bold, fontSize=14, leading=19,
            spaceAfter=6,
        ),
        'meta': ParagraphStyle(
            'rag_meta', fontName=font, fontSize=9.5, leading=13,
            textColor=colors.HexColor('#444444'),
        ),
        'h2': ParagraphStyle(
            'rag_h2', fontName=font_bold, fontSize=11.5, leading=15,
            spaceBefore=10, spaceAfter=3,
        ),
        'body': ParagraphStyle(
            'rag_body', fontName=font, fontSize=9.5, leading=13.5,
        ),
        'muted': ParagraphStyle(
            'rag_muted', fontName=font, fontSize=8.5, leading=11.5,
            textColor=colors.HexColor('#555555'),
        ),
        'question': ParagraphStyle(
            'rag_question', fontName=font, fontSize=9.5, leading=13.5,
            backColor=question_bg, borderPadding=6, leftIndent=6,
        ),
        'cell': ParagraphStyle(
            'rag_cell', fontName=font, fontSize=8, leading=10.5,
        ),
        'cell_head': ParagraphStyle(
            'rag_cell_head', fontName=font_bold, fontSize=8, leading=10.5,
            textColor=colors.white,
        ),
    }

    def _esc(text) -> str:
        return (
            str(text or '')
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
        )

    def _strip_html(text) -> str:
        """Убирает HTML-теги из текста (источники могут содержать <table>...)."""
        return re.sub(r'<[^>]+>', '', str(text or ''))

    author = _user_label(query.user)
    project = query.project
    today_str = timezone.localdate().strftime('%d.%m.%Y')

    buffer = io.BytesIO()

    # --- Хелпер для подвала ---
    def _footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor('#888888'))
        w = canvas.getWidth()
        footer_text = (
            f'Сформировано автоматически системой Stream-CAD (СОД) · '
            f'{today_str} · ИИ-поиск (RAG)'
        )
        canvas.drawCentredString(w / 2, 8 * mm, footer_text)
        canvas.drawRightString(w - 18 * mm, 8 * mm, f'Стр. {canvas.getPageNumber()}')
        canvas.restoreState()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=22 * mm,
        title=f'Справка ИИ-поиска #{query.pk}',
        author=author,
        onPage=_footer,
    )

    story = []

    # === ШАПКА (таблица с фоном) ===
    header_cells = [
        [
            Paragraph(f'Справка ИИ-поиска №{query.pk}', styles['title']),
            Paragraph(f'Дата: {today_str}', styles['meta']),
        ]
    ]
    header_table = Table(header_cells, colWidths=[A4[0] - 36 * mm, None])
    header_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), header_bg),
        ('FONTNAME', (0, 0), (-1, 0), font_bold),
        ('FONTSIZE', (0, 0), (-1, 0), 14),
        ('PADDING', (0, 0), (-1, 0), 8),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, grid),
    ]))
    story.append(header_table)

    # Информация о проекте/авторе
    info_rows = []
    if project is not None:
        info_rows.append(f'Проект: {_esc(project.name)} ({_esc(project.code)})')
    info_rows.append(f'Автор: {_esc(author)}')
    if query.model:
        info_rows.append(f'Модель: {_esc(query.model)}')
    for line in info_rows:
        story.append(Paragraph(line, styles['meta']))
    story.append(Spacer(1, 8 * mm))

    # === БЛОК «ВОПРОС» (выделенный) ===
    story.append(Paragraph('Вопрос', styles['h2']))
    question_text = query.question or '—'
    q_table = Table(
        [[Paragraph(_esc(question_text), styles['question'])]],
        colWidths=A4[0] - 36 * mm,
    )
    q_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), question_bg),
        ('BOX', (0, 0), (-1, -1), 0.5, grid),
        ('PADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(q_table)
    story.append(Spacer(1, 8 * mm))

    # === БЛОК «ОТВЕТ»: сырой ответ модели не хранится (FR-9) ===
    story.append(Paragraph('Ответ', styles['h2']))
    story.append(Paragraph(
        _esc(RAG_ANSWER_NOT_STORED_NOTICE), styles['body'],
    ))
    story.append(Spacer(1, 8 * mm))

    # === БЛОК «ИСТОЧНИКИ» (таблицей) ===
    story.append(Paragraph('Источники', styles['h2']))
    sources = query.sources or []
    if not sources:
        story.append(Paragraph('—', styles['body']))
    else:
        source_rows = [
            [_para(f'№', 'cell_head'),
             _para('Документ', 'cell_head'),
             _para('Лист/раздел', 'cell_head'),
             _para('Цитата', 'cell_head')]
            for _para in [lambda t, s: Paragraph(t, styles[s])]
        ]
        # Исправляю — нужно использовать функции, а не замыкания
        source_rows = [
            [Paragraph('№', styles['cell_head']),
             Paragraph('Документ', styles['cell_head']),
             Paragraph('Лист/раздел', styles['cell_head']),
             Paragraph('Цитата', styles['cell_head'])]
        ]
        for index, source in enumerate(sources, start=1):
            meta_parts = []
            sc = source.get('section_code')
            if sc and sc != 'COMMON':
                meta_parts.append(f'раздел {sc}')
            if source.get('page'):
                meta_parts.append(f'лист {source["page"]}')
            meta = ', '.join(meta_parts) if meta_parts else '—'
            source_rows.append([
                Paragraph(str(index), styles['cell']),
                Paragraph(_esc(_strip_html(source.get('document_title', '—'))), styles['cell']),
                Paragraph(_esc(meta), styles['cell']),
                Paragraph(
                    _esc(_strip_html(str(source.get('text', ''))[:200])),
                    styles['muted'],
                ),
            ])
        source_table = Table(
            source_rows,
            colWidths=[8 * mm, 45 * mm, 30 * mm, 100 * mm],
            repeatRows=1,
        )
        source_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.4, grid),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BACKGROUND', (0, 0), (-1, 0), accent),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1),
             [colors.white, colors.HexColor('#F2F5F8')]),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ]))
        story.append(source_table)
    story.append(Spacer(1, 8 * mm))

    document.build(story)
    return buffer.getvalue()
