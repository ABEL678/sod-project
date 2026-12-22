"""Цитирование и реквизиты НТД (И3, FR-3/FR-5, S-12).

Чистый домен (без Django/ORM). Цитата — дословный фрагмент источника:
- каноническая форма для сверки и хэша — ``normalize_quote`` (пробелы и
  переводы строк схлопываются в один пробел, края обрезаются; регистр и
  знаки препинания сохраняются — цитата остаётся дословной);
- ``fragment_hash`` — SHA-256 от канонической цитаты (hex, 64 символа);
- ``ocr_confidence`` — уверенность OCR в [0, 1]; ``None`` = «нет данных»
  (цифровой текстовый слой, OCR не применялся).

Вывод о соответствии (статус «подтверждено» или «не подтверждено»)
невозможен без полной цитаты: дословный текст, реквизиты НТД (документ,
пункт, редакция), место (страница или раздел) и совпадающий хэш. Иначе —
только «недостаточно данных» (FR-5).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

#: Минимальная приемлемая уверенность OCR. Ниже порога фрагмент считается
#: шумным и ведёт к «недостаточно данных» (FR-5, FR-14).
OCR_CONFIDENCE_MIN = 0.8

_WS_RE = re.compile(r'\s+')


@dataclass(frozen=True)
class Citation:
    """Доказательная часть находки: цитата + реквизиты НТД + место + хэш."""

    quote: str = ''
    norm_document: str = ''
    norm_clause: str = ''
    norm_revision: str = ''
    page_number: int | None = None
    section: str = ''
    fragment_hash: str = ''
    ocr_confidence: float | None = None


def normalize_quote(text: str) -> str:
    """Каноническая форма цитаты: пробельные серии → один пробел, края обрезаны."""
    return _WS_RE.sub(' ', (text or '').replace('\u00a0', ' ')).strip()


def compute_fragment_hash(quote: str) -> str:
    """SHA-256 канонической цитаты (hex)."""
    return hashlib.sha256(normalize_quote(quote).encode('utf-8')).hexdigest()


def ocr_is_noisy(citation: Citation) -> bool:
    """Шумный OCR: уверенность известна и ниже порога; ``None`` — не OCR-шум."""
    return (
        citation.ocr_confidence is not None
        and citation.ocr_confidence < OCR_CONFIDENCE_MIN
    )


#: Код нарушения → (поле цитаты, сообщение для человека).
CITATION_PROBLEMS: dict[str, tuple[str, str]] = {
    'citation_quote_missing': (
        'quote', 'Не указана дословная цитата фрагмента (И3).',
    ),
    'citation_norm_document_missing': (
        'norm_document', 'Не указан документ НТД (реквизиты, И3).',
    ),
    'citation_norm_clause_missing': (
        'norm_clause', 'Не указан пункт НТД (реквизиты, И3).',
    ),
    'citation_norm_revision_missing': (
        'norm_revision', 'Не указана редакция НТД (реквизиты, И3).',
    ),
    'citation_location_missing': (
        'page_number/section',
        'Не указано место фрагмента: страница или раздел (И3).',
    ),
    'citation_hash_missing': (
        'fragment_hash', 'Не указан хэш фрагмента (И3).',
    ),
    'citation_hash_mismatch': (
        'fragment_hash',
        'Хэш фрагмента не совпадает с канонической формой цитаты (И3).',
    ),
}

CITATION_PROBLEM_CODES = tuple(CITATION_PROBLEMS)


def citation_problems(citation: Citation) -> list[str]:
    """Коды нарушений полноты цитаты (пустой список — цитата полна и целостна)."""
    problems: list[str] = []
    if not normalize_quote(citation.quote):
        problems.append('citation_quote_missing')
    if not (citation.norm_document or '').strip():
        problems.append('citation_norm_document_missing')
    if not (citation.norm_clause or '').strip():
        problems.append('citation_norm_clause_missing')
    if not (citation.norm_revision or '').strip():
        problems.append('citation_norm_revision_missing')
    has_page = citation.page_number is not None and citation.page_number > 0
    if not has_page and not (citation.section or '').strip():
        problems.append('citation_location_missing')
    if not (citation.fragment_hash or '').strip():
        problems.append('citation_hash_missing')
    elif normalize_quote(citation.quote) and (
        citation.fragment_hash.strip().lower() != compute_fragment_hash(citation.quote)
    ):
        problems.append('citation_hash_mismatch')
    return problems
