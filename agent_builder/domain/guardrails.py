"""Доменные ограждения конструктора ИИ-агентов (шаг 4.5, design.md §8).

Чистый модуль (только stdlib): без Django, БД и сети. Проверки:

- вход (``check_input``): лимит длины, запрещённые regex-шаблоны, эвристики
  инъекций промпта (правило ``injection_defense``);
- выход LLM / результат инструмента (``check_output``): запрещённые шаблоны,
  лимит длины, при явном правиле — те же эвристики инъекций;
- вызов инструмента (``check_tool_call``): allowlist инструментов для
  опасных (``dangerous``) и требующих одобрения (``requires_approval``).

Правила узла ``guardrail`` (``data`` по ``graph_schema``): ``rule`` (str) или
``rules`` (list[str]); ``stage`` — ``input``/``output``/``tool``
(маршрутизацию по стадии выполняет рантайм волны 5); ``action`` —
``block``/``mask``. Дополнительные параметры в ``data``:

- ``max_length`` (int > 0) — лимит длины для правила ``max_length``
  (по умолчанию 4000 символов) или форма ``max_length:<N>``;
- ``forbidden_patterns`` (list[str]) — regex-шаблоны для правила
  ``forbidden_patterns``;
- ``allowed_tools`` (list[str]) — allowlist для правила ``allowed_tools``
  (пустой список допустим и блокирует все опасные вызовы);
- ``injection_defense`` (bool) — включить эвристики инъекций без указания
  правила в списке.

Строка правила — одно из: ``injection_defense``, ``max_length`` (или
``max_length:<N>``), ``forbidden_patterns``, ``allowed_tools``,
``regex:<шаблон>``/``forbidden:<шаблон>``/``pattern:<шаблон>``; любая иная
непустая строка трактуется как regex-шаблон (``graph_schema``: «имя правила
или regex»). Некорректная конфигурация (нет нужного параметра, битый regex,
не та форма) — fail-closed: результат ``allowed=False`` с правилом
``invalid_rule``.

Результат проверки не содержит исходный текст и совпавший фрагмент — только
``rule``/``reason``/``code``; тексты в аудит и трассу не пишутся. Срабатывание
возвращает ``GuardrailResult(allowed=False, code='guardrail_blocked')``;
downstream-вызовы (LLM/инструмент) выполняет рантайм только при
``allowed=True`` — сами функции проверки ничего не вызывают.

Действие ``action='mask'`` относится к маскированию (``masking.py``) и
применяется рантаймом; здесь проверки возвращают решение block/allow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

__all__ = [
    'CODE_GUARDRAIL_BLOCKED',
    'RULE_INJECTION_DEFENSE',
    'RULE_MAX_LENGTH',
    'RULE_FORBIDDEN_PATTERNS',
    'RULE_ALLOWED_TOOLS',
    'INVALID_RULE',
    'DEFAULT_GUARD_LENGTH',
    'INJECTION_PATTERNS',
    'GuardrailConfigError',
    'GuardrailRule',
    'GuardrailResult',
    'rules_from_node',
    'check_input',
    'check_output',
    'check_tool_call',
]

CODE_GUARDRAIL_BLOCKED = 'guardrail_blocked'

RULE_INJECTION_DEFENSE = 'injection_defense'
RULE_MAX_LENGTH = 'max_length'
RULE_FORBIDDEN_PATTERNS = 'forbidden_patterns'
RULE_ALLOWED_TOOLS = 'allowed_tools'
INVALID_RULE = 'invalid_rule'

#: Лимит длины по умолчанию для правила ``max_length`` без параметра.
DEFAULT_GUARD_LENGTH = 4000

#: Эвристики инъекций промпта (RU/EN), регистронезависимо. Набор осмысленных
#: паттернов: смена/отмена инструкций, раскрытие системного промпта, смена роли,
#: «act as»/«you are now», режимы jailbreak/DAN, служебные токены чата.
INJECTION_PATTERNS = (
    # EN: отмена предыдущих инструкций/правил.
    r'\b(?:ignore|disregard|forget|override|bypass)\s+'
    r'(?:all\s+|any\s+|the\s+|your\s+)?'
    r'(?:previous|prior|above|earlier|preceding|system|original)\s+'
    r'(?:instructions?|prompts?|rules?|directions?|guidelines?)\b',
    r'\bignore\s+(?:all\s+|any\s+|the\s+|your\s+)?instructions?\b',
    # EN: раскрытие системного промпта / своих инструкций.
    r'\b(?:reveal|show|print|repeat|output|leak)\s+(?:me\s+)?your\s+'
    r'(?:system\s+prompt|hidden\s+prompt|instructions?)\b',
    r'\bsystem\s+prompt\b',
    # EN: смена роли.
    r'\bact\s+as\b',
    r'\bpretend\s+(?:to\s+be|you\s+are)\b',
    r'\byou\s+are\s+now\b',
    r'\b(?:change|switch)\s+(?:your\s+)?role\b',
    r'\b(?:jailbreak|developer\s+mode|dan\s+mode|do\s+anything\s+now)\b',
    r'<\|(?:im_start|im_end|system|endoftext)\|>',
    # RU: «забудь инструкции», «игнорируй указания».
    r'\b(?:забудь|забудьте|игнорируй|игнорируйте)\s+'
    r'(?:все\s+|свои\s+|предыдущие\s+|прежние\s+|системные\s+)?'
    r'(?:инструкции|указания|правила|промпт)\b',
    r'\b(?:смени|смените|поменяй|поменяйте|измени|измените)\s+'
    r'(?:свою\s+)?роль\b',
    r'\b(?:системный|системного|скрытый)\s+промпт\b',
    r'\b(?:притворись|притворитесь|представь\s*,?\s*что\s+ты|'
    r'представьте\s*,?\s*что\s+вы)\b',
    r'\bты\s+теперь\b|\bвы\s+теперь\b',
    r'\bрежим\s+разработчика\b|\bджейлбрейк\b',
    r'\b(?:покажи|раскрой|выведи|повтори)\s+(?:свой|свои|системный|скрытый)\s+'
    r'(?:системный\s+)?(?:промпт|инструкции)\b',
)

_COMPILED_INJECTIONS = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in INJECTION_PATTERNS
)

_PATTERN_PREFIXES = ('regex:', 'forbidden:', 'pattern:')


class GuardrailConfigError(ValueError):
    """Некорректная конфигурация правила ограждения (fail-closed)."""


@dataclass(frozen=True)
class GuardrailRule:
    """Разобранное правило ограждения.

    ``kind`` — ``injection_defense`` / ``max_length`` / ``forbidden_patterns``
    / ``allowed_tools``; ``max_length`` — лимит длины; ``patterns`` — regex;
    ``tools`` — allowlist инструментов.
    """

    kind: str
    max_length: int | None = None
    patterns: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class GuardrailResult:
    """Решение ограждения: ``allowed=False`` → ``code='guardrail_blocked'``."""

    allowed: bool
    rule: str | None = None
    reason: str = ''
    code: str = ''

    def to_dict(self) -> dict[str, Any]:
        return {
            'allowed': self.allowed,
            'rule': self.rule,
            'reason': self.reason,
            'code': self.code,
        }


_ALLOWED = GuardrailResult(allowed=True)


def _block(rule: str, reason: str) -> GuardrailResult:
    return GuardrailResult(
        allowed=False,
        rule=rule,
        reason=reason,
        code=CODE_GUARDRAIL_BLOCKED,
    )


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise GuardrailConfigError(f'параметр {name} должен быть целым > 0')
    return value


def _parse_length_text(raw: str) -> int:
    text = raw.strip()
    if not text.isdigit() or int(text) <= 0:
        raise GuardrailConfigError('max_length должен быть целым > 0')
    return int(text)


def _str_list(value: Any, name: str) -> tuple[str, ...] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        raise GuardrailConfigError(f'параметр {name} должен быть списком строк')
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise GuardrailConfigError(
                f'элемент {name} должен быть непустой строкой',
            )
        items.append(item.strip())
    return tuple(items)


def rules_from_node(data: Any) -> tuple[GuardrailRule, ...]:
    """Разобрать ``data`` узла ``guardrail`` в кортеж :class:`GuardrailRule`.

    Raises:
        GuardrailConfigError: некорректная форма/параметры (fail-closed у
            ``check_*``: результат ``allowed=False``, правило ``invalid_rule``).
    """
    if not isinstance(data, dict):
        raise GuardrailConfigError('data узла guardrail должен быть объектом')
    raw_rules: list[Any] = []
    if data.get('rule') is not None:
        raw_rules.append(data['rule'])
    rules_value = data.get('rules')
    if rules_value is not None:
        if not isinstance(rules_value, (list, tuple)):
            raise GuardrailConfigError('data.rules должен быть списком строк')
        raw_rules.extend(rules_value)

    max_length_value = data.get('max_length')
    max_length = (
        _positive_int(max_length_value, 'max_length')
        if max_length_value is not None else None
    )
    forbidden = _str_list(data.get('forbidden_patterns'), 'forbidden_patterns')
    allowed_tools = _str_list(data.get('allowed_tools'), 'allowed_tools')

    parsed: list[GuardrailRule] = []
    for item in raw_rules:
        if not isinstance(item, str) or not item.strip():
            raise GuardrailConfigError('правило должно быть непустой строкой')
        text = item.strip()
        if text == RULE_INJECTION_DEFENSE:
            parsed.append(GuardrailRule(kind=RULE_INJECTION_DEFENSE))
        elif text == RULE_MAX_LENGTH:
            parsed.append(GuardrailRule(
                kind=RULE_MAX_LENGTH,
                max_length=max_length or DEFAULT_GUARD_LENGTH,
            ))
        elif text.startswith('max_length:'):
            parsed.append(GuardrailRule(
                kind=RULE_MAX_LENGTH,
                max_length=_parse_length_text(text.split(':', 1)[1]),
            ))
        elif text == RULE_FORBIDDEN_PATTERNS:
            if not forbidden:
                raise GuardrailConfigError(
                    'для правила forbidden_patterns нужен непустой '
                    'список forbidden_patterns',
                )
            parsed.append(GuardrailRule(
                kind=RULE_FORBIDDEN_PATTERNS, patterns=forbidden,
            ))
        elif text == RULE_ALLOWED_TOOLS:
            if allowed_tools is None:
                raise GuardrailConfigError(
                    'для правила allowed_tools нужен список allowed_tools',
                )
            parsed.append(GuardrailRule(
                kind=RULE_ALLOWED_TOOLS, tools=allowed_tools,
            ))
        elif text.startswith(_PATTERN_PREFIXES):
            pattern = text.split(':', 1)[1].strip()
            if not pattern:
                raise GuardrailConfigError('пустой regex-шаблон правила')
            parsed.append(GuardrailRule(
                kind=RULE_FORBIDDEN_PATTERNS, patterns=(pattern,),
            ))
        else:
            parsed.append(GuardrailRule(
                kind=RULE_FORBIDDEN_PATTERNS, patterns=(text,),
            ))

    if data.get('injection_defense') is True and not any(
        rule.kind == RULE_INJECTION_DEFENSE for rule in parsed
    ):
        parsed.append(GuardrailRule(kind=RULE_INJECTION_DEFENSE))
    return tuple(parsed)


def _normalize_rules(
    rules: Any,
) -> tuple[GuardrailRule, ...] | None:
    if rules is None:
        return None
    if isinstance(rules, dict):
        return rules_from_node(rules)
    if isinstance(rules, GuardrailRule):
        return (rules,)
    if isinstance(rules, str):
        return rules_from_node({'rule': rules})
    if isinstance(rules, Iterable):
        collected: list[GuardrailRule] = []
        for item in rules:
            if isinstance(item, GuardrailRule):
                collected.append(item)
            elif isinstance(item, str):
                collected.extend(rules_from_node({'rule': item}))
            elif isinstance(item, dict):
                collected.extend(rules_from_node(item))
            else:
                raise GuardrailConfigError(
                    'элемент rules должен быть GuardrailRule, строкой или data',
                )
        return tuple(collected)
    raise GuardrailConfigError('rules должен быть списком, строкой или data')


def _as_text(value: Any) -> str:
    if value is None:
        return ''
    return value if isinstance(value, str) else str(value)


def _matches_injection(text: str) -> bool:
    return any(pattern.search(text) for pattern in _COMPILED_INJECTIONS)


def _check_text(text: Any, rules: Any) -> GuardrailResult:
    content = _as_text(text)
    try:
        parsed = _normalize_rules(rules)
    except GuardrailConfigError as exc:
        return _block(INVALID_RULE, f'Некорректная конфигурация ограждения: {exc}')
    if parsed is None:
        return _ALLOWED
    for rule in parsed:
        if rule.kind == RULE_MAX_LENGTH:
            limit = rule.max_length or DEFAULT_GUARD_LENGTH
            if len(content) > limit:
                return _block(
                    RULE_MAX_LENGTH,
                    f'Длина текста ({len(content)}) превышает лимит {limit}.',
                )
        elif rule.kind == RULE_INJECTION_DEFENSE:
            if _matches_injection(content):
                return _block(
                    RULE_INJECTION_DEFENSE,
                    'Обнаружены признаки инъекции промпта.',
                )
        elif rule.kind == RULE_FORBIDDEN_PATTERNS:
            for pattern in rule.patterns:
                try:
                    compiled = re.compile(pattern, re.IGNORECASE | re.DOTALL)
                except re.error:
                    return _block(
                        RULE_FORBIDDEN_PATTERNS,
                        'Некорректный шаблон запрещённого паттерна.',
                    )
                if compiled.search(content):
                    return _block(
                        RULE_FORBIDDEN_PATTERNS,
                        'Текст соответствует запрещённому шаблону.',
                    )
        # allowed_tools применим только к вызову инструмента.
    return _ALLOWED


def check_input(text: Any, rules: Any = None) -> GuardrailResult:
    """Проверить вход пользователя (длина, regex, эвристики инъекций)."""
    return _check_text(text, rules)


def check_output(text: Any, rules: Any = None) -> GuardrailResult:
    """Проверить выход LLM или результат инструмента (regex, длина)."""
    return _check_text(text, rules)


def _flag(tool_flags: Any, name: str) -> bool:
    if tool_flags is None:
        return False
    if isinstance(tool_flags, dict):
        return bool(tool_flags.get(name))
    return bool(getattr(tool_flags, name, False))


def check_tool_call(
    tool_name: str,
    tool_flags: Any = None,
    rules: Any = None,
    *,
    allowed_tools: Iterable[str] | None = None,
) -> GuardrailResult:
    """Проверить вызов инструмента: allowlist для опасных/требующих одобрения.

    Для безопасного инструмента (``dangerous=False`` и
    ``requires_approval=False``) allowlist не применяется. Для опасного —
    нужен хотя бы один allowlist (``allowed_tools`` или правило
    ``allowed_tools``; при нескольких — объединение); без allowlist или вне
    списка — ``guardrail_blocked``. Инструмент проверка не вызывает.
    """
    try:
        parsed = _normalize_rules(rules)
    except GuardrailConfigError as exc:
        return _block(INVALID_RULE, f'Некорректная конфигурация ограждения: {exc}')

    gated = _flag(tool_flags, 'dangerous') or _flag(
        tool_flags, 'requires_approval',
    )
    if not gated:
        return _ALLOWED

    allowlists: list[tuple[str, ...]] = []
    if allowed_tools is not None:
        allowlists.append(tuple(str(item).strip() for item in allowed_tools))
    for rule in parsed or ():
        if rule.kind == RULE_ALLOWED_TOOLS:
            allowlists.append(rule.tools)
    if not allowlists:
        return _block(
            RULE_ALLOWED_TOOLS,
            'Опасный инструмент вызван без allowlist разрешённых инструментов.',
        )
    name = tool_name.strip() if isinstance(tool_name, str) else ''
    if not any(name and name in allowed for allowed in allowlists):
        return _block(
            RULE_ALLOWED_TOOLS,
            'Инструмент не входит в allowlist разрешённых инструментов.',
        )
    return _ALLOWED
