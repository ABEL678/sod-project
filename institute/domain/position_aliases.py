"""Алиасы кодов должностей: прод-код kept-должности ↔ канонический slug v2.

12 kept-должностей прода остаются со своими прод-кодами (решение владельца:
выдачи/графы/политики не переносятся), но матрица навыков v2, каталог и
рантайм адресуют должности каноническими slug-ами (``architect``,
``vk-engineer``, …). Слой алиасов даёт обратное соответствие, чтобы обе
формы кода понимались одинаково.

Источник — ``openspec/changes/institute-agent-skills/mapping-v2.md`` §1
(строки «kept»). Предшественники объединённых/переименованной должностей
(``АР-ЧЕРТ-01``, ``КР-РАСЧ-01``, ``ОВ-РАСЧ-01``, ``ПРОВ-АРХ-01``,
``ПРОВ-РАСЧ-01``, ``КР-КОНСТР-01``) в алиасы НЕ входят: канонические
``drafter``/``calculator``/``reviewer``/``structural-engineer`` заведены в
реестре отдельными должностями (пилотная активация 27.12.2026).
"""

from __future__ import annotations

#: Канонический slug v2 → прод-код kept-должности (12 пар).
PROD_CODE_BY_CANONICAL: dict[str, str] = {
    'assistant-gip': 'GIP-ASIST-01',
    'brigade-dispatcher': 'GIP-DISP-01',
    'architect': 'АР-АРХ-01',
    'independent-verifier': 'ВЕРИФ-01',
    'vk-engineer': 'ВК-ИНЖ-01',
    'genplan-engineer': 'ГП-ИНЖ-01',
    'limit-control': 'КВОТ-01',
    'normcontrol': 'НКОНТР-01',
    'ov-engineer': 'ОВ-ИНЖ-02',
    'ss-engineer': 'СС-ИНЖ-01',
    'external-expertise': 'ЭКСП-01',
    'eom-engineer': 'ЭОМ-ИНЖ-01',
}

#: Прод-код kept-должности → канонический slug v2.
CANONICAL_BY_PROD_CODE: dict[str, str] = {
    prod: canonical for canonical, prod in PROD_CODE_BY_CANONICAL.items()
}

_CANONICAL_BY_FOLD = {
    code.casefold(): canonical for code, canonical in CANONICAL_BY_PROD_CODE.items()
}


def canonical_position_code(code) -> str:
    """Любая форма кода → канонический slug v2; неизвестный код не меняется."""
    text = str(code or '').strip()
    if not text:
        return ''
    direct = CANONICAL_BY_PROD_CODE.get(text)
    if direct is not None:
        return direct
    return _CANONICAL_BY_FOLD.get(text.casefold(), text)


def prod_position_code(code) -> str:
    """Канонический slug v2 → прод-код kept-должности ('' если не алиас)."""
    return PROD_CODE_BY_CANONICAL.get(canonical_position_code(code), '')


def position_code_variants(code) -> tuple[str, ...]:
    """Все формы кода должности (исходная, каноническая, прод-код kept)."""
    text = str(code or '').strip()
    if not text:
        return ()
    canonical = canonical_position_code(text)
    prod = PROD_CODE_BY_CANONICAL.get(canonical, '')
    variants = [text]
    for value in (canonical, prod):
        if value and value not in variants:
            variants.append(value)
    return tuple(variants)


def is_kept_alias(code) -> bool:
    """Является ли код (в любой форме) одной из 12 kept-должностей."""
    canonical = canonical_position_code(code)
    return canonical in PROD_CODE_BY_CANONICAL


def find_position(code):
    """Найти ``Position`` по любой форме кода должности (v2 slug или прод-код).

    Kept-должности прода не переименовываются: их ``Position.code`` — прод-код
    (``АР-АРХ-01``), а каталог/рантайм адресуют slug (``architect``). Возвращает
    ``None``, если должности нет ни в одной форме.
    """
    from institute.domain.models import Position

    variants = position_code_variants(code)
    if not variants:
        return None
    found = {
        position.code: position
        for position in Position.objects.filter(code__in=list(variants))
    }
    for variant in variants:
        if variant in found:
            return found[variant]
    return None
