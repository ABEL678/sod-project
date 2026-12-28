"""Валидация агентного графа (чистый домен, без Django/БД/сети).

Публичная точка входа — :func:`validate_graph`. Валидатор проверяет
ИСХОДНЫЙ граф (до нормализации): отсутствие лимита — предупреждение, а не
ошибка. Результат детерминирован: порядок замечаний не зависит от порядка
обхода множеств (порядок узлов/рёбер/ключей фиксирован).

Формат замечания — :class:`ValidationIssue` (сериализуется в dict):
``severity`` (``error`` | ``warning``), ``code``, ``message``,
``node_id`` (id узла или ``None``), ``path`` (путь к полю: ``data.prompt``,
``settings.max_tokens``, ``edges[2]``, ``nodes[1]``, ``mode`` …).
Дополнительно (необязательные поля, выводятся только когда заданы):
``edge_id`` (id ребра для ``duplicate_edge``/``edge_unknown_node``) и
``nodes`` (кортеж id узлов цикла для ``unbounded_cycle``).

Коды ошибок (``severity: error`` — блокируют запуск):

* форма графа (из :class:`GraphSchemaError`): ``invalid_json``,
  ``invalid_graph``, ``unsupported_schema_version``, ``unknown_node_type``,
  ``unknown_mode``, ``duplicate_node_id``, ``invalid_edge``;
* топология: ``missing_start``, ``multiple_start``, ``missing_end``
  (нет узла end или ни один end не достижим из start), ``unreachable_node``,
  ``edge_unknown_node``, ``duplicate_edge``;
* циклы: ``unbounded_cycle`` (в ``nodes`` — список узлов цикла);
* параметры узлов: ``missing_required_field`` (``path`` — поле),
  ``invalid_field`` (неверный тип/значение поля), ``invalid_limit``;
* секреты: ``secret_in_graph``;
* ограждения: ``missing_guardrail``.

Коды предупреждений (``severity: warning`` — НЕ блокируют запуск):

* ``missing_limit`` — лимит не задан на графе (или у llm-узла режима
  ``agent`` нет max_steps) — сработают значения по умолчанию;
* ``token_budget_exceeded`` — сумма ``max_tokens`` llm-узлов превышает
  настроенный предел запуска ``token_budget`` (по умолчанию
  ``DEFAULT_TOKEN_BUDGET`` = 100 000 токенов; задаётся параметром).
"""

from __future__ import annotations

import json

from ..graph_schema import GraphSchemaError, parse_graph
from .fields import (
    check_guardrails,
    check_limits,
    check_required_fields,
    check_secrets,
)
from .issues import (
    ERROR,
    ISSUE_CODES,
    WARNING,
    ValidationIssue,
    ValidationResult,
    error as _error,
)
from .topology import MAX_CYCLES, check_cycles, check_structure, find_cycles
from .unknown import check_unknown_keys

__all__ = [
    'ERROR',
    'WARNING',
    'DEFAULT_TOKEN_BUDGET',
    'ISSUE_CODES',
    'MAX_CYCLES',
    'find_cycles',
    'ValidationIssue',
    'ValidationResult',
    'validate_graph',
    'check_unknown_keys',
]

#: Предел запуска по умолчанию (сумма max_tokens узлов), токенов.
DEFAULT_TOKEN_BUDGET = 100_000


def validate_graph(graph_json, *, token_budget=DEFAULT_TOKEN_BUDGET):
    """Проверить граф и вернуть :class:`ValidationResult`.

    ``graph_json`` — dict графа либо JSON-строка/bytes. ``token_budget`` —
    настроенный предел запуска (сумма ``max_tokens`` узлов); по умолчанию
    ``DEFAULT_TOKEN_BUDGET`` (100 000). Наличие хотя бы одной ошибки →
    ``result.is_valid is False`` (запуск блокируется); только
    предупреждения → ``is_valid is True``.
    """
    if (
        isinstance(token_budget, bool)
        or not isinstance(token_budget, (int, float))
        or token_budget <= 0
    ):
        raise ValueError('token_budget должен быть положительным числом')
    data = graph_json
    if isinstance(data, (bytes, bytearray)):
        try:
            data = data.decode('utf-8')
        except UnicodeDecodeError:
            return ValidationResult((_error(
                'invalid_json', 'Граф передан не в кодировке UTF-8.', path='',
            ),))
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError) as exc:
            return ValidationResult((_error(
                'invalid_json', f'Некорректный JSON графа: {exc}', path='',
            ),))
    try:
        raw = parse_graph(data)
    except GraphSchemaError as exc:
        return ValidationResult((_error(
            exc.code, exc.message, node_id=exc.node_id, path=exc.path,
            edge_id=exc.edge_id,
        ),))
    issues = []
    issues.extend(check_structure(raw))
    issues.extend(check_required_fields(raw))
    issues.extend(check_limits(raw, token_budget))
    issues.extend(check_unknown_keys(raw))
    issues.extend(check_secrets(raw))
    issues.extend(check_cycles(raw))
    issues.extend(check_guardrails(raw))
    return ValidationResult(tuple(issues))
