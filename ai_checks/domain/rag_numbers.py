"""Детерминированная сверка числовых утверждений RAG-ответа (S-23, FR-11).

Модуль чистый: никакого I/O, БД и LLM. На вход — текст ответа модели,
разрешённые структурированные факты (значения типизированных фактов
«Матрицы заданий») и цитаты источников; на выход — вердикт по каждому
числовому утверждению с привязкой к тому, где число подтверждено.

Политика ``RAG_NUMBERS_POLICY = 'strict'``: числовое утверждение ответа
подтверждено, только если его значение встречается в разрешённом корпусе —
в поле ``value`` типизированного факта, в тексте/метаданных цитируемого
источника или в самом вопросе пользователя. Если в ответе есть число без
подтверждения (или единица противоречит источнику, или число не найдено
в цитируемом источнике) — ответ НЕ отдаётся как подтверждённый:
``ai_checks.domain.services.rag_answer`` заменяет его на явное
предупреждение ``unverified_numbers_answer(...)`` и пишет запись в лог.

Разбор числа «разумный», без NLP: поддерживаются разделители тысяч
(пробел, неразрывный пробел), десятичная запятая/точка, знак, проценты,
единицы измерения (в т.ч. слитные «250кВт»), диапазоны («10–15 мм» —
два числа), даты и время. Числа внутри идентификаторов («ОВ-01»,
«9f3a», «5G»), ссылки-цитаты ``[N]`` и нумерация строк списка «1.»
числовыми утверждениями не считаются.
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
)


def normalize_unit(unit: str) -> str:
    """Каноническая форма единицы: нижний регистр, ²→2, ³→3, °C→°с."""
    text = (unit or '').strip().lower()
    text = text.replace('²', '2').replace('³', '3').replace('ё', 'е')
    text = text.rstrip('.')
    if text == '°c':
        text = '°с'
    return text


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
_LIST_MARKER_RE = re.compile(
    r'^[ \t]*(?:[-*•]\s*)?(?P<num>\d{1,2})[.)]\s', re.MULTILINE,
)
_UNIT_AFTER_RE = re.compile(
    r'[ \t\u00a0\u202f\u2009]*(?P<u>%|‰|°\s?[A-Za-zА-Яа-яЁё]?'
    r'|[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9²³]*)',
)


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


def extract_numeric_claims(text: str) -> list[NumericClaim]:
    """Извлечь числовые утверждения из текста (числа, единицы, даты)."""
    text = text or ''
    if not text:
        return []
    blocked = [match.span() for match in _CITATION_RE.finditer(text)]
    blocked.extend(
        match.span('num') for match in _LIST_MARKER_RE.finditer(text)
    )
    claims: list[NumericClaim] = []
    for match in _TOKEN_RE.finditer(text):
        start, end = match.span()
        if any(left <= start < right for left, right in blocked):
            continue
        citations = _citations_for_claim(text, start, end)
        date_raw = match.group('date')
        if date_raw is not None:
            claims.append(NumericClaim(
                raw=date_raw, value=_canonical_date(date_raw), unit='',
                start=start, end=end, citations=citations, kind='date',
            ))
            continue
        time_raw = match.group('time')
        if time_raw is not None:
            claims.append(NumericClaim(
                raw=time_raw, value=_canonical_time(time_raw), unit='',
                start=start, end=end, citations=citations, kind='time',
            ))
            continue
        raw = match.group('num')
        unit, glued = _unit_after(text, end)
        if glued and not unit:
            # Число, слитое с неизвестным словом, — идентификатор (9f3a, 5G).
            continue
        claims.append(NumericClaim(
            raw=raw, value=_canonical_number(match.group('value')),
            unit=unit, start=start, end=end, citations=citations,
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
        units = self.units.get(claim.value)
        if units is None:
            return False
        if claim.unit == '':
            return True
        return claim.unit in units or '' in units


def _source_corpus(source: dict) -> _AllowedNumbers:
    corpus = _AllowedNumbers()
    for key in ('document_title', 'section_code', 'page', 'text'):
        value = source.get(key)
        if value not in (None, ''):
            corpus.add_text(value)
    return corpus


def _fact_corpus(fact: dict) -> _AllowedNumbers:
    corpus = _AllowedNumbers()
    corpus.add_text(fact.get('value', ''))
    return corpus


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
    вставлен), чтобы цитата ``[N]`` на него разрешала числа фактов.
    Если у числа есть цитата ``[N]`` — оно должно найтись именно в этом
    источнике (или в блоке фактов). Без цитаты — в любом разрешённом
    корпусе: источники, факты, вопрос пользователя.
    """
    sources = list(sources or [])
    facts = list(facts or [])
    source_corpora = [
        (f'source:{index}', _source_corpus(source))
        for index, source in enumerate(sources, start=1)
    ]
    fact_corpora = [
        (f'fact:{fact.get("id", "")}', _fact_corpus(fact))
        for fact in facts
    ]
    question_corpus = None
    if question:
        corpus = _AllowedNumbers()
        corpus.add_text(question)
        question_corpus = ('question', corpus)

    checks: list[dict] = []
    violations: list[dict] = []
    for claim in extract_numeric_claims(answer):
        candidates: list[tuple[str, _AllowedNumbers]] = []
        if claim.citations:
            for ref in claim.citations:
                if 1 <= ref <= len(sources):
                    candidates.append(source_corpora[ref - 1])
                elif facts_index is not None and ref == facts_index:
                    candidates.extend(fact_corpora)
                # Ссылка на несуществующий источник ничего не подтверждает.
        else:
            candidates.extend(source_corpora)
            candidates.extend(fact_corpora)
            if question_corpus is not None:
                candidates.append(question_corpus)

        matched = [
            label for label, corpus in candidates if corpus.confirms(claim)
        ]
        confirmed = bool(matched)
        reason = ''
        if not confirmed:
            if any(
                corpus.knows_value(claim.value)
                for _label, corpus in candidates
            ):
                reason = 'единица числа не совпадает с источником'
            elif claim.citations:
                reason = 'число не найдено в цитируемом источнике'
            else:
                reason = 'число отсутствует в фактах и источниках'
        entry = {
            'token': claim.raw,
            'value': claim.value,
            'unit': claim.unit,
            'kind': claim.kind,
            'confirmed': confirmed,
            'matched': matched,
            'citations': list(claim.citations),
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
