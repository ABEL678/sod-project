"""Структурные правила топологии графа и поиск циклов."""

from __future__ import annotations

import math

from ..graph_schema import coerce_limit
from .issues import error as _error

__all__ = ['MAX_CYCLES', 'adjacency', 'find_cycles', 'positive_number']

MAX_CYCLES = 1000


def adjacency(raw):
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


def check_structure(raw):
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


def positive_number(value):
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
    if positive_number(data.get('max_steps')) is not None:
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


def check_cycles(raw):
    """Цикл допустим, только если у входящего в него узла есть max_steps
    (положительный) или непустой stop_rule в ``data``. Лимит только в
    ``settings`` графа не считается (нормализация переносит его в узлы)."""
    nodes = raw['nodes']
    order = [node['id'] for node in nodes]
    by_id = {node['id']: node for node in nodes}
    index_of = {node['id']: index for index, node in enumerate(nodes)}
    issues = []
    for cycle in find_cycles(adjacency(raw), order):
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
