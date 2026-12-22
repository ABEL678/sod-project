"""Детерминированная сверка числовых утверждений RAG-ответа (S-23, FR-11).

Модуль чистый: никакого I/O, БД и LLM. На вход — текст ответа модели,
разрешённые структурированные факты (значения типизированных фактов
«Матрицы заданий»/отчёта ГИПа) и цитаты источников; на выход — вердикт по
каждому числовому утверждению с привязкой к тому, где число подтверждено.

Политика ``RAG_NUMBERS_POLICY = 'strict'`` (после доработки по ревью):
- Каждое числовое утверждение должно быть ПРИВЯЗАНО к конкретному факту
  (``[fact.id]``, например ``[matrix.tasks.total]``) или к номеру
  цитируемого фрагмента (``[N]``). Число без привязки, с несуществующей
  ссылкой или с ссылкой на чужой факт считается неподтверждённым.
- Ссылка ``[fact.id]`` проверяется целиком: id существует, факт числовой
  (не ``kind='text'``), значение и единица совпадают именно с этим фактом,
  а субъект утверждения (слова рядом с числом) не противоречит подписи
  факта (защита от «Всего задач: 5 [matrix.tasks.overdue]»).
- Единицы сравниваются СТРОГО после нормализации регистра/²³/°C и
  словоформ счётных единиц (задач/заданий → ``задач``); кВт и МВт —
  разные единицы, конверсия масштаба не выполняется. Факт без единицы не
  подтверждает число с единицей; размерный факт (кВт, %) не подтверждает
  число без единицы. Счётные единицы (задач/пар/замечаний) — классификатор,
  а не размерность: число без единицы для них допустимо.
- Вопрос пользователя доказательством не является; эхо «ВОПРОС: …» в
  ответе исключается из проверки. Цитата ``[N]`` на блок фактов без
  конкретного id факта число не подтверждает.
- Метaданные источников (page/document_title/section_code) и свободный
  текст ``kind='text'`` фактов в числовой allowlist не входят.

Политика применения: если в ответе есть неподтверждённое число —
``ai_checks.domain.services.rag_answer`` заменяет ответ на явное
предупреждение ``unverified_numbers_answer(...)`` и пишет запись в лог.

Разбор числа «разумный», без NLP: поддерживаются разделители тысяч
(пробел, неразрывный пробел), десятичная запятая/точка, знак, проценты,
единицы измерения (в т.ч. слитные «250кВт»), диапазоны («10–15 мм» —
два числа), даты и время. Числа внутри идентификаторов («ОВ-01»,
«9f3a», «5G»), ссылки-цитаты ``[N]``/``[fact.id]``, нумерация строк
списка «1.» и нормативные ссылки (``п. 5.1``, ``рис. 3``, ``табл. 2``,
``ГОСТ 21.101-2026``, номера листов/страниц, отдельные годы) числовыми
утверждениями не считаются.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

RAG_NUMBERS_POLICY = 'strict'

RAG_UNVERIFIED_NUMBERS_NOTICE = (
    'Ответ не подтверждён: числовые утверждения не найдены в проверенных '
    'источниках или противоречат им'
)

# ─── Единицы измерения (нормализованные) ────────────────────────────────────
_RAW_UNITS = (
    '%', '‰', '°', '°c', '°с',
    'мм', 'см', 'дм', 'м', 'км', 'м2', 'м²', 'м3', 'м³', 'км2', 'км²', 'га',
    'сот', 'мг', 'г', 'кг', 'т', 'ц', 'л', 'мл', 'м3/ч', 'л/с', 'м3/с',
    'м/с', 'км/ч', 'с', 'сек', 'мин', 'ч', 'час', 'сут', 'дн', 'мес',
    'лет', 'год', 'эт', 'вт', 'квт', 'мвт', 'гвт', 'ва', 'ква', 'квар',
    'в', 'кв', 'мв', 'а', 'ма', 'ка', 'ом', 'гц', 'кгц', 'мгц', 'ггц',
    'па', 'кпа', 'мпа', 'гпа', 'бар', 'атм', 'н', 'кн', 'дж', 'кдж',
    'ккал', 'гкал', 'ккал/ч', 'гкал/ч', 'лк', 'лм', 'кд', 'дб', 'дба',
    'шт', 'ед', 'экз', 'чел', 'руб', 'тыс', 'млн', 'млрд', 'коп', 'р',
    '$', '€', 'у.е', 'лист', 'л.', 'п', 'пп', 'гл', 'раздел', 'т.',
    'об/мин',
    # Счётные единицы типизированных фактов (матрица/отчёт ГИПа).
    'задач', 'задачи', 'заданий', 'задание', 'задания',
    'пар', 'пара', 'пары',
    'замечаний', 'замечания', 'замечание',
)

# Словоформы счётных единиц → каноническая единица факта.
_COUNT_UNIT_ALIASES = {
    'задач': 'задач', 'задачи': 'задач', 'заданий': 'задач',
    'задание': 'задач', 'задания': 'задач',
    'пар': 'пар', 'пара': 'пар', 'пары': 'пар',
    'замечаний': 'замечаний', 'замечания': 'замечаний',
    'замечание': 'замечаний',
}
_COUNT_UNITS = frozenset({'задач', 'пар', 'замечаний'})


def normalize_unit(unit: str) -> str:
    """Каноническая форма единицы: нижний регистр, ²→2, ³→3, °C→°с.

    Счётные словоформы сводятся к одной канонической единице факта
    («заданий»/«задачи» → «задач»). Иных конверсий (кВт↔МВт и т.п.) нет:
    разные единицы остаются разными.
    """
    text = (unit or '').strip().lower()
    text = text.replace('²', '2').replace('³', '3').replace('ё', 'е')
    text = text.rstrip('.')
    if text == '°c':
        text = '°с'
    return _COUNT_UNIT_ALIASES.get(text, text)


_UNITS = frozenset(normalize_unit(unit) for unit in _RAW_UNITS)

_NUMBER_CORE = (
    r'(?:[-−]?\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+(?:[.,]\d+)?'
    r'|[-−]?\d+(?:[.,]\d+)?)'
)

# Дата/время разбираются раньше числа, чтобы «31.12.2026» не распалось
# на десятичную дробь и год.
_TOKEN_RE = re.compile(
    r'(?P<date>(?<![\w])(?:'
    r'(?:0?[1-9]|[12]\d|3[01])\.(?:0?[1-9]|1[0-2])\.\d{4}'
    r'|\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])'
    r')(?![\w]))'
    r'|(?P<time>(?<![\w])(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?![\w]))'
    r'|(?P<num>(?<![\w])(?<![^\W\d_]-)(?P<value>'
    + _NUMBER_CORE
    + r')(?!\d))',
)

_CITATION_RE = re.compile(r'\[\s*\d+(?:\s*[,;]\s*\d+)*\s*\]')
_CITE_AFTER_RE = re.compile(r'\[\s*(\d+(?:\s*[,;]\s*\d+)*)\s*\]')
# Именованная ссылка на факт: [matrix.tasks.total] / [report.total_issues].
_FACT_REF_RE = re.compile(
    r'\[\s*('
    r'[A-Za-z][A-Za-z0-9_\-]*(?:\.[A-Za-z0-9_\-]+)+'
    r'(?:\s*[,;]\s*[A-Za-z][A-Za-z0-9_\-]*(?:\.[A-Za-z0-9_\-]+)+)*'
    r')\s*\]',
)
_LIST_MARKER_RE = re.compile(
    r'^[ \t]*(?:[-*•]\s*)?(?P<num>\d{1,2})[.)]\s', re.MULTILINE,
)
_UNIT_AFTER_RE = re.compile(
    r'[ \t\u00a0\u202f\u2009]*(?P<u>%|‰|°\s?[A-Za-zА-Яа-яЁё]?'
    r'|[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9²³]*)',
)

# ─── Шаблоны не-числовых ссылок (M-3) ───────────────────────────────────────
_REFERENCE_PATTERNS = (
    # «п. 5.1», «пп. 2.3», «пункт 5», «рис. 3», «табл. 2», «разд. 4»,
    # «гл. 2», «стр. 12», «лист 7», «прил. 2», «поз. 3», «№ 5».
    re.compile(
        r'(?i)(?<![\w])(?:'
        r'пп?\.|пункт(?:а|ов|ы)?|'
        r'рис\.?|рисунок|рисунка|рисунке|рисунки|'
        r'табл\.?|таблица|таблиц[аыуе]|'
        r'разд\.?|раздел|раздела|'
        r'гл\.|глава|главы|'
        r'стр\.?|страница|страниц[аыуе]|'
        r'лист(?:а|ов|ах|ы)?|л\.|'
        r'поз\.|позиция|'
        r'прил\.|приложение|приложения|'
        r'№|No\.?'
        r')\s*[0-9]+(?:[.\-–—/][0-9A-Za-zА-Яа-яЁё]+)*',
    ),
    # Нормативные документы: ГОСТ 21.101-2026, СП 20.13330.2016 и т.п.
    re.compile(
        r'(?i)(?<![\w])(?:ГОСТ(?:\s+Р)?|СП|СНиП|СанПиН|РД|ТУ|ВСН|СТО|'
        r'НПБ|ПУЭ|ISO|IEC|DIN|EN)\s*[0-9][0-9.\-–—/]*',
    ),
    # Годы с обозначением: «2026 г.», «2024 году», «1990-х гг.».
    re.compile(r'(?i)(?<![\w])(?:19|20)\d{2}\s*(?:г\.|гг\.|год[а-яё]*)'),
    # Иерархическая нумерация разделов с двумя и более точками: 5.1.2
    # (группы по 1–3 цифры — даты вида 31.12.2026 сюда не попадают).
    re.compile(r'(?<![\w.,])\d{1,3}(?:\.\d{1,3}){2,}(?![\d.])'),
    # Номер раздела/подраздела в начале строки: «5.1 Нагрузка».
    re.compile(
        r'(?m)^[ \t]*(?:\d{1,3}\.){1,3}\d{1,3}[.)]?[ \t]+',
    ),
)

# Эхо вопроса в ответе (формат справки RAG) — не проверяется (M-2).
_QUESTION_ECHO_RE = re.compile(
    r'(?ims)^[ \t>*#]*ВОПРОС[ \t>*#]*:.*?'
    r'(?=^[ \t>*#]*(?:ОТВЕТ|ИСТОЧНИКИ|ВЫВОДЫ|РЕКОМЕНДАЦИИ)[ \t>*#]*:|\Z)',
)
_SECTION_HEADER_RE = re.compile(
    r'(?im)^[ \t>*#]*(?:ОТВЕТ|ИСТОЧНИКИ|ВЫВОДЫ|РЕКОМЕНДАЦИИ)'
    r'[ \t>*#]*:[ \t>*#]*',
)
_SENTENCE_BOUNDARY_RE = re.compile(r'[.!?]+(?=\s|$)|\n+')
_WORD_RE = re.compile(r'[A-Za-zА-Яа-яЁё]+')


@dataclass(frozen=True)
class NumericClaim:
    """Числовое утверждение, извлечённое из текста ответа."""

    raw: str
    value: str
    unit: str
    start: int
    end: int
    citations: tuple[int, ...] = ()
    kind: str = 'number'
    fact_refs: tuple[str, ...] = ()


def _canonical_number(raw: str) -> str:
    cleaned = raw
    for char in ('\u00a0', '\u202f', '\u2009', ' '):
        cleaned = cleaned.replace(char, '')
    cleaned = cleaned.replace('−', '-').replace(',', '.')
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return cleaned
    text = format(number.normalize(), 'f')
    if text in ('-0', '-0.0'):
        text = '0'
    return text


def _canonical_date(raw: str) -> str:
    if '-' in raw:
        return raw
    day, month, year = raw.split('.')
    return f'{year}-{int(month):02d}-{int(day):02d}'


def _canonical_time(raw: str) -> str:
    parts = raw.split(':')
    return ':'.join(f'{int(part):02d}' for part in parts)


def _stem(word: str) -> str:
    """Грубый стем: нижний регистр, первые 4 буквы без гласного окончания."""
    text = (word or '').lower().replace('ё', 'е')
    if len(text) > 4:
        text = text[:4]
    return text.rstrip('аеиоуыяьй')


def _unit_after(text: str, end: int) -> tuple[str, bool]:
    """Единица сразу после числа и признак «слитно» (без пробела)."""
    match = _UNIT_AFTER_RE.match(text, end)
    if not match:
        return '', False
    glued = match.start('u') == end
    unit = normalize_unit(match.group('u'))
    if unit in _UNITS:
        return unit, glued
    return '', glued


def _cite_numbers(group: str) -> tuple[int, ...]:
    return tuple(int(item) for item in re.findall(r'\d+', group))


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    left = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(text, 0, start):
        left = match.end()
    right = len(text)
    next_match = _SENTENCE_BOUNDARY_RE.search(text, end)
    if next_match is not None:
        right = next_match.start()
    return left, right


def _citations_for_claim(text: str, start: int, end: int) -> tuple[int, ...]:
    """Номера ``[N]``, привязанные к числу: сначала после числа в строке."""
    line_end = text.find('\n', end)
    limit_end = min(len(text), end + 80)
    if line_end != -1:
        limit_end = min(limit_end, line_end)
    if limit_end > end:
        match = _CITE_AFTER_RE.search(text, end, limit_end)
        if match:
            return _cite_numbers(match.group(1))
    line_start = text.rfind('\n', 0, start) + 1
    head_start = max(line_start, start - 40)
    nearest = None
    for match in _CITE_AFTER_RE.finditer(text, head_start, start):
        nearest = match
    if nearest is not None:
        return _cite_numbers(nearest.group(1))
    return ()


def _fact_refs_for_claim(text: str, start: int, end: int) -> tuple[str, ...]:
    """Именованные ссылки ``[fact.id]`` в том же предложении, что и число."""
    left, right = _sentence_bounds(text, start, end)
    refs: list[str] = []
    for match in _FACT_REF_RE.finditer(text, left, right):
        for item in re.split(r'[,;]', match.group(1)):
            item = item.strip()
            if item and item not in refs:
                refs.append(item)
    return tuple(refs)


def _subject_stems(text: str, start: int, end: int) -> frozenset[str]:
    """Стемы слов-субъекта рядом с числом (до 4 слов до и 2 после)."""
    left, right = _sentence_bounds(text, start, end)
    clause_left = left
    for char in (',', ';'):
        pos = text.rfind(char, left, start)
        if pos != -1:
            clause_left = max(clause_left, pos + 1)
    clause_right = right
    for char in (',', ';'):
        pos = text.find(char, end, right)
        if pos != -1:
            clause_right = min(clause_right, pos)
    before = text[clause_left:start]
    after = text[end:clause_right]
    before = re.sub(r'\[[^\[\]\n]*\]', ' ', before)
    after = re.sub(r'\[[^\[\]\n]*\]', ' ', after)
    words = _WORD_RE.findall(before)[-4:] + _WORD_RE.findall(after)[:2]
    stems = {_stem(word) for word in words if len(word) >= 2}
    return frozenset(stem for stem in stems if len(stem) >= 2)


def _prepare_answer_text(answer: str) -> str:
    """Убрать эхо вопроса и служебные заголовки справки перед разбором."""
    text = answer or ''
    text = _QUESTION_ECHO_RE.sub('', text)
    text = _SECTION_HEADER_RE.sub('', text)
    return text


def extract_numeric_claims(text: str) -> list[NumericClaim]:
    """Извлечь числовые утверждения из текста (числа, единицы, даты)."""
    text = text or ''
    if not text:
        return []
    blocked = [match.span() for match in _CITATION_RE.finditer(text)]
    blocked.extend(match.span() for match in _FACT_REF_RE.finditer(text))
    blocked.extend(
        match.span('num') for match in _LIST_MARKER_RE.finditer(text)
    )
    for pattern in _REFERENCE_PATTERNS:
        blocked.extend(match.span() for match in pattern.finditer(text))
    claims: list[NumericClaim] = []
    for match in _TOKEN_RE.finditer(text):
        start, end = match.span()
        if any(left <= start < right for left, right in blocked):
            continue
        citations = _citations_for_claim(text, start, end)
        fact_refs = _fact_refs_for_claim(text, start, end)
        date_raw = match.group('date')
        if date_raw is not None:
            claims.append(NumericClaim(
                raw=date_raw, value=_canonical_date(date_raw), unit='',
                start=start, end=end, citations=citations, kind='date',
                fact_refs=fact_refs,
            ))
            continue
        time_raw = match.group('time')
        if time_raw is not None:
            claims.append(NumericClaim(
                raw=time_raw, value=_canonical_time(time_raw), unit='',
                start=start, end=end, citations=citations, kind='time',
                fact_refs=fact_refs,
            ))
            continue
        raw = match.group('num')
        unit, glued = _unit_after(text, end)
        if glued and not unit:
            # Число, слитое с неизвестным словом, — идентификатор (9f3a, 5G).
            continue
        value = _canonical_number(match.group('value'))
        if unit == '' and re.fullmatch(r'(?:19|20)\d{2}', raw):
            # Отдельный год (без единицы) — не числовое утверждение (M-3).
            continue
        claims.append(NumericClaim(
            raw=raw, value=value, unit=unit, start=start, end=end,
            citations=citations, fact_refs=fact_refs,
        ))
    return claims


class _AllowedNumbers:
    """Разрешённый корпус чисел: значение → множество единиц."""

    __slots__ = ('units',)

    def __init__(self) -> None:
        self.units: dict[str, set[str]] = {}

    def add(self, value: str, unit: str) -> None:
        self.units.setdefault(value, set()).add(normalize_unit(unit))

    def add_text(self, text) -> None:
        if text is None:
            return
        for claim in extract_numeric_claims(str(text)):
            self.add(claim.value, claim.unit)

    def knows_value(self, value: str) -> bool:
        return value in self.units

    def confirms(self, claim: NumericClaim) -> bool:
        """Строгое сравнение значения и единицы (см. политику модуля)."""
        units = self.units.get(claim.value)
        if units is None:
            return False
        if claim.unit:
            return claim.unit in units
        if '' in units:
            return True
        # Счётная единица — классификатор, не размерность: утверждение без
        # единицы («Просрочено: 2») допустимо для счётного факта.
        return any(unit in _COUNT_UNITS for unit in units)


def _source_corpus(source: dict) -> _AllowedNumbers:
    """Числовой корпус источника — только текст фрагмента.

    Метаданные (``page``, ``section_code``, ``document_title``) и
    ``score`` доказательством числа с единицей не являются (B-2).
    """
    corpus = _AllowedNumbers()
    text = source.get('text')
    if text not in (None, ''):
        corpus.add_text(str(text))
    return corpus


def _numeric_fact_pair(fact: dict) -> tuple[str, str] | None:
    """(каноническое значение, каноническая единица) числового факта.

    Свободный текст ``kind='text'`` и нечисловые значения числом не
    считаются и доказательством быть не могут.
    """
    if str(fact.get('kind', 'count')).lower() == 'text':
        return None
    value = fact.get('value')
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    if not re.fullmatch(r'[-−]?\d+(?:[.,]\d+)?', text):
        return None
    return _canonical_number(text), normalize_unit(str(fact.get('unit', '')))


# Слова id факта → слова-роли (синонимы подписи факта).
_ID_ROLE_WORDS = {
    'tasks': ('задача',),
    'pairs': ('пара',),
    'total': ('всего', 'итого', 'общий'),
    'overdue': ('просрочено',),
    'in_progress': ('в работе', 'выполняется'),
    'done': ('завершено', 'выполнено'),
    'rework': ('доработка',),
    'wait': ('пауза',),
    'hidden': ('скрыто', 'сверх', 'лимит'),
    'new': ('новое',),
    'open': ('открыто',),
    'progress': ('в работе',),
    'review': ('проверка',),
    'closed': ('закрыто',),
    'rejected': ('отклонено',),
    'discussion': ('обсуждение',),
    'cancelled': ('аннулировано',),
    'assignee': ('ответственный',),
}


def _id_role_stems(fact_id: str) -> set[str]:
    stems: set[str] = set()
    for token in re.split(r'[._]', fact_id.lower()):
        for phrase in _ID_ROLE_WORDS.get(token, ()):
            for word in _WORD_RE.findall(phrase):
                stem = _stem(word)
                if len(stem) >= 2:
                    stems.add(stem)
    return stems


def _role_stems(fact: dict, fact_id: str) -> frozenset[str]:
    stems = {
        _stem(word) for word in _WORD_RE.findall(str(fact.get('label', '')))
    }
    stems = {stem for stem in stems if len(stem) >= 2}
    stems |= _id_role_stems(fact_id)
    return frozenset(stems)


def _family(fact_id: str) -> str:
    return fact_id.rsplit('.', 1)[0] if '.' in fact_id else fact_id


class _FactIndex:
    """Числовые факты: значения/единицы + роли подписи для привязки (B-1)."""

    __slots__ = ('by_id', 'pairs', 'roles', 'discriminative')

    def __init__(self, facts: list[dict]) -> None:
        self.by_id: dict[str, dict] = {}
        for fact in facts:
            fid = str(fact.get('id', '') or '')
            if fid and fid not in self.by_id:
                self.by_id[fid] = fact
        self.pairs: dict[str, tuple[str, str]] = {}
        self.roles: dict[str, frozenset[str]] = {}
        for fid, fact in self.by_id.items():
            pair = _numeric_fact_pair(fact)
            if pair is not None:
                self.pairs[fid] = pair
                self.roles[fid] = _role_stems(fact, fid)
        families: dict[str, set[str]] = {}
        for fid in self.roles:
            families.setdefault(_family(fid), set()).add(fid)
        self.discriminative: dict[str, frozenset[str]] = {}
        for fid, role in self.roles.items():
            others: set[str] = set()
            for other in families[_family(fid)]:
                if other != fid:
                    others |= self.roles[other]
            self.discriminative[fid] = frozenset(role - others)

    def subject_matches(self, fid: str, subject: frozenset[str]) -> bool:
        """Субъект утверждения не противоречит подписи факта (B-1).

        Если у факта есть отличительные слова подписи (не общие с другими
        фактами той же группы), субъект обязан содержать хотя бы одно из
        них: «Всего задач: 5 [matrix.tasks.obsolete]» и «Задач: 5
        [matrix.tasks.overdue]» при total=overdue=5 отклоняются. Факт без
        отличительных слов (единственный в группе) принимается, если
        субъект не указывает на отличительные слова другого факта.
        """
        if not subject:
            return True
        role = self.roles[fid]
        if subject & self.discriminative[fid]:
            return True
        foreign: set[str] = set()
        for other, distinctive in self.discriminative.items():
            if other != fid:
                foreign |= distinctive
        foreign -= role
        if subject & foreign:
            return False
        return not self.discriminative[fid]


def _units_compatible(claim_unit: str, fact_unit: str) -> bool:
    if claim_unit == fact_unit:
        return True
    if claim_unit == '' and fact_unit in _COUNT_UNITS:
        return True
    return False


def verify_numeric_claims(
    answer: str,
    *,
    sources: list[dict] | None = None,
    facts: list[dict] | None = None,
    question: str = '',
    facts_index: int | None = None,
) -> dict:
    """Сверить числовые утверждения ответа с фактами и источниками.

    ``sources`` — источники ответа (нумерация [1]..[N] как в промпте);
    ``facts`` — типизированные структурированные факты (id/value/unit);
    ``facts_index`` — номер блока фактов в контексте промпта (если блок
    вставлен). Политика привязки: утверждение подтверждается только по
    явной ссылке ``[fact.id]`` (id существует, факт числовой, значение и
    единица совпадают именно с ним, субъект не противоречит подписи) или
    по числовой цитате ``[N]`` на источник, текст которого содержит это
    число с той же единицей. Ссылка ``[N]`` на блок фактов без id числа не
    подтверждает; число без ссылки — не подтверждено. ``question``
    оставлен для совместимости сигнатуры и доказательством НЕ является.
    """
    del question  # M-2: текст вопроса пользователя — не доказательство.
    sources = list(sources or [])
    facts = list(facts or [])
    source_corpora = [
        (f'source:{index}', _source_corpus(source))
        for index, source in enumerate(sources, start=1)
    ]
    index_of_facts = _FactIndex(facts)
    text = _prepare_answer_text(answer)

    checks: list[dict] = []
    violations: list[dict] = []
    for claim in extract_numeric_claims(text):
        matched: list[str] = []
        reason = ''
        if claim.fact_refs:
            subject = _subject_stems(text, claim.start, claim.end)
            unknown = False
            non_numeric = False
            value_mismatch = False
            unit_mismatch = False
            subject_mismatch = False
            for ref in claim.fact_refs:
                if ref not in index_of_facts.by_id:
                    unknown = True
                    continue
                pair = index_of_facts.pairs.get(ref)
                if pair is None:
                    non_numeric = True
                    continue
                value, unit = pair
                if value != claim.value:
                    value_mismatch = True
                    continue
                if not _units_compatible(claim.unit, unit):
                    unit_mismatch = True
                    continue
                if not index_of_facts.subject_matches(ref, subject):
                    subject_mismatch = True
                    continue
                matched.append(f'fact:{ref}')
            if not matched:
                if unknown:
                    reason = 'ссылка на несуществующий факт'
                elif non_numeric:
                    reason = 'ссылка на факт без числового значения'
                elif value_mismatch:
                    reason = 'значение не совпадает с указанным фактом'
                elif unit_mismatch:
                    reason = 'единица числа не совпадает с фактом'
                elif subject_mismatch:
                    reason = 'утверждение не соответствует указанному факту'
                else:
                    reason = 'значение не совпадает с указанным фактом'
        elif claim.citations:
            block_only = False
            missing_ref = False
            unit_mismatch = False
            for ref in claim.citations:
                if 1 <= ref <= len(source_corpora):
                    corpus = source_corpora[ref - 1][1]
                    if corpus.confirms(claim):
                        matched.append(f'source:{ref}')
                    elif corpus.knows_value(claim.value):
                        unit_mismatch = True
                elif facts_index is not None and ref == facts_index:
                    # Ссылка на весь блок фактов без id конкретного факта
                    # число не подтверждает (B-1/M-1).
                    block_only = True
                else:
                    missing_ref = True
            if not matched:
                if unit_mismatch:
                    reason = 'единица числа не совпадает с источником'
                elif block_only:
                    reason = 'ссылка на блок фактов без id факта'
                elif missing_ref or not source_corpora:
                    reason = 'число не найдено в цитируемом источнике'
                else:
                    reason = 'число не найдено в цитируемом источнике'
        else:
            reason = 'число не привязано к факту или источнику'

        confirmed = bool(matched)
        if confirmed:
            reason = ''
        entry = {
            'token': claim.raw,
            'value': claim.value,
            'unit': claim.unit,
            'kind': claim.kind,
            'confirmed': confirmed,
            'matched': matched,
            'citations': list(claim.citations),
            'fact_refs': list(claim.fact_refs),
            'reason': reason,
        }
        checks.append(entry)
        if not confirmed:
            violations.append(entry)

    if not checks:
        status = 'no_numbers'
    elif violations:
        status = 'unverified'
    else:
        status = 'verified'
    return {
        'policy': RAG_NUMBERS_POLICY,
        'ok': not violations,
        'status': status,
        'checked': len(checks),
        'claims': checks,
        'violations': violations,
    }


def unverified_numbers_answer(violations: list[dict]) -> str:
    """Явное предупреждение вместо ответа с неподтверждёнными числами."""
    tokens: list[str] = []
    for item in violations or []:
        token = str(item.get('token', '')).strip()
        if token and token not in tokens:
            tokens.append(token)
    shown = ', '.join(tokens[:10])
    suffix = ' и др.' if len(tokens) > 10 else ''
    detail = f' ({shown}{suffix})' if shown else ''
    return (
        f'{RAG_UNVERIFIED_NUMBERS_NOTICE}{detail}. '
        'Ответ ИИ с неподтверждёнными числами не выдан как подтверждённый: '
        'сверьтесь с первичными источниками или уточните вопрос.'
    )


def render_facts_block(header: str, facts: list[dict]) -> str:
    """Рендер типизированных фактов в промпт: построчный JSON с id/value.

    Свободный текст «сводки» с числами больше не передаётся: модель видит
    каждое число только как значение ``value`` факта с идентификатором
    ``id`` и источником ``source`` — по этим же фактам ответ проверяется.
    """
    if not facts:
        return ''
    lines = [f'{header}:']
    for fact in facts:
        lines.append(json.dumps({
            'id': fact.get('id', ''),
            'label': fact.get('label', ''),
            'value': fact.get('value', ''),
            'unit': fact.get('unit', ''),
            'source': fact.get('source', ''),
            'kind': fact.get('kind', 'count'),
        }, ensure_ascii=False))
    return '\n'.join(lines)
