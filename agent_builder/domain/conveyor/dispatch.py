"""Гварды и слоты диспетчера конвейера ИИ-задач (шаг 3.1).

Чистый домен без ORM: проверка наличия узла ``verification`` в графе и
расчёт числа задач, которые можно стартовать в текущем тике по лимиту
параллельности. Никаких обращений к БД и сети.
"""

from __future__ import annotations

__all__ = ['graph_has_verification_node', 'dispatch_plan']

VERIFICATION_NODE_TYPE = 'verification'


def graph_has_verification_node(graph_json) -> bool:
    """Есть ли в ``graph_json['nodes']`` узел с ``type == 'verification'``.

    Толерантность к битой форме (fail-closed): не ``dict``, нет ``nodes``,
    ``nodes`` не список или элемент не ``dict`` → ``False``.

    Замечание: тип узла ``verification`` в схеме графа сейчас НЕ существует
    (change ``result-verification-independent-check`` не применён) — функция
    честно вернёт ``False`` для любого валидного графа; это и есть
    спроектированный fail-closed до применения change.
    """
    if not isinstance(graph_json, dict):
        return False
    nodes = graph_json.get('nodes')
    if not isinstance(nodes, list):
        return False
    for node in nodes:
        if isinstance(node, dict) and node.get('type') == VERIFICATION_NODE_TYPE:
            return True
    return False


def dispatch_plan(pending_count: int, occupied_slots: int, max_parallel: int) -> int:
    """Сколько задач стартовать сейчас: ``max(0, min(pending, max_parallel - occupied))``.

    Отрицательный зазор (занятых слотов больше лимита) → 0: новые задачи не
    стартуют, пока слоты не освободятся.
    """
    pending = max(int(pending_count or 0), 0)
    occupied = max(int(occupied_slots or 0), 0)
    limit = int(max_parallel or 0)
    free = limit - occupied
    if free <= 0:
        return 0
    return min(pending, free)
