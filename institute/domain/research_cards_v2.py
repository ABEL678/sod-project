"""Загрузчик исследовательских карточек навыков института v2 (волна 4).

Черновики промптов 258 навыков реестра v2 наполняются реальным содержанием
карточек исследования, сданного в ``institute/data/research_v2/cards/``
(258 YAML, по одной на канонический код матрицы ``agent_skills.SKILL_CODES``).
Карточки — **read-only источник** для владельцев и аудита: модуль их только
читает, ничего не переписывает и не генерирует. Источник — открытые данные
(открытые редакции нормативных документов, отраслевые методики и т.п.);
карточки помечены ``readiness: draft`` и ``needs_owner_review: true``:
аттестация и выдача навыков остаются за человеком (И6, D-08/S-43a).

Загрузка детерминированная: файлы читаются в отсортированном порядке имён,
дубли кодов и пустые файлы — ошибка загрузки (fail-closed). Модуль чистый
(без Django/ORM), импортируется генератором реестра и тестами.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

__all__ = [
    'RESEARCH_DIR',
    'CARDS_DIR',
    'load_cards',
    'card_file_by_code',
    'cards_parity_issues',
]

#: Каталог исходников исследования в репозитории (read-only источник).
RESEARCH_DIR = Path(__file__).resolve().parent.parent / 'data' / 'research_v2'
#: Каталог YAML-карточек (258 файлов, имя файла = ``<code>.yaml``).
CARDS_DIR = RESEARCH_DIR / 'cards'


@lru_cache(maxsize=1)
def _load() -> tuple[dict[str, dict], dict[str, str]]:
    """Прочитать все карточки один раз: ``(по коду, по коду → имя файла)``."""
    cards: dict[str, dict] = {}
    files: dict[str, str] = {}
    if not CARDS_DIR.is_dir():
        raise RuntimeError(f'Каталог исследовательских карточек не найден: {CARDS_DIR}')
    for path in sorted(CARDS_DIR.glob('*.yaml')):
        document = yaml.safe_load(path.read_text(encoding='utf-8'))
        if not isinstance(document, dict):
            raise ValueError(f'Карточка {path.name}: корень не объект')
        code = str(document.get('code') or '').strip()
        if not code:
            raise ValueError(f'Карточка {path.name}: пустой код')
        if code in cards:
            raise ValueError(f'Карточка {path.name}: дубль кода {code!r}')
        cards[code] = document
        files[code] = path.name
    if not cards:
        raise RuntimeError(f'В каталоге карточек нет ни одного YAML: {CARDS_DIR}')
    return cards, files


def load_cards() -> dict[str, dict]:
    """Карточки по коду навыка (кэшированный, только чтение)."""
    return _load()[0]


def card_file_by_code() -> dict[str, str]:
    """Имя файла карточки в ``cards/`` по коду навыка."""
    return _load()[1]


def cards_parity_issues(skill_codes=()) -> list[str]:
    """Расхождения кодов карточек с канонической матрицей (пусто — паритет).

    ``skill_codes`` — канонические коды ``agent_skills.SKILL_CODES`` (передаётся
    вызывающим, чтобы модуль не импортировал матрицу — избегаем циклов).
    """
    cards = load_cards()
    expected = set(str(code) for code in skill_codes)
    actual = set(cards)
    issues = []
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing:
        issues.append(f'нет карточек для {len(missing)} кодов: {missing[:5]}')
    if extra:
        issues.append(f'лишние коды карточек: {len(extra)}: {extra[:5]}')
    return issues
