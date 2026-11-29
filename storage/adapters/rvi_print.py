"""Печатные формы РВИ (9/9а) и таблицы регистрации изменений (форма 10).

HTML-версии форм живут в шаблонах ``change_permission_print.html`` и
``document_change_table.html``; этот модуль даёт общую разбивку на
страницы и PDF-выгрузку через reportlab — библиотеку, уже принятую в
проекте для печатных форм (см. PDF «Матрицы заданий»).

Компоновка — по оригиналу прил. K ГОСТ Р 21.101-2026 (стр. 48, форма 9):
лист занимает весь формат A4 книжный 210×297. Слева зона 20 мм (сверху
пустая, внизу — вертикальная полоса «Согласовано/Н. контр.» с графами
13–16), форма шириной 185 мм (x 20…205), справа поле 5 мм. Шапка
(графы 1–3) — 2 строки над таблицей данных: «Разрешение» 30 мм /
«Обозначение» 35 мм / поле (2) 120 мм, ниже «(1)» с обозначением
разрешения / «Наименование объекта строительства» / поле (3).
Таблица данных — графы 4–8: Изм. 15, Лист 15, Содержание изменения 100,
Код 15, Примечание 40 мм; номерная строка (4)–(8) — без нижней линии
(по оригиналу зона данных открыта). Нижний блок рисуется на канве
каждой страницы: подписная таблица 4 строки по 5 мм («Изм. внес»,
«Составил», «ГИП», «Утв.»; в строке «Утв.» — номера граф (9)–(11);
графа (9) — подпись от руки, (10) — расшифровка подписи (ФИО),
(11) — дата), поле (12) 95×30 мм, «Лист»/«Листов» (17/18) 10/15 мм.
Страница 1 — форма 9, последующие — форма 9а (шапка повторяется).
Форма 10 (приложение M) — тоже книжная: ширина таблицы пересчитана
от альбомной суммы 257 мм с коэффициентом 0,686.
"""

from io import BytesIO


# Ширины шапки (графы 1–3), мм: «Разрешение» = 15+15 колонок таблицы.
RVI_HEADER_WIDTHS_MM = (30, 35, 120)

# Ширины колонок таблицы данных (графы 4–8), мм — по нижней размерной
# линии оригинала прил. K.
RVI_DATA_WIDTHS_MM = (15, 15, 100, 15, 40)

# Нижний блок, мм: полоса «Согласовано» 4 колонки по 5, ярлык 20,
# (9) 20, (10) 15, (11) 10, поле (12) 95, «Лист» 10, «Листов» 15.
RVI_BOTTOM_WIDTHS_MM = (5, 5, 5, 5, 20, 20, 15, 10, 95, 10, 15)

# Геометрия листа, мм.
RVI_SHEET_W_MM = 210
RVI_SHEET_H_MM = 297
RVI_LEFT_ZONE_MM = 20      # левая зона листа (полоса «Согласовано» внизу)
RVI_RIGHT_MARGIN_MM = 5
RVI_TOP_MARGIN_MM = 5
RVI_BOTTOM_BLOCK_TOP_MM = 35   # верх подписной таблицы (4×5 мм) от низа
RVI_STRIP_TOP_MM = 85          # верх полосы «Согласовано» (10+20+20+30)

# Высоты шапки, мм: строка 1 — 10, строка 2 — 20 (по левой размерной
# линии оригинала 5/10/20/15).
RVI_HEADER_ROW_HEIGHTS_MM = (10, 20)

# Вместимость зоны данных страницы, мм (297 − 5 верх − ~8 подпись −
# 30 шапка − 10 наименования − 5 номера − 35 нижний блок, с запасом).
RVI_FIRST_PAGE_CAPACITY_MM = 196
RVI_NEXT_PAGE_CAPACITY_MM = 196


def _content_lines(text: str) -> int:
    """Оценка числа строк содержания при ширине графы 6 (100 мм)."""
    lines = 0
    for part in (text or '').splitlines() or ['']:
        lines += max(1, (len(part) + 91) // 92)
    return lines


def _row_height_mm(row: dict) -> float:
    """Оценка высоты строки: шапка документа + содержание + отбивка."""
    return 8.0 + _content_lines(row.get('content')) * 4.6 + 4.0


def build_change_permission_pages(data: dict) -> list[list[dict]]:
    """Разбивает строки формы 9/9а на страницы.

    Первая страница — форма 9, каждая следующая — форма 9а. Нехватка
    места определяется по оценке высоты строк; хотя бы одна строка
    попадает на страницу всегда.
    """
    rows = data.get('rows') or []
    pages: list[list[dict]] = []
    current: list[dict] = []
    used = 0.0
    for row in rows:
        capacity = (
            RVI_FIRST_PAGE_CAPACITY_MM
            if not pages
            else RVI_NEXT_PAGE_CAPACITY_MM
        )
        height = _row_height_mm(row)
        if current and used + height > capacity:
            pages.append(current)
            current = []
            used = 0.0
        current.append(row)
        used += height
    if current:
        pages.append(current)
    if not pages:
        pages = [[{
            'document_code': '—',
            'change_number': '—',
            'sheets': '—',
            'content': '',
            'reason_code': '—',
            'note': '—',
        }]]
    return pages


def _pdf_fonts():
    """TTF-шрифт с кириллицей (тот же порядок поиска, что у матрицы)."""
    import sys
    from pathlib import Path

    from django.conf import settings
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    roots = []
    base_dir = getattr(settings, 'BASE_DIR', None)
    if base_dir is not None:
        roots.append(Path(base_dir))
    roots.append(Path(__file__).resolve().parents[2])

    regular = []
    bold = []
    for root in roots:
        fonts_dir = root / 'static' / 'fonts'
        regular.extend([
            ('GolosText', fonts_dir / 'GolosText-Regular.ttf'),
            ('GolosText', fonts_dir / 'GolosText.ttf'),
            ('DejaVuSans', fonts_dir / 'DejaVuSans.ttf'),
        ])
        bold.extend([
            ('GolosText-Bold', fonts_dir / 'GolosText-Bold.ttf'),
            ('DejaVuSans-Bold', fonts_dir / 'DejaVuSans-Bold.ttf'),
        ])
    if sys.platform != 'win32':
        system = Path('/usr/share/fonts/truetype/dejavu')
        regular.append(('DejaVuSans', system / 'DejaVuSans.ttf'))
        bold.append(('DejaVuSans-Bold', system / 'DejaVuSans-Bold.ttf'))

    for name, path in regular:
        if not path.exists():
            continue
        pdfmetrics.registerFont(TTFont(name, str(path)))
        bold_name = name
        for candidate, candidate_path in bold:
            if candidate_path.exists():
                pdfmetrics.registerFont(
                    TTFont(candidate, str(candidate_path)),
                )
                bold_name = candidate
                break
        addMapping(name, 0, 0, name)
        addMapping(name, 1, 0, bold_name)
        return name, bold_name

    raise RuntimeError(
        'Экспорт PDF РВИ недоступен: не найден TTF-шрифт с кириллицей. '
        'Положите GolosText-Regular.ttf или DejaVuSans.ttf в static/fonts/.'
    )


def _date_short(value) -> str:
    """Дата подписи — две последние цифры года (графы подписей)."""
    return value.strftime('%d.%m.%y') if value else '—'


def _person(user) -> str:
    if user is None:
        return '—'
    return user.get_full_name() or user.username


def _escape(text: str) -> str:
    from xml.sax.saxutils import escape

    return escape(str(text or '')).replace('\n', '<br/>')


def _short_name(user) -> str:
    """ФИО в формате «Фамилия И. О.» для узких граф подписей (10)."""
    full = _person(user)
    parts = full.split()
    if len(parts) >= 3:
        return f'{parts[0]} {parts[1][0]}. {parts[2][0]}.'
    if len(parts) == 2:
        return f'{parts[0]} {parts[1][0]}.'
    return full


def _draw_rvi_bottom_block(canvas, font, total_pages: int) -> None:
    """Нижний блок формы 9/9а на канве: полоса «Согласовано», подписная
    таблица 4×5 мм, поле (12), «Лист»/«Листов» (17/18). Размеры в мм
    от низа листа — по оригиналу прил. K."""
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    black = colors.black
    canvas.saveState()
    canvas.setLineWidth(0.5)
    canvas.setStrokeColor(black)

    def rect(x0, y0, x1, y1):
        canvas.rect(
            x0 * mm, y0 * mm, (x1 - x0) * mm, (y1 - y0) * mm,
            stroke=1, fill=0,
        )

    def center_text(x, y, text, size=5.5):
        canvas.setFont(font, size)
        canvas.drawCentredString(x * mm, y * mm, text)

    def left_text(x, y, text, size=6.5):
        canvas.setFont(font, size)
        canvas.drawString(x * mm, y * mm, text)

    def rotated_text(x_center, y_center, text):
        canvas.saveState()
        canvas.translate(x_center * mm, y_center * mm)
        canvas.rotate(90)
        canvas.setFont(font, 6.5)
        canvas.drawCentredString(0, -1.2 * mm, text)
        canvas.restoreState()

    # --- Полоса «Согласовано» (левая зона, ячейки 5…20 мм, y 5…85). ---
    rect(5, 5, 20, RVI_STRIP_TOP_MM)                 # контур полосы
    canvas.line(10 * mm, 5 * mm, 10 * mm, 85 * mm)   # «Согласовано» |
    canvas.line(15 * mm, 5 * mm, 15 * mm, 85 * mm)   # «Н. контр.»   |
    # Границы строк только в колонке номеров граф 13–16.
    canvas.line(15 * mm, 35 * mm, 20 * mm, 35 * mm)  # (13) сверху
    canvas.line(15 * mm, 55 * mm, 20 * mm, 55 * mm)  # (14) сверху
    canvas.line(15 * mm, 75 * mm, 20 * mm, 75 * mm)  # (15) сверху
    rotated_text(7.5, 45, 'Согласовано')
    rotated_text(12.5, 45, 'Н. контр.')
    center_text(17.5, 79, '(16)')
    center_text(17.5, 64, '(15)')
    center_text(17.5, 44, '(14)')
    center_text(17.5, 19, '(13)')

    # --- Подписная таблица (20…85 мм, 4 строки по 5 мм: 15…35). ---
    rect(20, 15, 85, RVI_BOTTOM_BLOCK_TOP_MM)
    canvas.line(40 * mm, 15 * mm, 40 * mm, 35 * mm)
    canvas.line(60 * mm, 15 * mm, 60 * mm, 35 * mm)
    canvas.line(75 * mm, 15 * mm, 75 * mm, 35 * mm)
    canvas.line(20 * mm, 20 * mm, 85 * mm, 20 * mm)
    canvas.line(20 * mm, 25 * mm, 85 * mm, 25 * mm)
    canvas.line(20 * mm, 30 * mm, 85 * mm, 30 * mm)
    left_text(21, 31.6, 'Изм. внес')
    left_text(21, 26.6, 'Составил')
    left_text(21, 21.6, 'ГИП')
    left_text(21, 16.6, 'Утв.')
    center_text(50, 16.9, '(9)')
    center_text(67.5, 16.9, '(10)')
    center_text(80, 16.9, '(11)')

    # --- Поле (12): 85…180 мм, y 5…35 мм (высота подписной таблицы). ---
    rect(85, 5, 180, RVI_BOTTOM_BLOCK_TOP_MM)
    center_text(132.5, 19, '(12)')

    # --- «Лист»/«Листов» (17/18): 180…205 мм. ---
    rect(180, 5, 205, RVI_BOTTOM_BLOCK_TOP_MM)
    canvas.line(190 * mm, 5 * mm, 190 * mm, 35 * mm)
    canvas.line(180 * mm, 15 * mm, 205 * mm, 15 * mm)
    canvas.line(180 * mm, 25 * mm, 205 * mm, 25 * mm)
    center_text(185, 29.5, 'Лист', 6)
    center_text(197.5, 29.5, 'Листов', 6)
    center_text(185, 19, '(17)')
    center_text(197.5, 19, '(18)')
    canvas.restoreState()


def _draw_rvi_bottom_values(canvas, font, doc, data: dict,
                           total_pages: int) -> None:
    """Значения нижнего блока: расшифровки подписей (10), даты (11),
    «Лист»/«Листов» (17/18). Графа (9) остаётся пустой — подпись от руки."""
    from reportlab.lib.units import mm

    _draw_rvi_bottom_block(canvas, font, total_pages)

    def name_initials(x_center, y_baseline, user):
        canvas.setFont(font, 6)
        canvas.drawCentredString(
            x_center * mm, y_baseline * mm, _short_name(user),
        )

    def date_value(x_center, y_baseline, value):
        canvas.setFont(font, 5.5)
        canvas.drawCentredString(
            x_center * mm, y_baseline * mm, _date_short(value),
        )

    # «Составил»: ФИО автора + дата создания (графы 10/11).
    name_initials(67.5, 28.8, data.get('author'))
    date_value(80, 28.8, data.get('created_at'))
    # «ГИП»: ФИО ГИП + дата утверждения.
    name_initials(67.5, 23.8, data.get('gip'))
    date_value(80, 23.8, data.get('approved_at'))
    # «Утв.»: ФИО утвердившего + дата (над номерами граф).
    name_initials(67.5, 18.8, data.get('approved_by'))
    date_value(80, 18.8, data.get('approved_at'))
    # «Лист» (17) — со второго листа, «Листов» (18) — всегда.
    canvas.setFont(font, 6.5)
    sheet = str(doc.page) if doc.page > 1 else '—'
    canvas.drawCentredString(185 * mm, 8.8 * mm, sheet)
    canvas.drawCentredString(197.5 * mm, 8.8 * mm, str(total_pages))


def build_change_permission_pdf(data: dict) -> BytesIO:
    """PDF формы 9 (первый лист) и 9а (последующие), книжная A4.

    Компоновка по оригиналу прил. K: шапка (графы 1–3) над таблицей
    данных, левая зона 20 мм с полосой «Согласовано», нижний блок
    на канве (подписи 9–11, поле 12, «Лист»/«Листов» 17/18).
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Table,
        TableStyle,
    )

    font, font_bold = _pdf_fonts()
    pages = build_change_permission_pages(data)
    total_pages = len(pages)
    permission = data['permission']

    styles = {
        'caption': ParagraphStyle(
            'rvi-caption', fontName=font, fontSize=8, leading=9.5,
            alignment=TA_LEFT,
        ),
        'label': ParagraphStyle(
            'rvi-label', fontName=font, fontSize=7, leading=8,
            alignment=TA_CENTER,
        ),
        'head': ParagraphStyle(
            'rvi-head', fontName=font, fontSize=7, leading=8,
            alignment=TA_CENTER,
        ),
        'cell': ParagraphStyle(
            'rvi-cell', fontName=font, fontSize=7, leading=8.4,
            alignment=TA_CENTER,
        ),
        'content': ParagraphStyle(
            'rvi-content', fontName=font, fontSize=7, leading=8.6,
            alignment=TA_LEFT,
        ),
    }

    def graph_cell(value, number, center=False):
        """Значение графы с мелким номером графы под ним (как в оригинале)."""
        style = styles['cell'] if center else styles['content']
        return Paragraph(
            f'{_escape(value)}<br/><font size="5">({number})</font>',
            style,
        )

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=RVI_LEFT_ZONE_MM * mm,
        rightMargin=RVI_RIGHT_MARGIN_MM * mm,
        topMargin=RVI_TOP_MARGIN_MM * mm,
        bottomMargin=RVI_BOTTOM_BLOCK_TOP_MM * mm,
        title=f'Разрешение на внесение изменений {data["code"]}',
        author='СОД',
    )

    def draw_bottom(canv, current_doc):
        _draw_rvi_bottom_values(canv, font, current_doc, data, total_pages)

    story = []
    for page_index, rows in enumerate(pages):
        form_no = '9' if page_index == 0 else '9а'
        caption = (
            f'Форма {form_no} — Разрешение на внесение изменений'
            if page_index == 0
            else f'Форма {form_no} — Разрешение на внесение изменений '
                 '(последующие листы)'
        )
        story.append(Paragraph(caption, styles['caption']))

        # Шапка (графы 1–3): «Разрешение» 30 | «Обозначение» 35 | поле 120.
        header_data = [
            [
                Paragraph('Разрешение', styles['label']),
                Paragraph('Обозначение', styles['label']),
                graph_cell(data['designations'], 2),
            ],
            [
                graph_cell(data['code'], 1, center=True),
                Paragraph('Наименование объекта строительства',
                          styles['label']),
                graph_cell(data['project_name'], 3),
            ],
        ]
        header_table = Table(
            header_data,
            colWidths=[w * mm for w in RVI_HEADER_WIDTHS_MM],
            rowHeights=[h * mm for h in RVI_HEADER_ROW_HEIGHTS_MM],
        )
        header_table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1.2 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1.2 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 0.8 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0.8 * mm),
        ]))
        story.append(header_table)

        # Таблица данных (графы 4–8): наименования + номера граф + строки.
        table_data = [[
            Paragraph('Изм.', styles['head']),
            Paragraph('Лист', styles['head']),
            Paragraph('Содержание изменения', styles['head']),
            Paragraph('Код', styles['head']),
            Paragraph('Примечание', styles['head']),
        ]]
        table_data.append(['(4)', '(5)', '(6)', '(7)', '(8)'])
        for row in rows:
            content = (
                f'<u>{_escape(row["document_code"])}</u><br/>'
                f'{_escape(row["content"])}'
            )
            table_data.append([
                Paragraph(str(row['change_number']), styles['cell']),
                Paragraph(_escape(row['sheets']), styles['cell']),
                Paragraph(content, styles['content']),
                Paragraph(_escape(row['reason_code']), styles['cell']),
                Paragraph(_escape(row['note']), styles['cell']),
            ])
        table = Table(
            table_data,
            colWidths=[w * mm for w in RVI_DATA_WIDTHS_MM],
            rowHeights=[10 * mm, 5 * mm] + [None] * len(rows),
            repeatRows=2,
        )
        table.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 0.5, colors.black),
            # Вертикали между колонками на всех строках.
            ('LINEBEFORE', (1, 0), (-1, -1), 0.5, colors.black),
            # Низ строки наименований; номерная строка снизу открыта.
            ('LINEBELOW', (0, 0), (-1, 0), 0.5, colors.black),
            # Разделители между строками данных.
            ('LINEBELOW', (0, 2), (-1, -2), 0.5, colors.black),
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTSIZE', (0, 0), (-1, 0), 7),
            ('FONTNAME', (0, 1), (-1, 1), font),
            ('FONTSIZE', (0, 1), (-1, 1), 5.5),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1.2 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1.2 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 0.8 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0.8 * mm),
        ]))
        story.append(table)

        if page_index < len(pages) - 1:
            story.append(PageBreak())

    doc.build(story, onFirstPage=draw_bottom, onLaterPages=draw_bottom)
    buffer.seek(0)
    return buffer


def build_document_change_table_pdf(document, rows) -> BytesIO:
    """PDF формы 10 (таблица регистрации изменений, приложение М)."""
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
        table_data.append([
            Paragraph('—', styles['cell']) for _ in headers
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
    doc.build([
        Paragraph('Таблица регистрации изменений', styles['title']),
        Paragraph(
            f'{document.project.code} · {document.code} — {document.name}',
            styles['subtitle'],
        ),
        Spacer(1, 3 * mm),
        table,
    ])
    buffer.seek(0)
    return buffer
