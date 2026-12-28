"""Каноническая схема агентного графа ``schema_version: 1`` и нормализация.

Модуль чистый (только stdlib): без Django, БД и сети. Это контракт между
редактором (React Flow), валидатором, интерпретатором и трассой.

Формат документа графа (канонический JSON)::

    {
      "schema_version": 1,
      "id": "<str>|null",            # идентификатор сохранённого графа
      "name": "<str>",               # человекочитаемое имя
      "mode": "workflow" | "agent" | "multi-agent",
      "nodes": [
        {"id": "<уникальный str>", "type": "<тип узла>", "data": {...},
         "position": {"x": <число>, "y": <число>}   # необязательно
        }
      ],
      "edges": [
        {"id": "<str>", "source": "<id узла>", "target": "<id узла>",
         "condition": "<str>|null", "label": "<str>|null"}
      ],
      "settings": { ...лимиты графа... }
    }

Типы узлов (``NODE_TYPES``): ``start``, ``llm``, ``tool``, ``router``,
``memory``, ``guardrail``, ``human-in-the-loop``, ``end``.

Контракт ``data`` по типам узлов
--------------------------------
Общие поля лимитов (после нормализации присутствуют у каждого узла)::

    max_steps: int > 0      # лимит шагов (важен для циклов и режима agent)
    max_tokens: int > 0     # лимит токенов на узел
    timeout_ms: int > 0     # таймаут узла, мс
    retries: int > 0        # число повторов (только для идемпотентных tool)

``start``
    Полей не требует. Точка входа; ровно один узел на граф.
``llm``
    ``model`` (str, непустая; валидатор требует явно — см. владельца),
    ``prompt`` (str, непустая), необязательно ``system_prompt`` (str),
    ``output_schema`` (dict — JSON Schema структурированного ответа),
    ``tools`` (list[str] — имена доступных инструментов; в режиме ``agent``
    обязателен, список может быть пустым), ``temperature`` (число 0..2),
    ``max_steps`` (для режима ``agent``), в режиме ``multi-agent`` —
    ``handoffs`` (list[{"target": "<id узла>", "port": "<str>",
    "label": "<str>", "condition": "<str>"} | "<id узла>"] — объявленные
    порты передачи работы).
``tool``
    ``tool_name`` (str, непустая), ``input_schema`` (dict — JSON Schema
    аргументов), флаги ``dangerous`` (bool, по умолчанию false),
    ``requires_approval`` (bool, по умолчанию false), ``idempotent`` (bool,
    по умолчанию false), необязательно ``config`` (dict — только имена
    переменных окружения/идентификаторы конфигураций, не секреты).
``router``
    Условия перехода: ``condition`` на исходящих рёбрах и/или
    ``conditions`` (list[str]) в ``data``; нужно хотя бы одно условие.
    Необязательно ``default_edge`` (id ребра по умолчанию).
``memory``
    ``key`` (str, непустая — ключ/пространство памяти), необязательно
    ``operation``: ``read`` (по умолчанию) | ``write`` | ``append``.
``guardrail``
    Правило проверки: ``rule`` (str, непустая: имя правила или regex) или
    ``rules`` (list[str], непустой список). Необязательно ``stage``:
    ``input`` (по умолчанию) | ``output`` | ``tool``, ``action``:
    ``block`` (по умолчанию) | ``mask``.
``human-in-the-loop``
    ``message`` (str, непустая — что показывается человеку), необязательно
    ``approval_timeout_ms`` (число > 0), ``options`` (list[str]).
``end``
    Полей не требует. Терминальный узел; хотя бы один end должен быть
    достижим из start.

Лимиты графа (``settings``)
----------------------------
``max_steps``, ``max_tokens``, ``timeout_ms``, ``retries``, ``max_handoffs``
(положительные числа; ``retries`` — по требованию ТЗ тоже > 0),
``max_cost`` (число > 0 | null — денежный предел, по умолчанию не задан) и
``stop_rule`` (str | dict | null — правило остановки цикла). Значения по
умолчанию — ``LIMIT_DEFAULTS``: max_steps=20, max_tokens=100000,
timeout_ms=60000, retries=1, max_handoffs=5, max_cost=null, stop_rule=null.
Значение узла переопределяет значение графа; отсутствующее значение узла
заполняется эффективным значением графа (после подстановки дефолтов).

Нормализация (``normalize_graph``)
----------------------------------
* проверяет форму документа (``GraphSchemaError`` с ``code``/``message``/
  ``path``/``node_id``/``edge_id``); неизвестные тип узла и режим — отказ
  с перечнем допустимых значений; неподдерживаемая версия схемы — отказ с
  перечнем поддерживаемых версий;
* приводит числовые лимиты к int (``"30000"`` → ``30000``, ``5.0`` → ``5``);
  нечисловые значения не «чинит» — их отклонит валидатор (``invalid_limit``);
* подставляет дефолты лимитов в ``settings`` и в ``data`` каждого узла,
  флаги ``tool`` (dangerous/requires_approval/idempotent → false);
* возвращает новый канонический dict, исходный объект не изменяется.

Валидатор проверяет ИСХОДНЫЙ граф (до нормализации): отсутствие лимита —
предупреждение ``missing_limit``, а не ошибка. Нормализацию выполняют
сохранение/запуск.
"""

from __future__ import annotations

import copy
import math

__all__ = [
    'SCHEMA_VERSION',
    'SUPPORTED_SCHEMA_VERSIONS',
    'NODE_TYPES',
    'GRAPH_MODES',
    'LIMIT_KEYS',
    'NODE_LIMIT_KEYS',
    'SETTINGS_KEYS',
    'NODE_COMMON_DATA_KEYS',
    'NODE_DATA_KEYS',
    'LIMIT_DEFAULTS',
    'NODE_TYPE_DEFAULTS',
    'GraphSchemaError',
    'coerce_limit',
    'parse_graph',
    'normalize_graph',
    'resolve_limits',
    'project_known_graph',
]

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = (SCHEMA_VERSION,)

NODE_TYPES = (
    'start',
    'llm',
    'tool',
    'router',
    'memory',
    'guardrail',
    'human-in-the-loop',
    'end',
)
GRAPH_MODES = ('workflow', 'agent', 'multi-agent')

#: Ключи лимитов графа (settings).
LIMIT_KEYS = ('max_steps', 'max_tokens', 'timeout_ms', 'retries', 'max_handoffs')
#: Ключи лимитов, которые наследуются/переопределяются в data узла.
NODE_LIMIT_KEYS = ('max_steps', 'max_tokens', 'timeout_ms', 'retries')

#: Безопасные значения по умолчанию для исполнения (``retries`` > 0, т.к.
#: ТЗ требует положительности всех лимитов; max_cost/stop_rule — не заданы).
DEFAULT_MAX_STEPS = 20
DEFAULT_MAX_TOKENS = 100_000
DEFAULT_TIMEOUT_MS = 60_000
DEFAULT_RETRIES = 1
DEFAULT_MAX_HANDOFFS = 5

LIMIT_DEFAULTS = {
    'max_steps': DEFAULT_MAX_STEPS,
    'max_tokens': DEFAULT_MAX_TOKENS,
    'timeout_ms': DEFAULT_TIMEOUT_MS,
    'retries': DEFAULT_RETRIES,
    'max_handoffs': DEFAULT_MAX_HANDOFFS,
    'max_cost': None,
    'stop_rule': None,
}

#: Дополнительные поля settings, не являющиеся числовыми лимитами.
SETTINGS_KEYS = LIMIT_KEYS + ('max_cost', 'stop_rule')

#: Общие ключи data узла: допустимы у ВСЕХ типов узлов, включая start/end
#: (нормализация материализует лимиты в каждом узле).
NODE_COMMON_DATA_KEYS = NODE_LIMIT_KEYS + ('stop_rule',)

#: Исчерпывающая карта известных ключей data по типам узлов (для unknown_key).
NODE_DATA_KEYS = {
    'start': frozenset(NODE_COMMON_DATA_KEYS),
    'llm': frozenset(NODE_COMMON_DATA_KEYS + (
        'model', 'prompt', 'system_prompt', 'output_schema', 'tools',
        'temperature', 'handoffs',
    )),
    'tool': frozenset(NODE_COMMON_DATA_KEYS + (
        'tool_name', 'input_schema', 'dangerous', 'requires_approval',
        'idempotent', 'config', 'arguments',
    )),
    'router': frozenset(NODE_COMMON_DATA_KEYS + (
        'conditions', 'default_edge',
    )),
    'memory': frozenset(NODE_COMMON_DATA_KEYS + ('key', 'operation')),
    'guardrail': frozenset(NODE_COMMON_DATA_KEYS + (
        'rule', 'rules', 'stage', 'action', 'max_length',
        'forbidden_patterns', 'allowed_tools', 'injection_defense',
    )),
    'human-in-the-loop': frozenset(NODE_COMMON_DATA_KEYS + (
        'message', 'approval_timeout_ms', 'options',
    )),
    'end': frozenset(NODE_COMMON_DATA_KEYS),
}

#: Дефолты data по типу узла (подставляются при нормализации).
NODE_TYPE_DEFAULTS = {
    'tool': {'dangerous': False, 'requires_approval': False, 'idempotent': False},
    'memory': {'operation': 'read'},
    'guardrail': {'stage': 'input', 'action': 'block'},
}


class GraphSchemaError(ValueError):
    """Нарушение канонической схемы графа (неизвестный тип/режим/версия и т.п.).

    Атрибуты: ``code`` (машинный код), ``message`` (понятный текст),
    ``path`` (путь к полю, напр. ``nodes[2].type``), ``node_id``, ``edge_id``.
    """

    def __init__(self, code, message, *, node_id=None, path='', edge_id=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.node_id = node_id
        self.path = path
        self.edge_id = edge_id


def coerce_limit(value):
    """Привести значение лимита к int, если это возможно.

    ``bool`` не считается числом; ``float`` с целой частью и числовая
    строка (``"30000"``, ``"-1"``) приводятся к int, дробная числовая
    строка (``"1.5"``) — к float; всё остальное возвращается как есть —
    такие значения отклонит валидатор.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        return value
    if isinstance(value, str):
        text = value.strip()
        if text:
            body = text[1:] if text[0] in '+-' else text
            if body.isdigit():
                return int(text)
            try:
                number = float(text)
            except ValueError:
                return value
            if math.isfinite(number):
                return int(number) if number.is_integer() else number
    return value


def _is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _parse_version(value):
    if value is None:
        return SCHEMA_VERSION
    if isinstance(value, bool):
        version = None
    elif isinstance(value, int):
        version = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        version = int(value)
    elif isinstance(value, str):
        text = value.strip()
        body = text[1:] if text[:1] in ('+', '-') else text
        version = int(text) if text and body.isdigit() else None
    else:
        version = None
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        supported = ', '.join(str(item) for item in SUPPORTED_SCHEMA_VERSIONS)
        raise GraphSchemaError(
            'unsupported_schema_version',
            f'Неподдерживаемая версия схемы графа: {value!r}. '
            f'Поддерживаемые версии: {supported}.',
            path='schema_version',
        )
    return version


def _parse_position(value, index, node_id):
    if not isinstance(value, dict) or not all(
        _is_number(value.get(axis)) for axis in ('x', 'y')
    ):
        raise GraphSchemaError(
            'invalid_graph',
            'position узла должен быть объектом {"x": число, "y": число}.',
            node_id=node_id,
            path=f'nodes[{index}].position',
        )
    return {
        axis: int(value[axis])
        if isinstance(value[axis], float) and value[axis].is_integer()
        else value[axis]
        for axis in ('x', 'y')
    }


def _parse_node(raw, index, seen_ids):
    if not isinstance(raw, dict):
        raise GraphSchemaError(
            'invalid_graph', 'Узел должен быть JSON-объектом.',
            path=f'nodes[{index}]',
        )
    node_id = raw.get('id')
    if not isinstance(node_id, str) or not node_id.strip():
        raise GraphSchemaError(
            'invalid_graph', 'Узел должен иметь непустой строковый id.',
            path=f'nodes[{index}].id',
        )
    if node_id in seen_ids:
        raise GraphSchemaError(
            'duplicate_node_id',
            f'Узел с id {node_id!r} объявлен повторно.',
            node_id=node_id, path=f'nodes[{index}].id',
        )
    seen_ids.add(node_id)
    node_type = raw.get('type')
    if not isinstance(node_type, str) or node_type not in NODE_TYPES:
        allowed = ', '.join(NODE_TYPES)
        raise GraphSchemaError(
            'unknown_node_type',
            f'Узел {node_id!r}: неизвестный тип {node_type!r}. '
            f'Допустимые типы: {allowed}.',
            node_id=node_id, path=f'nodes[{index}].type',
        )
    data = raw.get('data')
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise GraphSchemaError(
            'invalid_graph', 'data узла должен быть JSON-объектом.',
            node_id=node_id, path=f'nodes[{index}].data',
        )
    node = {'id': node_id, 'type': node_type, 'data': copy.deepcopy(data)}
    if 'position' in raw and raw['position'] is not None:
        node['position'] = _parse_position(raw['position'], index, node_id)
    return node


def _parse_edge(raw, index):
    if not isinstance(raw, dict):
        raise GraphSchemaError(
            'invalid_edge', 'Ребро должно быть JSON-объектом.',
            path=f'edges[{index}]',
        )
    edge_id = raw.get('id')
    if not isinstance(edge_id, str) or not edge_id.strip():
        raise GraphSchemaError(
            'invalid_edge', 'Ребро должно иметь непустой строковый id.',
            path=f'edges[{index}].id',
        )
    edge = {'id': edge_id}
    for field in ('source', 'target'):
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip():
            raise GraphSchemaError(
                'invalid_edge',
                f'Ребро {edge_id!r}: поле {field} должно быть непустой строкой.',
                edge_id=edge_id, path=f'edges[{index}].{field}',
            )
        edge[field] = value
    for field in ('condition', 'label'):
        value = raw.get(field)
        if value is not None and not isinstance(value, str):
            raise GraphSchemaError(
                'invalid_edge',
                f'Ребро {edge_id!r}: поле {field} должно быть строкой или null.',
                edge_id=edge_id, path=f'edges[{index}].{field}',
            )
        edge[field] = value.strip() or None if value is not None else None
    return edge


def parse_graph(graph):
    """Разобрать и проверить форму графа БЕЗ подстановки дефолтов.

    Возвращает словарь из канонических полей: ``schema_version``, ``id``,
    ``name``, ``mode``, ``nodes`` (id/type/data/position?), ``edges``
    (id/source/target/condition/label) и ``settings`` (явно заданные
    известные ключи; неизвестные ключи-расширения ``settings`` сохраняются
    копией; неизвестные ключи ``data`` узлов также сохраняются копией).
    Неизвестные поля верхнего уровня отбрасываются. При нарушении формы
    выбрасывает
    :class:`GraphSchemaError`. Используется валидатором (проверяет исходный
    граф) и :func:`normalize_graph`.
    """
    if not isinstance(graph, dict):
        raise GraphSchemaError(
            'invalid_graph', 'Граф должен быть JSON-объектом (dict).',
        )
    version = _parse_version(graph.get('schema_version'))
    graph_id = graph.get('id')
    if graph_id is not None and not isinstance(graph_id, str):
        raise GraphSchemaError(
            'invalid_graph', 'Поле id графа должно быть строкой или null.',
            path='id',
        )
    name = graph.get('name')
    if name is None:
        name = ''
    if not isinstance(name, str):
        raise GraphSchemaError(
            'invalid_graph', 'Поле name графа должно быть строкой.',
            path='name',
        )
    mode_raw = graph.get('mode')
    if mode_raw is None or (isinstance(mode_raw, str) and not mode_raw.strip()):
        mode_raw = 'workflow'
    if not isinstance(mode_raw, str) or mode_raw.strip().lower() not in GRAPH_MODES:
        allowed = ', '.join(GRAPH_MODES)
        raise GraphSchemaError(
            'unknown_mode',
            f'Неизвестный режим графа: {mode_raw!r}. '
            f'Допустимые режимы: {allowed}.',
            path='mode',
        )
    mode = mode_raw.strip().lower()
    settings_raw = graph.get('settings')
    if settings_raw is None:
        settings_raw = {}
    if not isinstance(settings_raw, dict):
        raise GraphSchemaError(
            'invalid_graph', 'Поле settings графа должно быть JSON-объектом.',
            path='settings',
        )
    settings = {}
    for key, value in settings_raw.items():
        if key in SETTINGS_KEYS:
            if value is not None:
                settings[key] = copy.deepcopy(value)
        else:
            # Неизвестные ключи-расширения settings сохраняются (валидатор
            # предупредит unknown_key, ключ в JSON остаётся).
            settings[key] = copy.deepcopy(value)
    nodes_raw = graph.get('nodes')
    if not isinstance(nodes_raw, list):
        raise GraphSchemaError(
            'invalid_graph', 'Поле nodes графа должно быть списком.',
            path='nodes',
        )
    edges_raw = graph.get('edges')
    if not isinstance(edges_raw, list):
        raise GraphSchemaError(
            'invalid_graph', 'Поле edges графа должно быть списком.',
            path='edges',
        )
    seen_ids = set()
    nodes = [
        _parse_node(raw, index, seen_ids)
        for index, raw in enumerate(nodes_raw)
    ]
    edges = [_parse_edge(raw, index) for index, raw in enumerate(edges_raw)]
    return {
        'schema_version': version,
        'id': graph_id,
        'name': name,
        'mode': mode,
        'nodes': nodes,
        'edges': edges,
        'settings': settings,
    }


def _normalize_stop_rule(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (dict, list)):
        return copy.deepcopy(value)
    return value


def normalize_graph(graph):
    """Вернуть канонический граф с подставленными безопасными дефолтами.

    * ``settings`` получает все ключи ``SETTINGS_KEYS`` (лимиты — из
      ``LIMIT_DEFAULTS``, ``max_cost``/``stop_rule`` — ``None``);
    * ``data`` каждого узла получает ``NODE_LIMIT_KEYS``: явное значение
      узла сохраняется (с приведением к int), отсутствующее — заполняется
      эффективным значением графа (после дефолтов);
    * ``data`` узлов ``tool`` получает флаги ``dangerous``,
      ``requires_approval``, ``idempotent`` (по умолчанию false), ``memory``
      — ``operation='read'``, ``guardrail`` — ``stage='input'``,
      ``action='block'``;
    * ``schema_version`` приводится к поддерживаемому int.

    Исходный объект не изменяется. При нарушении формы выбрасывает
    :class:`GraphSchemaError`.
    """
    parsed = parse_graph(graph)
    # Неизвестные ключи-расширения settings сохраняются; известные — получают
    # приведение и дефолты ниже.
    settings = copy.deepcopy(parsed['settings'])
    for key in LIMIT_KEYS:
        value = parsed['settings'].get(key)
        settings[key] = (
            coerce_limit(value) if value is not None else LIMIT_DEFAULTS[key]
        )
    max_cost = parsed['settings'].get('max_cost')
    settings['max_cost'] = coerce_limit(max_cost) if max_cost is not None else None
    settings['stop_rule'] = _normalize_stop_rule(parsed['settings'].get('stop_rule'))

    nodes = []
    for node in parsed['nodes']:
        data = node['data']
        for key, value in NODE_TYPE_DEFAULTS.get(node['type'], {}).items():
            data.setdefault(key, value)
        for key in NODE_LIMIT_KEYS:
            if key in data and data[key] is not None:
                data[key] = coerce_limit(data[key])
            else:
                data[key] = settings[key]
        if data.get('approval_timeout_ms') is not None:
            data['approval_timeout_ms'] = coerce_limit(data['approval_timeout_ms'])
        normalized_node = {'id': node['id'], 'type': node['type'], 'data': data}
        if 'position' in node:
            normalized_node['position'] = node['position']
        nodes.append(normalized_node)

    return {
        'schema_version': SCHEMA_VERSION,
        'id': parsed['id'],
        'name': parsed['name'],
        'mode': parsed['mode'],
        'nodes': nodes,
        'edges': parsed['edges'],
        'settings': settings,
    }


def resolve_limits(graph, node_id):
    """Эффективные лимиты узла ``node_id`` нормализованного графа.

    Возвращает dict с ключами ``NODE_LIMIT_KEYS``: значение узла
    переопределяет значение графа; ``None`` — узел не найден.
    """
    settings = graph.get('settings') or {}
    for node in graph.get('nodes') or []:
        if node.get('id') == node_id:
            data = node.get('data') or {}
            resolved = {}
            for key in NODE_LIMIT_KEYS:
                value = data.get(key)
                resolved[key] = value if value is not None else settings.get(key)
            return resolved
    return None


def project_known_graph(graph):
    """Проекция документа графа на известные ключи (для сравнения шаблонов).

    Убирает неизвестные ключи ``settings`` и ``data`` узлов (расширения
    остаются в самом графе, но не должны мешать узнаванию шаблона должности).
    Исходный объект не изменяется; не-словарь возвращается как есть.
    """
    if not isinstance(graph, dict):
        return graph
    result = copy.deepcopy(graph)
    settings = result.get('settings')
    if isinstance(settings, dict):
        result['settings'] = {
            key: value for key, value in settings.items()
            if key in SETTINGS_KEYS
        }
    nodes = result.get('nodes')
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            data = node.get('data')
            known = NODE_DATA_KEYS.get(node.get('type'))
            if isinstance(data, dict) and known is not None:
                node['data'] = {
                    key: value for key, value in data.items()
                    if key in known
                }
    return result
