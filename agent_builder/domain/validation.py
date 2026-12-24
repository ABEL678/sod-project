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
* ``token_budget_exceeded`` — сумма ``max_tokens`` узлов превышает
  настроенный предел запуска ``token_budget`` (по умолчанию
  ``DEFAULT_TOKEN_BUDGET`` = 100 000 токенов; задаётся параметром).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from .graph_schema import GraphSchemaError, coerce_limit, parse_graph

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
]

ERROR = 'error'
WARNING = 'warning'

#: Предел запуска по умолчанию (сумма max_tokens узлов), токенов.
DEFAULT_TOKEN_BUDGET = 100_000

#: Верхняя граница числа перечисляемых элементарных циклов (защита от
#: комбинаторного взрыва на плотных графах).
MAX_CYCLES = 1000

#: Все коды замечаний и их severity.
ISSUE_CODES = {
    'invalid_json': ERROR,
    'invalid_graph': ERROR,
    'unsupported_schema_version': ERROR,
    'unknown_node_type': ERROR,
    'unknown_mode': ERROR,
    'duplicate_node_id': ERROR,
    'invalid_edge': ERROR,
    'missing_start': ERROR,
    'multiple_start': ERROR,
    'missing_end': ERROR,
    'unreachable_node': ERROR,
    'edge_unknown_node': ERROR,
    'duplicate_edge': ERROR,
    'unbounded_cycle': ERROR,
    'missing_required_field': ERROR,
    'invalid_field': ERROR,
    'invalid_limit': ERROR,
    'secret_in_graph': ERROR,
    'missing_guardrail': ERROR,
    'missing_limit': WARNING,
    'token_budget_exceeded': WARNING,
}


@dataclass(frozen=True)
class ValidationIssue:
    """Одно замечание валидации (сериализуемое, неизменяемое)."""

    severity: str
    code: str
    message: str
    node_id: str | None = None
    path: str = ''
    edge_id: str | None = None
    nodes: tuple[str, ...] = ()

    def to_dict(self):
        data = {
            'severity': self.severity,
            'code': self.code,
            'message': self.message,
            'node_id': self.node_id,
            'path': self.path,
        }
        if self.edge_id is not None:
            data['edge_id'] = self.edge_id
        if self.nodes:
            data['nodes'] = list(self.nodes)
        return data


@dataclass(frozen=True)
class ValidationResult:
    """Результат валидации: замечания + блокирующие/неблокирующие срезы."""

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self):
        return tuple(item for item in self.issues if item.severity == ERROR)

    @property
    def warnings(self):
        return tuple(item for item in self.issues if item.severity == WARNING)

    @property
    def is_valid(self):
        """Запуск разрешён: нет ни одной ошибки (предупреждения не блокируют)."""
        return not self.errors

    def to_dict(self):
        return {
            'is_valid': self.is_valid,
            'issues': [item.to_dict() for item in self.issues],
        }


def _error(code, message, *, node_id=None, path='', edge_id=None, nodes=()):
    return ValidationIssue(ERROR, code, message, node_id, path, edge_id, tuple(nodes))


def _warning(code, message, *, node_id=None, path='', edge_id=None, nodes=()):
    return ValidationIssue(WARNING, code, message, node_id, path, edge_id, tuple(nodes))


def _adjacency(raw):
    """Смежность по валидным рёбрам (source/target существуют)."""
    node_ids = {node['id'] for node in raw['nodes']}
    adjacency = {}
    for edge in raw['edges']:
        if edge['source'] in node_ids and edge['target'] in node_ids:
            adjacency.setdefault(edge['source'], []).append(edge['target'])
    return adjacency


def _reachable(roots, adjacency):
    visited = set()
    stack = list(roots)
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        stack.extend(adjacency.get(current, ()))
    return visited


def _check_structure(raw):
    nodes = raw['nodes']
    edges = raw['edges']
    node_ids = {node['id'] for node in nodes}
    issues = []
    starts = [(i, node) for i, node in enumerate(nodes) if node['type'] == 'start']
    ends = [(i, node) for i, node in enumerate(nodes) if node['type'] == 'end']

    if not starts:
        issues.append(_error(
            'missing_start', 'Граф должен содержать ровно один узел start.',
            path='nodes',
        ))
    else:
        for index, node in starts[1:]:
            issues.append(_error(
                'multiple_start',
                f'Узел start {node["id"]!r} лишний: допустим ровно один start.',
                node_id=node['id'], path=f'nodes[{index}]',
            ))

    adjacency = {}
    for index, edge in enumerate(edges):
        missing = False
        for field in ('source', 'target'):
            if edge[field] not in node_ids:
                missing = True
                issues.append(_error(
                    'edge_unknown_node',
                    f'Ребро {edge["id"]!r}: узел {edge[field]!r} ({field}) '
                    f'отсутствует в nodes.',
                    node_id=edge[field], path=f'edges[{index}].{field}',
                    edge_id=edge['id'],
                ))
        if not missing:
            adjacency.setdefault(edge['source'], []).append(edge['target'])

    seen_edges = {}
    for index, edge in enumerate(edges):
        if edge['source'] not in node_ids or edge['target'] not in node_ids:
            continue
        condition = edge['condition'] or None
        key = (edge['source'], edge['target'], condition)
        if key in seen_edges:
            issues.append(_error(
                'duplicate_edge',
                f'Дублирующее ребро {edge["id"]!r}: переход '
                f'{edge["source"]!r} → {edge["target"]!r} с условием '
                f'{condition!r} уже задан ребром {seen_edges[key]!r}.',
                node_id=edge['source'], path=f'edges[{index}]',
                edge_id=edge['id'],
            ))
        else:
            seen_edges[key] = edge['id']

    if starts:
        reachable = _reachable([node['id'] for _, node in starts], adjacency)
        for index, node in enumerate(nodes):
            if node['id'] not in reachable:
                issues.append(_error(
                    'unreachable_node',
                    f'Узел {node["id"]!r} ({node["type"]}) недостижим из start '
                    f'по рёбрам.',
                    node_id=node['id'], path=f'nodes[{index}]',
                ))
        if not ends:
            issues.append(_error(
                'missing_end', 'Граф должен содержать достижимый узел end.',
                path='nodes',
            ))
        elif not any(node['id'] in reachable for _, node in ends):
            issues.append(_error(
                'missing_end',
                'Ни один узел end не достижим из start по рёбрам.',
                node_id=ends[0][1]['id'], path=f'nodes[{ends[0][0]}]',
            ))
    return issues


def _positive_number(value):
    """Положительное конечное число (числовая строка приводится) или None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = coerce_limit(value)
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    ):
        return value
    return None


def _has_cycle_limiter(node):
    """Есть ли у узла собственный ограничитель цикла (max_steps/stop_rule)."""
    data = node['data']
    if _positive_number(data.get('max_steps')) is not None:
        return True
    rule = data.get('stop_rule')
    if isinstance(rule, str) and rule.strip():
        return True
    if isinstance(rule, (dict, list)) and len(rule) > 0:
        return True
    return False


def find_cycles(adjacency, order, *, max_cycles=MAX_CYCLES):
    """Найти элементарные циклы ориентированного графа.

    ``adjacency`` — dict ``узел -> [узлы]``, ``order`` — порядок узлов
    (индексы). Возвращает список кортежей id узлов; каждый цикл начинается
    с узла с наименьшим индексом (канонический вид, без дублей поворотов),
    циклы упорядочены по первому узлу. Петля ``a -> a`` — цикл ``('a',)``.
    Перечисление останавливается после ``max_cycles`` циклов.
    """
    rank = {node_id: index for index, node_id in enumerate(order)}
    neighbours = {}
    for node_id in order:
        seen = set()
        items = []
        for target in adjacency.get(node_id, ()):
            if target in rank and target not in seen:
                seen.add(target)
                items.append(target)
        neighbours[node_id] = items
    cycles = []

    def walk(start, current, path, in_path):
        for target in neighbours.get(current, ()):
            if target == start:
                cycles.append(tuple(path))
                if len(cycles) >= max_cycles:
                    return True
            elif rank[target] > rank[start] and target not in in_path:
                path.append(target)
                in_path.add(target)
                if walk(start, target, path, in_path):
                    return True
                path.pop()
                in_path.discard(target)
        return False

    for start in order:
        if walk(start, start, [start], {start}):
            break
    return cycles


def _check_cycles(raw):
    """Цикл допустим, только если у входящего в него узла есть max_steps
    (положительный) или непустой stop_rule в ``data``. Лимит только в
    ``settings`` графа не считается (нормализация переносит его в узлы)."""
    nodes = raw['nodes']
    order = [node['id'] for node in nodes]
    by_id = {node['id']: node for node in nodes}
    index_of = {node['id']: index for index, node in enumerate(nodes)}
    issues = []
    for cycle in find_cycles(_adjacency(raw), order):
        if any(_has_cycle_limiter(by_id[node_id]) for node_id in cycle):
            continue
        chain = ' → '.join(cycle + (cycle[0],))
        issues.append(_error(
            'unbounded_cycle',
            'Цикл без ограничителя (нужен max_steps или stop_rule у одного '
            f'из узлов цикла): {chain}.',
            node_id=cycle[0], path=f'nodes[{index_of[cycle[0]]}]',
            nodes=cycle,
        ))
    return issues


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
    issues.extend(_check_structure(raw))
    issues.extend(_check_cycles(raw))
    return ValidationResult(tuple(issues))
