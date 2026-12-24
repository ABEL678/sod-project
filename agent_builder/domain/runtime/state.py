"""Состояние-чекпоинт запуска (шаг 5.2, design.md §7, §9).

Состояние — обычный JSON-сериализуемый ``dict`` (только ``str``-ключи,
значения — JSON-типы); он устойчив к ``json.dumps`` → ``json.loads`` и
сохраняется драйвером (волна 5B) в ``AgentRun.state`` после каждого шага.

Схема ``schema_version = 1``::

    {
      "schema_version": 1,
      "status": "queued|running|paused_human|succeeded|failed|cancelled|
                 budget_exceeded|guardrail_blocked",
      "mode": "workflow|agent|multi-agent",
      "graph_id": "<str>|null",
      "input": {...},                  # вход запуска (как передан)
      "output": {...},                 # итог/частичный итог (см. README)
      "vars": {...},                   # переменные: вход + данные узлов + ответы
      "messages": [{"role": "...", "content": "..."}],  # диалог агента
      "current_node": "<id>|null",     # узел следующего шага
      "steps": 0,                      # счётчик шагов (см. README)
      "handoffs": [{"from", "to", "port", "payload", "step"}],
      "budgets": {
        "tokens_in": 0, "tokens_out": 0, "tokens": 0,
        "cost": null | "<десятичная строка>",
        "elapsed_ms": 0, "llm_calls": 0, "tool_calls": 0,
        "node_tokens": {"<node_id>": 0}
      },
      "tool_results": [{"node_id", "tool_name", "ok", "output",
                        "error_code", "error_message", "duration_ms",
                        "attempts"}],    # output/сообщения маскированы
      "pending_human": null | {"node_id", "message", "options", "data",
                               "next_node", "requested_at_step",
                               "approval_timeout_ms"},
      "human_decisions": [{"node_id", "decision", "data", "actor", "comment"}],
      "memory": {...},                 # хранилище узлов memory
      "agent": null | {"node_id": "<id>", "iterations": <int>},
      "started": false,                # событие run.started уже отдано
      "error_code": "", "error_message": ""
    }

Служебные поля (сверх перечисленных в design.md): ``schema_version``,
``status``, ``mode``, ``graph_id``, ``memory``, ``agent``, ``started``,
``human_decisions``, ``error_code``, ``error_message``; ``steps`` — целое
число шагов; ``budgets.cost`` — строка (Decimal не JSON-сериализуем).
"""

from __future__ import annotations

import copy
import json

from ..graph_schema import SCHEMA_VERSION

__all__ = [
    'STATE_SCHEMA_VERSION',
    'REQUIRED_STATE_KEYS',
    'StateError',
    'initial_state',
    'state_to_json',
    'state_from_json',
    'restore_state',
]

STATE_SCHEMA_VERSION = SCHEMA_VERSION

REQUIRED_STATE_KEYS = (
    'schema_version',
    'status',
    'mode',
    'input',
    'output',
    'vars',
    'messages',
    'current_node',
    'steps',
    'handoffs',
    'budgets',
    'tool_results',
)


class StateError(ValueError):
    """Повреждённый чекпоинт состояния (не та схема/нет полей)."""


def initial_state(graph, start_node, input=None):
    """Начальное состояние запуска (статус ``queued``, ещё не запущен).

    Вход копируется в ``vars`` (если это словарь), чтобы условия и шаблоны
    промптов видели поля входа как переменные.
    """
    if input is None:
        input = {}
    state_input = copy.deepcopy(input)
    variables = copy.deepcopy(input) if isinstance(input, dict) else {}
    return {
        'schema_version': STATE_SCHEMA_VERSION,
        'status': 'queued',
        'mode': graph.get('mode') or 'workflow',
        'graph_id': graph.get('id'),
        'input': state_input,
        'output': {},
        'vars': variables,
        'messages': [],
        'current_node': start_node,
        'steps': 0,
        'handoffs': [],
        'budgets': {
            'tokens_in': 0,
            'tokens_out': 0,
            'tokens': 0,
            'cost': None,
            'elapsed_ms': 0,
            'llm_calls': 0,
            'tool_calls': 0,
            'node_tokens': {},
        },
        'tool_results': [],
        'pending_human': None,
        'human_decisions': [],
        'memory': {},
        'agent': None,
        'started': False,
        'error_code': '',
        'error_message': '',
    }


def state_to_json(state):
    """Сериализовать состояние в JSON-строку (для чекпоинта)."""
    return json.dumps(state, ensure_ascii=False, sort_keys=True, default=str)


def state_from_json(text):
    """Восстановить состояние из JSON-строки чекпоинта.

    Raises:
        StateError: не JSON, не объект, не та версия схемы или нет
            обязательных полей.
    """
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise StateError(f'Чекпоинт состояния не является JSON: {exc}') from exc
    if not isinstance(data, dict):
        raise StateError('Чекпоинт состояния должен быть JSON-объектом.')
    version = data.get('schema_version')
    if version != STATE_SCHEMA_VERSION:
        raise StateError(
            f'Неподдерживаемая версия состояния: {version!r}. '
            f'Ожидается {STATE_SCHEMA_VERSION}.',
        )
    missing = [key for key in REQUIRED_STATE_KEYS if key not in data]
    if missing:
        raise StateError(
            'В чекпоинте состояния отсутствуют поля: ' + ', '.join(missing) + '.',
        )
    return data


def restore_state(state):
    """Нормализовать чекпоинт: ``dict`` → глубокая копия, строка → разбор.

    ``dict`` проверяется на обязательные поля без потери дополнительных
    служебных ключей.
    """
    if isinstance(state, str):
        return state_from_json(state)
    if not isinstance(state, dict):
        raise StateError('Состояние должно быть dict или JSON-строкой.')
    version = state.get('schema_version')
    if version != STATE_SCHEMA_VERSION:
        raise StateError(
            f'Неподдерживаемая версия состояния: {version!r}. '
            f'Ожидается {STATE_SCHEMA_VERSION}.',
        )
    missing = [key for key in REQUIRED_STATE_KEYS if key not in state]
    if missing:
        raise StateError(
            'В состоянии отсутствуют поля: ' + ', '.join(missing) + '.',
        )
    return copy.deepcopy(state)
