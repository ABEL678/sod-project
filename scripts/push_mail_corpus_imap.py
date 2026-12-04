#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Заливка тестового почтового корпуса P-2 в тестовый ящик по IMAP.

Корпус: 1000 писем строительной проектной тематики на русском языке,
часть с небольшими вложениями (pdf/xlsx/docx), ровно один намеренный
дубль Message-ID (два письма с одинаковым Message-ID) и одно письмо
с вложением ~26 МБ.

Свойства:
  * параметры подключения (хост, порт, логин, пароль) берутся только
    из переменных окружения, файла --env-file или аргументов CLI;
    в коде значений нет, в логи пароль/логин не попадают;
  * заливка идемпотентна: перед APPEND выполняется IMAP SEARCH по
    заголовку Message-ID, повторный запуск не создаёт дублей;
  * при обрыве соединения — переподключение и продолжение с того же
    письма (повторная проверка Message-ID);
  * служебные письма в ящике не удаляются и не изменяются.

Режимы:
  * обычный запуск  — заливка корпуса и самопроверка;
  * --dry-run       — только генерация и MIME-валидация, без сети;
  * --check-only    — только самопроверка по IMAP;
  * --indices/-    — выборочная заливка писем по номерам (смоук);
  * --limit N       — первые N писем корпуса.

Пример запуска (из корня worktree):
  .venv\\Scripts\\python.exe scripts\\push_mail_corpus_imap.py ^
    --env-file C:\\Users\\ABEL\\PycharmProjects\\sod-project-new\\.env ^
    --log-file logs\\mail_corpus_upload.log
"""

from __future__ import annotations

import argparse
import base64
import email
import email.header
import email.policy
import imaplib
import io
import json
import logging
import os
import random
import re
import socket
import ssl
import sys
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from html import escape as html_escape
from pathlib import Path

try:  # вложения pdf/xlsx/docx
    from openpyxl import Workbook as _XlsxWorkbook
    from docx import Document as _DocxDocument
    from reportlab.lib.pagesizes import A4 as _A4
    from reportlab.pdfbase import pdfmetrics as _pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont as _TTFont
    from reportlab.pdfgen import canvas as _pdfcanvas
    _ATTACHMENTS_AVAILABLE = True
except Exception:  # pragma: no cover - защита от неполного окружения
    _ATTACHMENTS_AVAILABLE = False

LOG = logging.getLogger("mail_corpus")

# ---------------------------------------------------------------------------
# Параметры корпуса
# ---------------------------------------------------------------------------

CORPUS_TAG = "sod-p2-corpus"
CORPUS_DOMAIN = "corpus.sod.test"
TOTAL_MESSAGES = 1000
RANDOM_SEED = 20261203
DUP_FIRST_INDEX = 250
DUP_SECOND_INDEX = 251
BIG_INDEX = 500
BIG_ATTACHMENT_TARGET = 26 * 1024 * 1024  # ~26 МБ
DAYS_BACK = 60
MOSCOW_TZ = timezone(timedelta(hours=3))
SMALL_ATTACHMENT_RATE = 0.24

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# ---------------------------------------------------------------------------
# Вымышленные отправители и объекты (только зарезервированные домены .example)
# ---------------------------------------------------------------------------

SENDERS = [
    ("Смирнов Алексей Викторович", "a.smirnov@sgp.example", "ООО «СтройГеоПроект»", "главный инженер проекта"),
    ("Кузнецова Ирина Павловна", "i.kuznetsova@genproekt.example", "АО «Генпроект-Столица»", "руководитель отдела АР"),
    ("Волков Дмитрий Сергеевич", "d.volkov@asm.example", "ООО «АльфаСтройМонтаж»", "начальник участка"),
    ("Никитина Ольга Андреевна", "o.nikitina@psu.example", "ООО «ПроектСервис-Юг»", "инженер-сметчик"),
    ("Морозов Павел Игоревич", "p.morozov@geofund.example", "ООО «ГеоФундамент»", "технический директор"),
    ("Соколова Мария Дмитриевна", "m.sokolova@tvs.example", "ООО «ТеплоВентСистемы»", "ведущий инженер ОВ"),
    ("Лебедев Антон Николаевич", "a.lebedev@sn-m.example", "ООО «СтройНадзор-М»", "инженер строительного контроля"),
    ("Фёдорова Елена Викторовна", "e.fedorova@betontech.example", "ООО «БетонТех»", "менеджер проектов"),
    ("Захаров Илья Олегович", "i.zakharov@arh7.example", "ООО «АРХ-Студия 7»", "архитектор"),
    ("Романова Светлана Юрьевна", "s.romanova@devres.example", "ООО «Девелопмент-Ресурс»", "руководитель службы заказчика"),
    ("Григорьев Максим Валерьевич", "m.grigoriev@gpz.example", "ООО «ГПЗ-Монтаж»", "главный технолог"),
    ("Белова Наталья Сергеевна", "n.belova@ips.example", "ООО «ИнжПроектСвязь»", "инженер ЭОМ"),
    ("Титов Артём Павлович", "a.titov@metallkonstrukcii.example", "ООО «МеталлКонструкции»", "конструктор КМ"),
    ("Орлова Дарья Михайловна", "d.orlova@vodokanal.example", "ООО «ВодоканалПроект»", "инженер ВК"),
    ("Ершов Кирилл Андреевич", "k.ershchov@stroyekspert.example", "ООО «СтройЭксперт»", "эксперт по ПСД"),
    ("Панова Виктория Львовна", "v.panova@ok-organizaciya.example", "ООО «ОК-Организация»", "руководитель отдела ИД"),
    ("Максимов Сергей Юрьевич", "s.maksimov@zemproyekt.example", "ООО «ЗемПроект»", "геодезист"),
    ("Андреева Юлия Валерьевна", "y.andreeva@liftmontazh.example", "ООО «ЛифтМонтаж»", "инженер по оборудованию"),
]

RECIPIENTS = [
    ("Проектный офис", "office@genproekt.example"),
    ("Приёмка проектной документации", "priemka@genproekt.example"),
    ("Отдел сопровождения строительства", "project@genproekt.example"),
]

PROJECTS = [
    ("ЖК «Северный парк»", "СП"),
    ("БЦ «Гранит»", "ГР"),
    ("Школа на 1 200 мест, мкр. Солнечный", "ШК"),
    ("Логистический комплекс «Восток»", "ЛК"),
    ("ЖК «Речной квартал»", "РК"),
    ("Реконструкция корпуса № 3", "К3"),
    ("Подземный паркинг, ул. Строителей, 14", "ПР"),
    ("Котельная микрорайона 7А", "КТ"),
    ("ФОК «Олимп»", "ФО"),
    ("Технопарк «Вектор»", "ТП"),
]

SUBJECT_TEMPLATES = [
    "Согласование планировок секции {n} — {project}",
    "Замечания к разделу КЖ, лист {n} ({project})",
    "Акт скрытых работ № {n} по устройству фундаментной плиты",
    "Пересчёт сметы по разделу {n}: запрос исходных данных",
    "Исполнительная документация по вентиляции, том {n}",
    "Ведомость объёмов работ по этапу {n} — прошу направить",
    "Протокол совещания по графику СМР от {date}",
    "Замена утеплителя в осях 7–12 ({project})",
    "Согласование колористики фасадов, вариант {n}",
    "Замечания экспертизы к разделу ОВ, пункт {n}",
    "Уточнение нагрузок на перекрытие этажа {n}",
    "RE: {project}: корректировка раздела АР после замечаний",
    "FW: Ведомость расхода стали по каркасу, {project}",
    "График поставки сборного железобетона на {date}",
    "Согласование прокладки наружных сетей ВК",
    "Расчёт инсоляции: результаты и замечания",
    "Прошу уточнить решение по узлу {n} в разделе КМ",
    "Акт освидетельствования геодезической разбивочной основы",
    "Замечания по качеству бетонирования захватки {n}",
    "Смета на устройство кровли: замена материала",
    "Письмо исх. № {n} о переносе сроков работ",
    "Совещание по ПСД: материалы к встрече {date}",
    "Сопроводительное письмо к комплекту ИД, том {n}",
    "Согласование замены светильников в разделе ЭОМ",
    "Замечания службы строительного контроля, {date}",
    "Запрос технических условий на подключение",
    "Обновлённый план-график проектирования, этап {n}",
    "Проверка ведомости объёмов по разделу ГП",
    "Ответ на замечания по разделу ПОС",
    "Комплект рабочей документации, выдача {n}",
]

DUP_SUBJECT = "Согласование замены утеплителя в осях 7–12 (повторное направление)"

BIG_SUBJECT = "Исполнительная документация, том 3 (архив) — {project}"

GREETINGS_MORNING = ["Доброе утро, коллеги!", "Здравствуйте!"]
GREETINGS_DAY = ["Добрый день, коллеги!", "Добрый день!", "Здравствуйте!", "Коллеги, добрый день."]
GREETINGS_EVENING = ["Добрый вечер, коллеги!", "Добрый вечер!"]

PARAGRAPHS = [
    "По объекту {project_q} направляю {doc_acc} для рассмотрения. Прошу проверить "
    "раздел {section} и дать замечания в срок до {deadline}.",
    "В приложении — комплект по разделу {section} в редакции от {date}. "
    "Изменения затронули узлы {n} и {n2}, прошу учесть их в смежных разделах.",
    "На совещании {date} обсуждали график работ по объекту {project_q}. Прошу подтвердить "
    "готовность фронта работ к {deadline} и направить уточнённый план на неделю.",
    "По результатам проверки {doc_gen} выявлены расхождения в ведомости объёмов. "
    "Прошу сверить позиции {n}–{n2} и вернуть скан с подписью.",
    "Направляю {doc_acc} по объекту {project_q}. Отдельно прошу обратить внимание "
    "на раздел {section}: там остались открытые вопросы по состоянию на {date}.",
    "Прошу согласовать замену материала в разделе {section} (позиция {n}). "
    "Технические характеристики приложены, стоимость не увеличивается.",
    "Срок выдачи документации по разделу {section} — {deadline}. Если нужна "
    "дополнительная информация, сообщите, подготовим в течение двух дней.",
    "Замечания строительного контроля от {date} отработаны частично: пункты "
    "{n} и {n2} приняты, по остальным нужны решения проектировщика.",
    "Прикладываю {doc_acc}. В текстовой части поправили ссылки на нормативы, "
    "графическая часть без изменений.",
    "Прошу включить в протокол ближайшего совещания вопрос по объекту {project_q}: "
    "перенос сроков поставки оборудования на {deadline}.",
    "По объекту {project_q} требуется уточнение задания на проектирование "
    "раздела {section}: текущие исходные данные неполные.",
    "Смета по разделу {section} пересчитана с учётом замечаний от {date}. "
    "Итоговая стоимость изменилась незначительно, детали направим по запросу.",
    "Направляю протокол разногласий по {doc_dat}. Предлагаю обсудить на связи "
    "в удобное время, вопрос касается только объёмов по захватке {n}.",
    "Исполнительная документация по объекту {project_q} сформирована в томе {n}. "
    "Прошу проверить комплектность и вернуть замечания до {deadline}.",
    "Прошу направить актуальную версию {doc_gen}: в нашей копии отсутствуют "
    "подписи по листам {n}–{n2}.",
]

SIGNATURES = [
    "С уважением,",
    "С уважением и надеждой на оперативный ответ,",
    "С уважением,",
]

WORK_NAMES = [
    "Устройство фундаментной плиты",
    "Монтаж каркаса из сборного железобетона",
    "Кладка наружных стен из газобетона",
    "Устройство монолитных перекрытий",
    "Монтаж металлоконструкций покрытия",
    "Устройство кровли из ПВХ-мембраны",
    "Монтаж системы вентиляции",
    "Прокладка наружных сетей водоснабжения",
    "Устройство полов по грунту",
    "Отделка фасадов витражными конструкциями",
    "Монтаж внутренних инженерных систем",
    "Благоустройство территории",
    "Устройство лифтовых шахт",
    "Армирование монолитных стен",
    "Гидроизоляция подземной части",
    "Монтаж трансформаторной подстанции",
    "Устройство свайного поля",
    "Отделочные работы в офисных помещениях",
    "Монтаж слаботочных систем",
    "Пусконаладка котельного оборудования",
]

UNITS = ("м2", "м3", "шт", "пог. м", "т")

SECTIONS = ("КЖ", "АР", "ОВ", "ВК", "ЭОМ", "ПОС", "ГП", "КМ", "ТХ", "СМР")


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def imap_internaldate(dt: datetime) -> str:
    """Дата в формате IMAP INTERNALDATE (используется для проверки/отчёта)."""
    offset = dt.utcoffset() or timedelta(0)
    seconds = int(offset.total_seconds())
    sign = "+" if seconds >= 0 else "-"
    seconds = abs(seconds)
    return (
        f"{dt.day:02d}-{_MONTHS[dt.month - 1]}-{dt.year:04d} "
        f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d} "
        f"{sign}{seconds // 3600:02d}{(seconds % 3600) // 60:02d}"
    )


def format_ru_date(dt: datetime) -> str:
    """Дата в отчёте: ДД.ММ.ГГГГ ЧЧ:ММ."""
    return dt.strftime("%d.%m.%Y %H:%M")


def mask_user(user: str) -> str:
    """Маскировка логина для логов (без самого адреса и домена)."""
    if not user:
        return "<empty>"
    return "***@" + user.rpartition("@")[2] if "@" in user else "***"


def parse_env_file(path: Path) -> dict[str, str]:
    """Простой парсер KEY=VALUE без сторонних библиотек."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SystemExit(f"Не удалось прочитать env-файл {path}: {exc}") from exc
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise SystemExit(f"Не удалось декодировать env-файл {path}")
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        result[key] = value
    return result


def first_non_empty(*values: str | None) -> str | None:
    for value in values:
        if value:
            return value
    return None


def pick(rng: random.Random, seq):
    return seq[rng.randrange(len(seq))]


def transliterate(text: str) -> str:
    """Fallback для PDF без TTF-шрифта: латиница вместо кириллицы."""
    table = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    out = []
    for ch in text:
        low = ch.lower()
        if low in table:
            repl = table[low]
            out.append(repl.upper() if ch.isupper() else repl)
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------------------
# Генерация вложений
# ---------------------------------------------------------------------------

_PDF_FONT: str | None = None


def pdf_font_name() -> str:
    global _PDF_FONT
    if _PDF_FONT is not None:
        return _PDF_FONT
    candidates = [
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path(r"C:\Windows\Fonts\DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    try:
        for path in candidates:
            if path.exists():
                _pdfmetrics.registerFont(_TTFont("SODSans", str(path)))
                _PDF_FONT = "SODSans"
                return _PDF_FONT
    except Exception:  # noqa: BLE001 - шрифт является необязательным украшением
        LOG.debug("Не удалось зарегистрировать TTF-шрифт для PDF", exc_info=True)
    _PDF_FONT = "Helvetica"
    return _PDF_FONT


def make_pdf(project: str, doc_no: str, date_str: str, section: str) -> bytes:
    font = pdf_font_name()
    use_cyrillic = font != "Helvetica"
    if not use_cyrillic:
        project, doc_no, date_str = (transliterate(x) for x in (project, doc_no, date_str))

    def text(value: str) -> str:
        return value if use_cyrillic else transliterate(value)

    buffer = io.BytesIO()
    canvas = _pdfcanvas.Canvas(buffer, pagesize=_A4)
    width, height = _A4
    canvas.setTitle(text(f"Акт КС-2 {doc_no}"))
    y = height - 60
    canvas.setFont(font, 14)
    canvas.drawString(50, y, text("АКТ О ПРИЁМКЕ ВЫПОЛНЕННЫХ РАБОТ"))
    y -= 20
    canvas.setFont(font, 10)
    canvas.drawString(50, y, text(f"Форма КС-2, документ {doc_no} от {date_str}"))
    y -= 18
    canvas.drawString(50, y, text(f"Объект: {project}"))
    y -= 18
    canvas.drawString(50, y, text(f"Раздел: {section}"))
    y -= 30

    canvas.setFont(font, 10)
    rows = [
        ("1", "Устройство фундаментной плиты", "м3", "1 240"),
        ("2", "Монтаж каркаса из сборного железобетона", "т", "318"),
        ("3", "Устройство монолитных перекрытий", "м3", "2 760"),
        ("4", "Гидроизоляция подземной части", "м2", "4 120"),
        ("5", "Обратная засыпка пазух", "м3", "5 480"),
    ]
    headers = ("№", "Наименование работ", "Ед.", "Объём")
    x_positions = (50, 90, 400, 450)
    for header, x in zip(headers, x_positions):
        canvas.drawString(x, y, text(header))
    y -= 14
    canvas.line(48, y + 4, width - 48, y + 4)
    for row in rows:
        y -= 16
        for value, x in zip(row, x_positions):
            canvas.drawString(x, y, text(value))
    y -= 40
    canvas.drawString(50, y, text("Работы выполнены в соответствии с проектной документацией."))
    y -= 30
    canvas.drawString(50, y, text("Сдал: главный инженер проекта"))
    y -= 16
    canvas.drawString(50, y, text("Принял: представитель службы заказчика"))
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def make_xlsx(project: str, doc_no: str, date_str: str, section: str) -> bytes:
    workbook = _XlsxWorkbook()
    sheet = workbook.active
    sheet.title = "Ведомость"
    sheet["A1"] = f"Ведомость объёмов работ. {project}"
    sheet["A2"] = f"Документ {doc_no} от {date_str}, раздел {section}"
    header = ("№", "Наименование работ", "Ед. изм.", "Объём", "Примечание")
    sheet.append(header)
    for index in range(1, 15):
        name = WORK_NAMES[index % len(WORK_NAMES)]
        sheet.append((index, name, UNITS[index % len(UNITS)], index * 137 + 40,
                      "по проекту" if index % 3 else "уточнить"))
    widths = {"A": 6, "B": 52, "C": 10, "D": 12, "E": 18}
    for column, value in widths.items():
        sheet.column_dimensions[column].width = value
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def make_docx(project: str, doc_no: str, date_str: str, subject: str, section: str) -> bytes:
    document = _DocxDocument()
    document.add_heading(f"Письмо исх. {doc_no}", level=1)
    document.add_paragraph(f"Объект: {project}")
    document.add_paragraph(f"Тема: {subject}")
    document.add_paragraph(f"Раздел: {section}. Дата: {date_str}.")
    document.add_paragraph(
        "Направляем документы для рассмотрения. Просим проверить комплектность, "
        "соответствие заданию на проектирование и вернуть замечания в согласованный срок."
    )
    table = document.add_table(rows=4, cols=3)
    table.style = "Table Grid"
    values = [
        ("Позиция", "Наименование", "Объём"),
        ("1", "Фундаментная плита", "1 240 м3"),
        ("2", "Каркас", "318 т"),
        ("3", "Перекрытия", "2 760 м3"),
    ]
    for row_index, row_values in enumerate(values):
        for col_index, value in enumerate(row_values):
            table.cell(row_index, col_index).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def make_big_archive(project: str) -> tuple[bytes, int]:
    """ZIP (stored) с CSV объёмом ~26 МБ; возвращает (bytes, размер CSV)."""
    csv_buffer = io.StringIO()
    csv_buffer.write("№;Наименование работ;Ед. изм.;Объём;Раздел;Примечание\r\n")
    row = 0
    size = len(csv_buffer.getvalue().encode("utf-8"))
    while size < BIG_ATTACHMENT_TARGET:
        row += 1
        name = WORK_NAMES[row % len(WORK_NAMES)]
        section = SECTIONS[row % len(SECTIONS)]
        line = (
            f"{row};{name} по объекту {project};{UNITS[row % len(UNITS)]};"
            f"{row * 7 % 997 + 1};{section};позиция {row}\r\n"
        )
        csv_buffer.write(line)
        size += len(line.encode("utf-8"))
    csv_bytes = csv_buffer.getvalue().encode("utf-8-sig")

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        zf.writestr("Исполнительная_документация_том_3.csv", csv_bytes)
    return archive.getvalue(), len(csv_bytes)


# ---------------------------------------------------------------------------
# Модель письма и генерация корпуса
# ---------------------------------------------------------------------------

@dataclass
class Attachment:
    filename: str
    data: bytes
    maintype: str
    subtype: str


@dataclass
class MessageSpec:
    index: int
    message_id: str
    marker: str
    subject: str
    sender_name: str
    sender_email: str
    sender_org: str
    sender_position: str
    recipient_name: str
    recipient_email: str
    date: datetime
    body: str
    attachments: list[Attachment] = field(default_factory=list)
    is_duplicate: bool = False
    is_big: bool = False
    big_attachment_bytes: int = 0
    raw: bytes | None = None

    @property
    def recipients_required(self) -> int:
        """Сколько экземпляров с этим Message-ID должно быть в ящике."""
        return 2 if self.is_duplicate and self.index == DUP_FIRST_INDEX else 1

    def build_raw(self) -> bytes:
        if self.raw is not None:
            return self.raw
        message = EmailMessage(policy=email.policy.SMTP)
        message["From"] = formataddr((self.sender_name, self.sender_email))
        message["To"] = formataddr((self.recipient_name, self.recipient_email))
        message["Subject"] = encode_subject_header(self.subject)
        message["Date"] = format_datetime(self.date)
        message["Message-ID"] = self.message_id
        message["X-SOD-Corpus"] = self.marker
        message["X-Mailer"] = "SOD-P2 corpus generator"
        message.set_content(self.body, subtype="plain", charset="utf-8")
        message.add_alternative(make_html_body(self.body), subtype="html")
        for attachment in self.attachments:
            message.add_attachment(
                attachment.data,
                maintype=attachment.maintype,
                subtype=attachment.subtype,
                filename=attachment.filename,
            )
        self.raw = _replace_subject_header(message.as_bytes(), self.subject)
        return self.raw


_SUBJECT_HEADER_RE = re.compile(rb"(?m)^Subject:[^\r\n]*(?:\r\n[ \t][^\r\n]*)*")


def _replace_subject_header(raw: bytes, subject: str) -> bytes:
    """Заменяет тему на одно RFC2047-слово без фолдинга.

    Автофолдинг Python режет длинную тему на несколько encoded-words;
    пробел между ними по RFC 2047 при декодировании теряется, из-за чего
    получается «том309» вместо «том 309». Одно слово без переносов
    сохраняет пробелы.
    """
    encoded = encode_subject_header(subject)
    replacement = b"Subject: " + encoded.encode("ascii")
    if not _SUBJECT_HEADER_RE.search(raw):
        raise ValueError("в письме не найден заголовок Subject")
    return _SUBJECT_HEADER_RE.sub(replacement, raw, count=1)


def encode_subject_header(value: str) -> str:
    """Одним RFC2047-словом, без фолдинга: пробелы внутри слова не теряются."""
    if value.isascii():
        return value
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    return f"=?utf-8?b?{encoded}?="


def make_html_body(text: str) -> str:
    """HTML-версия текста письма (multipart/alternative)."""
    paragraphs = []
    for paragraph in text.split("\n\n"):
        paragraphs.append(
            "<p>" + html_escape(paragraph).replace("\n", "<br/>") + "</p>"
        )
    return (
        '<html><body style="font-family: Arial, Helvetica, sans-serif; font-size: 14px;">'
        + "".join(paragraphs)
        + "</body></html>"
    )


def make_body(rng: random.Random, spec_fields: dict, sender: tuple, date: datetime) -> str:
    if date.hour < 12:
        greeting = pick(rng, GREETINGS_MORNING)
    elif date.hour < 18:
        greeting = pick(rng, GREETINGS_DAY)
    else:
        greeting = pick(rng, GREETINGS_EVENING)
    paragraph_count = rng.randint(2, 5)
    paragraphs = []
    for template in rng.sample(PARAGRAPHS, paragraph_count):
        paragraphs.append(template.format(**spec_fields))
    signature = pick(rng, SIGNATURES)
    tail = f"{sender[0]}\n{sender[2]}\n{sender[3]}"
    return "\n\n".join([greeting, *paragraphs, signature, tail])


def build_corpus(start: datetime) -> list[MessageSpec]:
    rng = random.Random(RANDOM_SEED)
    specs: list[MessageSpec] = []
    used: dict[int, MessageSpec] = {}

    for index in range(1, TOTAL_MESSAGES + 1):
        project, project_code = pick(rng, PROJECTS)
        sender = pick(rng, SENDERS)
        recipient = pick(rng, RECIPIENTS)
        section = pick(rng, SECTIONS)

        days = rng.randint(0, DAYS_BACK - 1)
        date = (start - timedelta(days=days)).replace(
            hour=rng.randint(8, 19), minute=rng.randint(0, 59),
            second=rng.randint(0, 59), microsecond=0,
        )
        if date >= start:
            date -= timedelta(days=1)

        number = rng.randint(100, 999)
        deadline_dt = date + timedelta(days=rng.randint(3, 10))
        project_q = project if "«" in project else f"«{project}»"
        doc_number = f"{number}-{date.year}"
        fields = {
            "project": project,
            "project_q": project_q,
            "code": project_code,
            "n": number,
            "n2": number + rng.randint(2, 40),
            "date": date.strftime("%d.%m.%Y"),
            "deadline": deadline_dt.strftime("%d.%m.%Y"),
            "section": section,
            "doc_nom": f"письмо исх. № {doc_number}",
            "doc_gen": f"письма исх. № {doc_number}",
            "doc_acc": f"письмо исх. № {doc_number}",
            "doc_dat": f"письму исх. № {doc_number}",
        }

        message_id = f"<{CORPUS_TAG}-{index:04d}@{CORPUS_DOMAIN}>"
        marker = f"{CORPUS_TAG}-{index:04d}"
        subject = pick(rng, SUBJECT_TEMPLATES).format(**fields)

        attachments: list[Attachment] = []
        is_big = index == BIG_INDEX
        big_attachment_bytes = 0

        if is_big:
            subject = BIG_SUBJECT.format(project=project)
            archive, csv_size = make_big_archive(project)
            big_attachment_bytes = len(archive)
            attachments.append(Attachment(
                filename="Исполнительная_документация_том_3.zip",
                data=archive,
                maintype="application",
                subtype="zip",
            ))
            LOG.debug("Письмо %04d: архив %d байт (CSV %d байт)", index, len(archive), csv_size)
        elif rng.random() < SMALL_ATTACHMENT_RATE:
            kind_count = 2 if rng.random() < 0.28 else 1
            for kind_index in range(kind_count):
                kind = pick(rng, ("pdf", "xlsx", "docx"))
                doc_no = f"{number}/{date.year}-{project_code}{kind_index + 1}"
                if kind == "pdf":
                    data = make_pdf(project, doc_no, fields["date"], section)
                    attachments.append(Attachment(
                        filename=f"Акт_КС-2_{number}.pdf", data=data,
                        maintype="application", subtype="pdf"))
                elif kind == "xlsx":
                    data = make_xlsx(project, doc_no, fields["date"], section)
                    attachments.append(Attachment(
                        filename=f"Ведомость_объёмов_{section}_{number}.xlsx", data=data,
                        maintype="application",
                        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
                else:
                    data = make_docx(project, doc_no, fields["date"], subject, section)
                    attachments.append(Attachment(
                        filename=f"Письмо_исх_{number}.docx", data=data,
                        maintype="application",
                        subtype="vnd.openxmlformats-officedocument.wordprocessingml.document"))

        body = make_body(rng, fields, sender, date)
        if is_big:
            body = (
                "Добрый день, коллеги!\n\n"
                f"Направляю архив исполнительной документации по объекту {project_q}, том 3: "
                "исполнительные схемы, акты скрытых работ, ведомости объёмов. Комплект "
                f"подготовлен по состоянию на {fields['date']}.\n\n"
                "Прошу проверить комплектность и подтвердить приёмку до "
                f"{fields['deadline']}. При необходимости готовы передать материалы на бумаге.\n\n"
                "С уважением,\n"
                f"{sender[0]}\n{sender[2]}\n{sender[3]}"
            )

        if index == DUP_FIRST_INDEX:
            subject = DUP_SUBJECT
            marker = f"{CORPUS_TAG}-{DUP_FIRST_INDEX:04d}"
            message_id = f"<{CORPUS_TAG}-dup-{DUP_FIRST_INDEX:04d}@{CORPUS_DOMAIN}>"
            attachments = []
            body = (
                "Добрый день, коллеги!\n\n"
                f"Повторно направляю согласование замены утеплителя по объекту {project_q}. "
                "Предыдущее письмо, судя по всему, не дошло до адресата, поэтому дублирую "
                "обращение без изменений.\n\n"
                "Прошу согласовать замену материала в осях 7–12 и вернуть подписанный лист "
                "согласования до " + deadline_dt.strftime("%d.%m.%Y") + ".\n\n"
                "С уважением,\n"
                f"{sender[0]}\n{sender[2]}\n{sender[3]}"
            )
            spec = MessageSpec(
                index=index, message_id=message_id, marker=marker, subject=subject,
                sender_name=sender[0], sender_email=sender[1], sender_org=sender[2],
                sender_position=sender[3], recipient_name=recipient[0],
                recipient_email=recipient[1], date=date, body=body,
                attachments=attachments, is_duplicate=True,
            )
            used[index] = spec
            specs.append(spec)
            continue

        if index == DUP_SECOND_INDEX:
            first = used.get(DUP_FIRST_INDEX)
            if first is None:  # защита от изменения порядка генерации
                raise RuntimeError("Дубль-письмо не найдено при генерации")
            spec = MessageSpec(
                index=index,
                message_id=first.message_id,
                marker=first.marker,
                subject=first.subject,
                sender_name=first.sender_name,
                sender_email=first.sender_email,
                sender_org=first.sender_org,
                sender_position=first.sender_position,
                recipient_name=first.recipient_name,
                recipient_email=first.recipient_email,
                date=first.date,
                body=first.body,
                attachments=list(first.attachments),
                is_duplicate=True,
            )
            spec.raw = first.build_raw()  # байт-в-байт копия
            LOG.debug("Письмо %04d: копия дубля %04d", index, DUP_FIRST_INDEX)
            specs.append(spec)
            continue

        specs.append(MessageSpec(
            index=index, message_id=message_id, marker=marker, subject=subject,
            sender_name=sender[0], sender_email=sender[1], sender_org=sender[2],
            sender_position=sender[3], recipient_name=recipient[0],
            recipient_email=recipient[1], date=date, body=body,
            attachments=attachments, is_big=is_big,
            big_attachment_bytes=big_attachment_bytes,
        ))

    LOG.info(
        "Корпус сгенерирован: %d писем, вложений %d, дубль %04d/%04d, большое письмо %04d",
        len(specs), sum(len(spec.attachments) for spec in specs),
        DUP_FIRST_INDEX, DUP_SECOND_INDEX, BIG_INDEX,
    )
    return specs


# ---------------------------------------------------------------------------
# IMAP-клиент
# ---------------------------------------------------------------------------

class AuthError(RuntimeError):
    """Ошибка аутентификации — повторять бессмысленно."""


class ImapError(RuntimeError):
    """Прочие ошибки IMAP."""


class ImapClient:
    def __init__(self, host: str, port: int, user: str, password: str,
                 mailbox: str, timeout: int = 180):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.mailbox = mailbox
        self.timeout = timeout
        self.conn: imaplib.IMAP4_SSL | None = None

    # -- соединение ---------------------------------------------------------
    def connect(self) -> None:
        context = ssl.create_default_context()
        try:
            self.conn = imaplib.IMAP4_SSL(
                self.host, self.port, ssl_context=context, timeout=self.timeout
            )
        except (OSError, ssl.SSLError) as exc:
            raise ImapError(f"Не удалось подключиться к {self.host}:{self.port}: {exc}") from exc
        try:
            self.conn.login(self.user, self.password)
        except imaplib.IMAP4.error as exc:
            raise AuthError(f"IMAP-аутентификация отклонена: {exc}") from exc
        self.select()

    def select(self) -> None:
        assert self.conn is not None
        typ, data = self.conn.select(self.mailbox, readonly=False)
        if typ != "OK":
            raise ImapError(f"SELECT {self.mailbox} вернул {typ}: {data!r}")

    def reconnect(self, attempts: int = 5) -> None:
        last: Exception | None = None
        for number in range(1, attempts + 1):
            delay = min(30, 2 * number)
            LOG.warning("Переподключение к IMAP, попытка %d/%d через %d с (%s)",
                        number, attempts, delay, last)
            self.close()
            time.sleep(delay)
            try:
                self.connect()
                LOG.info("Соединение с IMAP восстановлено")
                return
            except AuthError:
                raise
            except Exception as exc:  # noqa: BLE001 - нужна любая причина для backoff
                last = exc
        raise ImapError(f"Не удалось восстановить соединение: {last}")

    def close(self) -> None:
        if self.conn is None:
            return
        try:
            self.conn.logout()
        except Exception:  # noqa: BLE001 - соединение могло уже умереть
            pass
        finally:
            self.conn = None

    # -- команды ------------------------------------------------------------
    def _uid_search(self, header: str, value: str) -> list[str]:
        assert self.conn is not None
        typ, data = self.conn.uid("SEARCH", None, "HEADER", header, f'"{value}"')
        if typ != "OK":
            raise ImapError(f"SEARCH HEADER {header} вернул {typ}: {data!r}")
        raw = (data[0] or b"").strip()
        return raw.decode("ascii", "replace").split() if raw else []

    def count_message_id(self, message_id: str) -> int:
        return len(self._uid_search("Message-ID", message_id))

    def count_all(self) -> int:
        assert self.conn is not None
        typ, data = self.conn.uid("SEARCH", None, "ALL")
        if typ != "OK":
            raise ImapError(f"SEARCH ALL вернул {typ}: {data!r}")
        raw = (data[0] or b"").strip()
        return len(raw.split()) if raw else 0

    def search_corpus_markers(self) -> list[str]:
        return self._uid_search("X-SOD-Corpus", CORPUS_TAG)

    def search_message_ids_substring(self, fragment: str) -> list[str]:
        return self._uid_search("Message-ID", fragment)

    def append(self, raw: bytes, when: datetime) -> None:
        assert self.conn is not None
        typ, data = self.conn.append(self.mailbox, "\\Seen", when, raw)
        if typ != "OK":
            raise ImapError(f"APPEND вернул {typ}: {data!r}")

    def fetch_header(self, uid: str, fields: str = "SUBJECT FROM DATE MESSAGE-ID") -> email.message.Message:
        assert self.conn is not None
        typ, data = self.conn.uid(
            "FETCH", str(uid), f"(BODY.PEEK[HEADER.FIELDS ({fields})])"
        )
        if typ != "OK":
            raise ImapError(f"FETCH {uid} вернул {typ}: {data!r}")
        for item in data:
            if isinstance(item, tuple) and len(item) == 2:
                return email.message_from_bytes(item[1], policy=email.policy.compat32)
        raise ImapError(f"FETCH {uid}: заголовки не получены")

    def fetch_size(self, uid: str) -> int:
        assert self.conn is not None
        typ, data = self.conn.uid("FETCH", str(uid), "(RFC822.SIZE)")
        if typ != "OK":
            raise ImapError(f"FETCH RFC822.SIZE {uid} вернул {typ}: {data!r}")
        payload = b"".join(item for item in data if isinstance(item, bytes))
        match = re.search(rb"RFC822\.SIZE (\d+)", payload)
        if not match:
            raise ImapError(f"FETCH RFC822.SIZE {uid}: размер не найден")
        return int(match.group(1))

    def fetch_bodystructure(self, uid: str) -> str:
        assert self.conn is not None
        typ, data = self.conn.uid("FETCH", str(uid), "(BODYSTRUCTURE)")
        if typ != "OK":
            raise ImapError(f"FETCH BODYSTRUCTURE {uid} вернул {typ}: {data!r}")
        chunks: list[bytes] = []
        for item in data:
            if isinstance(item, tuple):
                chunks.extend(part for part in item[:2] if isinstance(part, bytes))
            elif isinstance(item, bytes):
                chunks.append(item)
        return b"".join(chunks).decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# Заливка
# ---------------------------------------------------------------------------

def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def select_specs(specs: list[MessageSpec], args: argparse.Namespace) -> list[MessageSpec]:
    selected = specs
    if args.indices:
        indices = set()
        for chunk in args.indices.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            if "-" in chunk:
                start, _, end = chunk.partition("-")
                indices.update(range(int(start), int(end) + 1))
            else:
                indices.add(int(chunk))
        selected = [spec for spec in selected if spec.index in indices]
    if args.limit:
        selected = selected[: args.limit]
    if args.skip_big:
        selected = [spec for spec in selected if not spec.is_big]
    return selected


def upload(specs: list[MessageSpec], client: ImapClient, args: argparse.Namespace,
           state: dict) -> dict:
    started = time.monotonic()
    appended = 0
    skipped = 0
    failures: list[dict] = []
    since_pause = 0
    state.setdefault("upload", {})
    state.setdefault("messages", {})
    state.setdefault("uploaded", {"count": 0, "bytes": 0})
    state.setdefault("big", {})
    max_failures_per_message = 6

    for position, spec in enumerate(specs, start=1):
        need = spec.recipients_required
        spec_key = f"{spec.index:04d}"
        appended_here = 0
        failures_here = 0

        while True:
            try:
                have = client.count_message_id(spec.message_id)
            except AuthError:
                raise
            except Exception as exc:  # noqa: BLE001 - любая сетевая проблема
                failures_here += 1
                LOG.warning("Поиск Message-ID письма %04d не удался (%d/%d): %s",
                            spec.index, failures_here, max_failures_per_message, exc)
                if failures_here >= max_failures_per_message:
                    break
                client.reconnect()
                continue

            if have >= need:
                break

            raw = spec.build_raw()
            try:
                client.append(raw, spec.date)
            except AuthError:
                raise
            except Exception as exc:  # noqa: BLE001 - обрыв/ошибка сервера
                failures_here += 1
                LOG.warning("APPEND письма %04d не удался (%d/%d): %s",
                            spec.index, failures_here, max_failures_per_message, exc)
                if failures_here >= max_failures_per_message:
                    break
                client.reconnect()
                continue

            appended += 1
            appended_here += 1
            since_pause += 1
            have += 1
            entry = state["messages"].get(spec_key, {})
            entry.update({
                "index": spec.index,
                "message_id": spec.message_id,
                "marker": spec.marker,
                "appended": have,
                "raw_size": len(raw),
                "timestamp": datetime.now(MOSCOW_TZ).isoformat(timespec="seconds"),
            })
            state["messages"][spec_key] = entry
            state["uploaded"]["count"] = appended
            state["uploaded"]["bytes"] += len(raw)
            if spec.is_big:
                state["big"].update({
                    "index": spec.index,
                    "message_id": spec.message_id,
                    "raw_size": len(raw),
                    "attachment_bytes": spec.big_attachment_bytes,
                    "appended_at": entry["timestamp"],
                })
            LOG.info("[%d/%d] записано письмо %04d (%s, %d байт)%s",
                     position, len(specs), spec.index, spec.marker, len(raw),
                     " [26 МБ]" if spec.is_big else "")

            if since_pause >= args.batch_size:
                since_pause = 0
                save_state(args.state, state)
                if args.pause > 0:
                    LOG.info("Пауза между батчами: %.1f c", args.pause)
                    time.sleep(args.pause)

        if appended_here == 0 and failures_here < max_failures_per_message:
            skipped += 1
        if failures_here >= max_failures_per_message:
            failures.append({
                "index": spec.index,
                "message_id": spec.message_id,
                "error": "не удалось записать после нескольких попыток",
            })
            LOG.error("Письмо %04d не записано, продолжаю со следующего", spec.index)

        if position % 25 == 0:
            LOG.info("Прогресс: обработано %d из %d, записано %d, пропущено %d",
                     position, len(specs), appended, skipped)
            save_state(args.state, state)

    state["finished_at"] = datetime.now(MOSCOW_TZ).isoformat(timespec="seconds")
    state["failures"] = failures
    state["upload"]["elapsed_seconds"] = round(time.monotonic() - started, 1)
    state["upload"]["appended"] = appended
    state["upload"]["skipped"] = skipped
    save_state(args.state, state)
    LOG.info("Заливка завершена: записано %d, уже было %d, ошибок %d, %.1f c",
             appended, skipped, len(failures), state["upload"]["elapsed_seconds"])
    return state


# ---------------------------------------------------------------------------
# Самопроверка
# ---------------------------------------------------------------------------

def decode_subject(raw_subject: str) -> str:
    parts = email.header.decode_header(raw_subject)
    result = []
    for value, charset in parts:
        if isinstance(value, bytes):
            result.append(value.decode(charset or "utf-8", "replace"))
        else:
            result.append(value)
    return "".join(result)


def run_self_check(client: ImapClient, specs: list[MessageSpec], state: dict) -> dict:
    LOG.info("Самопроверка по IMAP...")
    result: dict = {}
    result["total_in_mailbox"] = client.count_all()
    result["corpus_by_marker"] = len(client.search_corpus_markers())
    result["corpus_by_message_id"] = len(
        client.search_message_ids_substring(f"@{CORPUS_DOMAIN}")
    )
    result["service_count"] = result["total_in_mailbox"] - result["corpus_by_marker"]
    result["corpus_expected"] = TOTAL_MESSAGES

    dup_spec = next(spec for spec in specs if spec.index == DUP_FIRST_INDEX)
    dup_uids = client._uid_search("Message-ID", dup_spec.message_id)
    dup_subjects = []
    for uid in dup_uids:
        message = client.fetch_header(uid, "SUBJECT")
        dup_subjects.append(decode_subject(str(message.get("Subject", ""))))
    result["duplicate"] = {
        "message_id": dup_spec.message_id,
        "uid_count": len(dup_uids),
        "subjects": dup_subjects,
        "expected_subject": dup_spec.subject,
    }

    big_spec = next(spec for spec in specs if spec.is_big)
    big_uids = client._uid_search("X-SOD-Corpus", big_spec.marker)
    result["big"] = {"expected_marker": big_spec.marker, "uid_count": len(big_uids)}
    if big_uids:
        uid = big_uids[0]
        server_size = client.fetch_size(uid)
        bodystructure = client.fetch_bodystructure(uid)
        encoded_sizes = [int(value) for value in
                         re.findall(r'"base64"\s+(\d+)', bodystructure, re.IGNORECASE)]
        uploaded_size = state.get("big", {}).get("raw_size") or len(big_spec.build_raw())
        result["big"].update({
            "uid": uid,
            "server_rfc822_size": server_size,
            "uploaded_raw_size": uploaded_size,
            "built_raw_size": len(big_spec.build_raw()),
            "attachment_bytes": big_spec.big_attachment_bytes,
            "attachment_encoded_size": max(encoded_sizes) if encoded_sizes else None,
            "size_matches": server_size == uploaded_size,
        })

    corpus_uids = client.search_corpus_markers()
    result["rfc2047"] = {"uid": None, "raw_subject": "", "decoded_subject": "",
                         "encoded": False}
    if corpus_uids:
        sample_uid = corpus_uids[0]
        sample_header = client.fetch_header(sample_uid, "SUBJECT")
        raw_subject = str(sample_header.get("Subject", ""))
        result["rfc2047"] = {
            "uid": sample_uid,
            "raw_subject": raw_subject,
            "decoded_subject": decode_subject(raw_subject),
            "encoded": raw_subject.startswith("=?") or "=?utf-8" in raw_subject.lower(),
        }

    result["ok"] = (
        result["corpus_by_marker"] == TOTAL_MESSAGES
        and result["duplicate"]["uid_count"] == 2
        and result["big"].get("size_matches", False)
        and result["rfc2047"]["decoded_subject"].strip() != ""
    )
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def setup_logging(log_file: Path | None, verbose: bool) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )


def resolve_credentials(args: argparse.Namespace) -> tuple[str, int, str, str]:
    env_file: dict[str, str] = {}
    if args.env_file:
        env_file = parse_env_file(args.env_file)

    host = first_non_empty(args.host, os.environ.get("MAIL_TEST_IMAP_HOST"),
                           env_file.get("MAIL_TEST_IMAP_HOST"))
    port_raw = first_non_empty(args.port and str(args.port),
                               os.environ.get("MAIL_TEST_IMAP_PORT"),
                               env_file.get("MAIL_TEST_IMAP_PORT"))
    user = first_non_empty(args.user, os.environ.get("MAIL_TEST_EMAIL"),
                           env_file.get("MAIL_TEST_EMAIL"))
    password = first_non_empty(args.password, os.environ.get("MAIL_TEST_PASSWORD"),
                               env_file.get("MAIL_TEST_PASSWORD"))

    missing = [
        name for name, value in (
            ("host (MAIL_TEST_IMAP_HOST / --host)", host),
            ("port (MAIL_TEST_IMAP_PORT / --port)", port_raw),
            ("user (MAIL_TEST_EMAIL / --user)", user),
            ("password (MAIL_TEST_PASSWORD / --password)", password),
        ) if not value
    ]
    if missing:
        raise SystemExit("Не заданы параметры подключения: " + ", ".join(missing))
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise SystemExit(f"Некорректный порт IMAP: {port_raw!r}") from exc
    return host, port, user, password


def print_dry_run_summary(specs: list[MessageSpec], elapsed: float) -> None:
    raw_sizes = [len(spec.build_raw()) for spec in specs]
    attachment_count = sum(len(spec.attachments) for spec in specs)
    senders = {spec.sender_email for spec in specs}
    subjects = {spec.subject for spec in specs}
    dates = [spec.date for spec in specs]
    big = next(spec for spec in specs if spec.is_big)
    dup = next(spec for spec in specs if spec.index == DUP_FIRST_INDEX)
    LOG.info("Сухой прогон: писем %d, вложений %d, отправителей %d, уникальных тем %d",
             len(specs), attachment_count, len(senders), len(subjects))
    LOG.info("Суммарный размер писем: %.1f МБ, максимум: %.1f МБ",
             sum(raw_sizes) / 1048576, max(raw_sizes) / 1048576)
    LOG.info("Диапазон дат: %s — %s",
             min(dates).strftime("%d.%m.%Y"), max(dates).strftime("%d.%m.%Y"))
    LOG.info("Дубль: %s | %s", dup.message_id, dup.subject)
    LOG.info("Большое письмо: %s, вложение %d байт, письмо %d байт",
             big.message_id, big.big_attachment_bytes, len(big.build_raw()))
    LOG.info("Генерация и MIME-сборка заняли %.1f c", elapsed)


def write_samples(specs: list[MessageSpec], sample_dir: Path) -> None:
    sample_dir.mkdir(parents=True, exist_ok=True)
    chosen = [
        next(spec for spec in specs if spec.index == 1),
        next(spec for spec in specs if spec.index == DUP_FIRST_INDEX),
    ]
    for spec in chosen:
        path = sample_dir / f"sample_{spec.index:04d}.eml"
        path.write_bytes(spec.build_raw())
        LOG.info("Сэмпл записан: %s (%d байт)", path, path.stat().st_size)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Заливка тестового почтового корпуса P-2 в ящик по IMAP"
    )
    parser.add_argument("--env-file", type=Path,
                        help="файл KEY=VALUE с MAIL_TEST_* (абсолютный путь)")
    parser.add_argument("--host", help="IMAP-хост (иначе env)")
    parser.add_argument("--port", type=int, help="IMAP-порт (иначе env)")
    parser.add_argument("--user", help="логин IMAP (иначе env)")
    parser.add_argument("--password", help="пароль IMAP (иначе env)")
    parser.add_argument("--mailbox", default="INBOX", help="почтовый ящик, по умолчанию INBOX")
    parser.add_argument("--state", type=Path,
                        default=Path(__file__).resolve().parent.parent / ".mail_corpus_state.json",
                        help="файл прогресса (JSON)")
    parser.add_argument("--log-file", type=Path,
                        default=Path(__file__).resolve().parent.parent / "logs" / "mail_corpus_upload.log")
    parser.add_argument("--batch-size", type=int, default=50, help="писем между паузами")
    parser.add_argument("--pause", type=float, default=1.5, help="пауза между батчами, с")
    parser.add_argument("--limit", type=int, help="только первые N писем")
    parser.add_argument("--indices", help="номера писем через запятую или диапазон 1-5")
    parser.add_argument("--skip-big", action="store_true", help="пропустить письмо ~26 МБ")
    parser.add_argument("--dry-run", action="store_true", help="без сети: генерация и MIME-проверка")
    parser.add_argument("--sample-dir", type=Path, help="куда сохранить .eml в dry-run")
    parser.add_argument("--check-only", action="store_true", help="только самопроверка")
    parser.add_argument("--no-check", action="store_true", help="не выполнять самопроверку")
    parser.add_argument("--check-json", type=Path, help="куда записать результат самопроверки")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    setup_logging(args.log_file, args.verbose)
    LOG.info("Старт: корпус P-2, %d писем", TOTAL_MESSAGES)

    started = time.monotonic()
    start_time = datetime.now(MOSCOW_TZ)
    specs = build_corpus(start_time)

    if args.dry_run:
        if args.sample_dir:
            write_samples(specs, args.sample_dir)
        print_dry_run_summary(specs, time.monotonic() - started)
        return 0

    host, port, user, password = resolve_credentials(args)
    LOG.info("Подключение к %s:%d, пользователь %s", host, port, mask_user(user))

    state = {
        "started_at": start_time.isoformat(timespec="seconds"),
        "corpus_total": TOTAL_MESSAGES,
        "seed": RANDOM_SEED,
        "duplicate": {"message_id": "", "subject": DUP_SUBJECT,
                      "indices": [DUP_FIRST_INDEX, DUP_SECOND_INDEX]},
        "messages": {},
        "uploaded": {"count": 0, "bytes": 0},
        "upload": {},
        "big": {},
        "failures": [],
    }
    if args.state.exists():
        try:
            previous = json.loads(args.state.read_text(encoding="utf-8"))
            if isinstance(previous, dict):
                state.update({key: value for key, value in previous.items()
                              if key in ("messages", "uploaded", "big", "failures")})
                LOG.info("Загружен прогресс: записей о письмах %d", len(state["messages"]))
        except (OSError, json.JSONDecodeError) as exc:
            LOG.warning("Не удалось прочитать файл прогресса: %s", exc)
    dup_spec = next(spec for spec in specs if spec.index == DUP_FIRST_INDEX)
    state["duplicate"]["message_id"] = dup_spec.message_id

    client = ImapClient(host, port, user, password, args.mailbox)
    try:
        client.connect()
    except AuthError as exc:
        LOG.error("СТОП: %s", exc)
        return 2
    except ImapError as exc:
        LOG.error("СТОП: не удалось подключиться: %s", exc)
        return 3

    try:
        if args.check_only:
            check = run_self_check(client, specs, state)
            state["check"] = check
            save_state(args.state, state)
            LOG.info("Самопроверка: %s", json.dumps(check, ensure_ascii=False))
            if args.check_json:
                args.check_json.write_text(json.dumps(check, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
            return 0 if check.get("ok") else 1

        selected = select_specs(specs, args)
        LOG.info("К заливке выбрано %d писем (из %d)", len(selected), len(specs))
        state["selected"] = len(selected)
        try:
            upload(selected, client, args, state)
        except AuthError as exc:
            LOG.error("СТОП: %s", exc)
            return 2
        except ImapError as exc:
            LOG.error("СТОП: заливка прервана: %s", exc)
            return 3
        except KeyboardInterrupt:
            LOG.error("Прервано пользователем, прогресс сохранён в %s", args.state)
            save_state(args.state, state)
            return 130

        if not args.no_check:
            check = run_self_check(client, specs, state)
            state["check"] = check
            state["finished_at"] = datetime.now(MOSCOW_TZ).isoformat(timespec="seconds")
            save_state(args.state, state)
            LOG.info("Самопроверка: %s", json.dumps(check, ensure_ascii=False))
            if args.check_json:
                args.check_json.write_text(json.dumps(check, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
