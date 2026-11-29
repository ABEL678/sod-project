"""Печатные формы РВИ (9/9а) и таблицы регистрации изменений (форма 10).

HTML-версии форм живут в шаблонах ``change_permission_print.html`` и
``document_change_table.html``; этот модуль даёт общую разбивку на
страницы и PDF-выгрузку через reportlab — библиотеку, уже принятую в
проекте для печатных форм (см. PDF «Матрицы заданий»).

Компоновка — по оригиналу прил. K ГОСТ Р 21.101-2026 (стр. 48–49, формы
9/9а): общая рамка листа (поля слева 20 мм, сверху/справа/снизу 5 мм),
форма шириной 185 мм (x 20…205). Шапка прилегает к верхней стороне
рамки: графы 1–3 — 2 строки: «Разрешение» 30 мм / «Обозначение» 35 мм /
поле 120 мм, ниже обозначение разрешения / «Наименование объекта
строительства» / поле; строки 10 и 20 мм, строка наименований граф
15 мм. Таблица данных — графы 4–8: Изм. 15, Лист 15, Содержание
изменения 100, Код 15, Примечание 40 мм; зона данных открыта —
вертикали граф спускаются до верха нижнего блока (y 25 мм), а на
последующих листах — до верхней линии полосы «Лист» (y 15 мм).
Первый лист —
форма 9: нижний блок прилегает к нижней стороне рамки (y 5…25 мм,
4 строки подписей по 5 мм — по стр. 48 прил. K штамп стоит на нижней
полосе рамки; полоса «Согласовано/Н. контр.» x 5…20, y 5…90, строки
5/30/20/20/10 мм; подписная таблица: ярлык 20 мм, ФИО 20 мм, пустая
графа подписи 15 мм, дата 10 мм; графа 12 95×20 мм — наименование
проектной организации, «Лист» 10 мм + «Листов» 15 мм — заголовок и
значения по 10 мм).
Последующие листы — форма 9а: нижняя полоса «Лист»/номер — поле
165 мм + «Лист» 10 мм + номер листа 10 мм, высота 10 мм (y 5…15),
прилегает к нижней стороне рамки; создаётся, когда содержание не
помещается на первом листе. Номер листа (графа 17) не заполняется,
когда разрешение одностраничное. Надписи «Согласовано»/«Н. контр.» —
вертикально в своих ячейках строки 30 мм, прижаты к её нижней грани
(отступ 3.5 мм, как в оригинале). Номера граф «(N)» в оригинале —
маркировка образца и
на рабочей форме не печатаются. Основная надпись по форме 3 (слева,
185 мм) — задача W7, место под неё оставлено.
Форма 10 (приложение M) — тоже книжная: ширина таблицы пересчитана
от альбомной суммы 257 мм с коэффициентом 0,686.
"""

from io import BytesIO


# Ширины шапки (графы 1–3), мм: «Разрешение» = 15+15 колонок таблицы.
RVI_HEADER_WIDTHS_MM = (30, 35, 120)

# Ширины колонок таблицы данных (графы 4–8), мм — по нижней размерной
# линии оригинала прил. K.
RVI_DATA_WIDTHS_MM = (15, 15, 100, 15, 40)

# Нижний блок формы 9, мм: полоса «Согласовано» 3 колонки по 5,
# ярлык 20, ФИО 20, подпись 15, дата 10, поле 95,
# «Лист» 10, «Листов» 15 (от x = 5 до 205).
RVI_BOTTOM_WIDTHS_MM = (5, 5, 5, 20, 20, 15, 10, 95, 10, 15)

# Геометрия листа, мм: общая рамка листа — поля слева 20,
# сверху/справа/снизу 5 мм.
RVI_SHEET_W_MM = 210
RVI_SHEET_H_MM = 297
RVI_LEFT_ZONE_MM = 20      # левая зона листа (основная надпись — W7)
RVI_RIGHT_MARGIN_MM = 5
RVI_TOP_MARGIN_MM = 5
RVI_FRAME_LEFT_MM = RVI_LEFT_ZONE_MM                          # 20
RVI_FRAME_RIGHT_MM = RVI_SHEET_W_MM - RVI_RIGHT_MARGIN_MM     # 205
RVI_FRAME_BOTTOM_MM = RVI_RIGHT_MARGIN_MM                     # 5
RVI_FRAME_TOP_MM = RVI_SHEET_H_MM - RVI_TOP_MARGIN_MM         # 292

# Шапка над таблицей данных: прилегает к верхней стороне рамки,
# строки 10 и 20 мм, строка наименований граф 15 мм (по размерным
# линиям оригинала 10/20/15 от верхней стороны рамки).
RVI_HEADER_ROW_HEIGHTS_MM = (10, 20)
RVI_LABELS_ROW_MM = 15
RVI_HEADER_BLOCK_MM = (
    sum(RVI_HEADER_ROW_HEIGHTS_MM) + RVI_LABELS_ROW_MM
)  # 45

# Открытая зона данных: от низа строки наименований граф до верха
# нижнего блока (форма 9) или до нижней стороны рамки (форма 9а).
RVI_ZONE_TOP_MM = RVI_FRAME_TOP_MM - RVI_HEADER_BLOCK_MM       # 247
RVI_BOTTOM_BLOCK_TOP_MM = 25     # верх ячеек нижнего блока (y 5…25)
RVI_BOTTOM_BLOCK_BOTTOM_MM = 5   # низ ячеек нижнего блока (полоса рамки)
RVI_STRIP_TOP_MM = 90            # верх полосы «Согласовано» (5+30+20+20+10)
RVI_ZONE_BOTTOM_9_MM = RVI_BOTTOM_BLOCK_TOP_MM
RVI_ZONE_BOTTOM_9A_MM = 15      # верх полосы «Лист» формы 9а (y 5…15)

# Вместимость зоны данных страницы, мм (запас 6 мм на оценку строки).
# W7: на первом листе HTML-версии нижний штамп поднят на y 20…40 мм —
# под ним полоса y 5…20 мм занята основной надписью по форме 3. Поэтому
# из вместимости вычитается ещё 15 мм; PDF-версия остаётся с прежней
# геометрией штампа (y 5…25), для неё это лишь небольшой запас.
RVI_FORM3_HEIGHT_MM = 15
RVI_FIRST_PAGE_CAPACITY_MM = (
    RVI_ZONE_TOP_MM - RVI_ZONE_BOTTOM_9_MM - 6 - RVI_FORM3_HEIGHT_MM
)
RVI_NEXT_PAGE_CAPACITY_MM = RVI_ZONE_TOP_MM - RVI_ZONE_BOTTOM_9A_MM - 6


def _content_lines(text: str) -> int:
    """Оценка числа строк содержания при ширине графы 6 (100 мм)."""
    lines = 0
    for part in (text or '').splitlines() or ['']:
        lines += max(1, (len(part) + 79) // 80)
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
    """Нижний блок формы 9 на канве: полоса «Согласовано»/«Н. контр.»,
    штамп y 5…25 мм (прилегает к нижней стороне рамки, по стр. 48
    прил. K резерва под ним нет) — подписная таблица 4×5 мм (ярлык
    20 мм, ФИО 20 мм, пустая графа подписи 15 мм, дата 10 мм), графа 12
    (наименование проектной организации) 95×20 мм, «Лист»/«Листов».
    Полоса «Согласовано»: x 5…20 мм, y 5…90 мм, строки (снизу вверх)
    5/30/20/20/10 мм, линии строк — через всю ширину полосы; надписи
    «Согласовано»/«Н. контр.» — вертикально, в зоне строк подписей.
    Размеры в мм от низа листа — по оригиналу прил. K
    ГОСТ Р 21.101-2026. Номера граф — маркировка образца ГОСТ и на
    рабочей форме не печатаются."""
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

    def rotated_text(x_center, y_bottom, text):
        """Вертикальная надпись в своей ячейке полосы: снизу вверх,
        низ текста на y_bottom мм (как в оригинале — надписи прижаты
        к нижней грани строки 30 мм и не пересекают линии строк)."""
        canvas.saveState()
        canvas.translate(x_center * mm, y_bottom * mm)
        canvas.rotate(90)
        canvas.setFont(font, 6.5)
        width = canvas.stringWidth(text, font, 6.5)
        canvas.drawCentredString(width / 2, -1.2 * mm, text)
        canvas.restoreState()

    # --- Полоса «Согласовано» (левое поле, x 5…20, y 5…90): строки
    # снизу вверх 5/30/20/20/10 мм, линии — через всю ширину полосы;
    # правая грань — сторона рамки листа (не дублируется). ---
    rect(5, 5, 20, RVI_STRIP_TOP_MM)                 # контур полосы
    canvas.line(10 * mm, 5 * mm, 10 * mm, RVI_STRIP_TOP_MM * mm)
    canvas.line(15 * mm, 5 * mm, 15 * mm, RVI_STRIP_TOP_MM * mm)
    for y_mm in (10, 40, 60, 80):                    # границы строк
        canvas.line(5 * mm, y_mm * mm, 20 * mm, y_mm * mm)
    # Надписи — в своих ячейках строки 30 мм (y 10…40): колонка 1
    # (x 5…10) — «Согласовано», колонка 2 (x 10…15) — «Н. контр.»;
    # низ обеих надписей на y 13.5 мм (отступ 3.5 мм от нижней грани
    # строки) — целиком внутри ячеек, линии строк не пересекают.
    rotated_text(7.5, 13.5, 'Согласовано')
    rotated_text(12.5, 13.5, 'Н. контр.')

    # --- Подписная таблица (x 20…85 мм, 4 строки по 5 мм: y 5…25,
    # прилегает к нижней стороне рамки): ярлык 20 | ФИО 20 |
    # подпись (пусто) 15 | дата 10. ---
    rect(20, RVI_BOTTOM_BLOCK_BOTTOM_MM, 85, RVI_BOTTOM_BLOCK_TOP_MM)
    canvas.line(40 * mm, 5 * mm, 40 * mm, 25 * mm)
    canvas.line(60 * mm, 5 * mm, 60 * mm, 25 * mm)
    canvas.line(75 * mm, 5 * mm, 75 * mm, 25 * mm)
    canvas.line(20 * mm, 10 * mm, 85 * mm, 10 * mm)
    canvas.line(20 * mm, 15 * mm, 85 * mm, 15 * mm)
    canvas.line(20 * mm, 20 * mm, 85 * mm, 20 * mm)
    left_text(21, 21.5, 'Изм. внес')
    left_text(21, 16.5, 'Составил')
    left_text(21, 11.5, 'ГИП')
    left_text(21, 6.5, 'Утв.')

    # --- Графа 12: наименование организации, 85…180 мм, y 5…25.
    # Нижняя грань — сторона рамки, рисуем только верх и боковые. ---
    canvas.line(85 * mm, 25 * mm, 180 * mm, 25 * mm)
    canvas.line(180 * mm, 5 * mm, 180 * mm, 25 * mm)

    # --- «Лист»/«Листов»: 180…205 мм, y 5…25 (заголовок + значения).
    # Нижняя грань — сторона рамки. ---
    canvas.line(190 * mm, 5 * mm, 190 * mm, 25 * mm)
    canvas.line(180 * mm, 15 * mm, 205 * mm, 15 * mm)
    center_text(185, 19, 'Лист', 6)
    center_text(197.5, 19, 'Листов', 6)
    canvas.restoreState()


def _draw_rvi_bottom_values(canvas, font, doc, data: dict,
                           total_pages: int) -> None:
    """Значения нижнего блока формы 9: графа 12 (организация),
    расшифровки подписей и даты по строкам «Изм. внес»/«Составил»/
    «ГИП»/«Утв.» (штамп y 5…25 мм, прилегает к нижней стороне рамки),
    номер листа и число листов. Графа подписи остаётся
    пустой — подпись от руки. Номер листа (графа 17) не заполняется,
    когда разрешение одностраничное."""
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph

    _draw_rvi_bottom_block(canvas, font, total_pages)

    # Графа 12: наименование проектной организации (и подразделения).
    organization = str(data.get('organization') or '').strip()
    if organization:
        style = ParagraphStyle(
            'rvi-org', fontName=font, fontSize=6.5, leading=7.8,
            alignment=TA_LEFT,
        )
        paragraph = Paragraph(_escape(organization), style)
        _, height = paragraph.wrap(91 * mm, 18 * mm)
        paragraph.drawOn(
            canvas,
            86.5 * mm,
            (RVI_BOTTOM_BLOCK_BOTTOM_MM + (20 - height) / 2) * mm,
        )

    def name_initials(x_center, y_baseline, user):
        # Графа 10 «ФИО» (20 мм, левее графы подписи) — «Фамилия И. О.».
        canvas.setFont(font, 5)
        canvas.drawCentredString(
            x_center * mm, y_baseline * mm, _short_name(user),
        )

    def date_value(x_center, y_baseline, value):
        canvas.setFont(font, 5.5)
        canvas.drawCentredString(
            x_center * mm, y_baseline * mm, _date_short(value),
        )

    # «Изм. внес»: ФИО автора + дата создания (графы 9–11).
    name_initials(50, 21.8, data.get('author'))
    date_value(80, 21.7, data.get('created_at'))
    # «Составил»: ФИО автора + дата создания (графы 10/11).
    name_initials(50, 16.8, data.get('author'))
    date_value(80, 16.7, data.get('created_at'))
    # «ГИП»: ФИО ГИП + дата утверждения.
    name_initials(50, 11.8, data.get('gip'))
    date_value(80, 11.7, data.get('approved_at'))
    # «Утв.»: ФИО утвердившего + дата.
    name_initials(50, 6.8, data.get('approved_by'))
    date_value(80, 6.7, data.get('approved_at'))
    # «Лист» — номер листа разрешения (пусто на одностраничном),
    # «Листов» — всегда (графы 17/18).
    canvas.setFont(font, 6.5)
    if total_pages > 1:
        canvas.drawCentredString(185 * mm, 8.8 * mm, '1')
    canvas.drawCentredString(197.5 * mm, 8.8 * mm, str(total_pages))


def _draw_rvi_frame(canvas) -> None:
    """Общая рамка листа: прямоугольник с полями 20 мм слева и 5 мм
    сверху/справа/снизу (ГОСТ Р 21.101-2026, прил. K)."""
    from reportlab.lib.units import mm

    canvas.saveState()
    canvas.setLineWidth(0.5)
    canvas.rect(
        RVI_FRAME_LEFT_MM * mm,
        RVI_FRAME_BOTTOM_MM * mm,
        (RVI_FRAME_RIGHT_MM - RVI_FRAME_LEFT_MM) * mm,
        (RVI_FRAME_TOP_MM - RVI_FRAME_BOTTOM_MM) * mm,
        stroke=1, fill=0,
    )
    canvas.restoreState()


def _draw_rvi_zone_lines(canvas, bottom_y_mm: float) -> None:
    """Вертикали граф в открытой зоне данных: линии колонок «Изм.»,
    «Лист», «Код» и «Примечание» продолжаются вниз до верха нижнего
    блока (форма 9) или полосы «Лист» (форма 9а) — по оригиналу прил. K."""
    from reportlab.lib.units import mm

    canvas.saveState()
    canvas.setLineWidth(0.5)
    for x_mm in (35, 50, 150, 165):
        canvas.line(
            x_mm * mm, bottom_y_mm * mm,
            x_mm * mm, RVI_ZONE_TOP_MM * mm,
        )
    canvas.restoreState()


def _draw_rvi_strip_9a(canvas, font, doc) -> None:
    """Полоса «Лист» формы 9а: x 20…205 мм, y 5…15 мм — поле 165 мм,
    ячейка «Лист» 10 мм и ячейка номера листа 10 мм (заполняется со
    второго листа). Прилегает к нижней стороне рамки: нижняя, левая и
    правая грани — стороны рамки листа; верхняя линия — стык с зоной
    данных, на ней заканчиваются вертикали граф."""
    from reportlab.lib.units import mm

    canvas.saveState()
    canvas.setLineWidth(0.5)
    canvas.line(20 * mm, 15 * mm, 205 * mm, 15 * mm)   # верх полосы
    canvas.line(185 * mm, 5 * mm, 185 * mm, 15 * mm)   # поле | «Лист»
    canvas.line(195 * mm, 5 * mm, 195 * mm, 15 * mm)   # «Лист» | номер
    canvas.setFont(font, 6)
    canvas.drawCentredString(190 * mm, 8.6 * mm, 'Лист')
    canvas.setFont(font, 6.5)
    canvas.drawCentredString(200 * mm, 8.8 * mm, str(doc.page))
    canvas.restoreState()


def build_change_permission_pdf(data: dict) -> BytesIO:
    """PDF формы 9 (первый лист) и 9а (последующие), книжная A4.

    Компоновка по оригиналу прил. K: общая рамка листа (поля 20/5 мм),
    шапка (графы 1–3) с отступом 5 мм от верхней стороны рамки, открытая
    зона данных с вертикалями граф до нижнего блока. Первый лист —
    форма 9 с нижним блоком (полоса «Согласовано», подписи, графа 12,
    «Лист»/«Листов»), последующие — форма 9а с полосой «Лист»;
    9а создаётся только если строки не поместились на первом листе.
    Основная надпись по форме 3 — задача W7, слева оставлено место.
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        BaseDocTemplate,
        Frame,
        NextPageTemplate,
        PageBreak,
        PageTemplate,
        Paragraph,
        Table,
        TableStyle,
    )

    font, font_bold = _pdf_fonts()
    pages = build_change_permission_pages(data)
    total_pages = len(pages)

    styles = {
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

    def value_cell(value, center=False):
        """Значение графы без номера — номера «(N)» на форме не печатают."""
        style = styles['cell'] if center else styles['content']
        return Paragraph(_escape(value), style)

    def draw_first(canv, current_doc):
        _draw_rvi_frame(canv)
        _draw_rvi_zone_lines(canv, RVI_ZONE_BOTTOM_9_MM)
        _draw_rvi_bottom_values(canv, font, current_doc, data, total_pages)

    def draw_later(canv, current_doc):
        _draw_rvi_frame(canv)
        _draw_rvi_zone_lines(canv, RVI_ZONE_BOTTOM_9A_MM)
        _draw_rvi_strip_9a(canv, font, current_doc)

    frame_width = (RVI_FRAME_RIGHT_MM - RVI_FRAME_LEFT_MM) * mm
    frame_first = Frame(
        RVI_FRAME_LEFT_MM * mm, RVI_ZONE_BOTTOM_9_MM * mm,
        frame_width, (RVI_FRAME_TOP_MM - RVI_ZONE_BOTTOM_9_MM) * mm,
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
    )
    frame_later = Frame(
        RVI_FRAME_LEFT_MM * mm, RVI_ZONE_BOTTOM_9A_MM * mm,
        frame_width, (RVI_FRAME_TOP_MM - RVI_ZONE_BOTTOM_9A_MM) * mm,
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
    )

    buffer = BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        title=f'Разрешение на внесение изменений {data["code"]}',
        author='СОД',
    )
    doc.addPageTemplates([
        PageTemplate(id='Form9', frames=[frame_first], onPage=draw_first),
        PageTemplate(id='Form9a', frames=[frame_later], onPage=draw_later),
    ])

    story = []
    for page_index, rows in enumerate(pages):
        if page_index:
            story.append(NextPageTemplate('Form9a'))
            story.append(PageBreak())

        # Шапка (графы 1–3): «Разрешение» 30 | «Обозначение» 35 | поле 120.
        # Прилегает к верхней стороне рамки — без отступа.
        header_data = [
            [
                Paragraph('Разрешение', styles['label']),
                Paragraph('Обозначение', styles['label']),
                value_cell(data['designations']),
            ],
            [
                value_cell(data['code'], center=True),
                Paragraph('Наименование объекта строительства',
                          styles['label']),
                value_cell(data['project_name']),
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

        # Таблица данных (графы 4–8): строка наименований 15 мм + строки;
        # левая/правая границы — общая рамка листа, зона данных открыта.
        table_data = [[
            Paragraph('Изм.', styles['head']),
            Paragraph('Лист', styles['head']),
            Paragraph('Содержание изменения', styles['head']),
            Paragraph('Код', styles['head']),
            Paragraph('Примечание', styles['head']),
        ]]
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
            rowHeights=[RVI_LABELS_ROW_MM * mm] + [None] * len(rows),
            repeatRows=1,
        )
        table_style = [
            # Вертикали между колонками на всех строках.
            ('LINEBEFORE', (1, 0), (-1, -1), 0.5, colors.black),
            # Низ строки наименований; зона данных снизу открыта.
            ('LINEBELOW', (0, 0), (-1, 0), 0.5, colors.black),
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('FONTSIZE', (0, 0), (-1, 0), 7),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
            ('VALIGN', (0, 1), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 1.2 * mm),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1.2 * mm),
            ('TOPPADDING', (0, 0), (-1, -1), 0.8 * mm),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0.8 * mm),
        ]
        if len(rows) > 1:
            # Разделители между строками данных (последняя строка снизу
            # открыта — по оригиналу зона не закрывается).
            table_style.append(
                ('LINEBELOW', (0, 1), (-1, -2), 0.5, colors.black),
            )
        table.setStyle(TableStyle(table_style))
        story.append(table)

    doc.build(story)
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
