"""Обязательные поля узлов, лимиты и бюджеты, секреты, ограждения."""

from __future__ import annotations

import re

from ..graph_schema import DEFAULT_MAX_STEPS, LIMIT_DEFAULTS
from .issues import error as _error, warning as _warning
from .topology import adjacency as _adjacency
from .topology import positive_number

__all__ = [
    'check_required_fields', 'check_limits', 'check_secrets',
    'check_guardrails', 'MEMORY_OPERATIONS', 'GUARDRAIL_STAGES',
    'GUARDRAIL_ACTIONS', 'NODE_LIMIT_CHECK_KEYS', 'REQUIRED_SETTINGS_LIMITS',
]

MEMORY_OPERATIONS = ('read', 'write', 'append')
GUARDRAIL_STAGES = ('input', 'output', 'tool')
GUARDRAIL_ACTIONS = ('block', 'mask')
NODE_LIMIT_CHECK_KEYS = ('max_steps', 'max_tokens', 'timeout_ms', 'retries',
                         'approval_timeout_ms')
REQUIRED_SETTINGS_LIMITS = ('max_steps', 'max_tokens', 'timeout_ms', 'retries')

SECRET_KEY_WORDS = frozenset({
    'token', 'secret', 'secrets', 'password', 'passwd', 'pwd', 'credential',
    'credentials', 'authorization', 'apikey', 'bearer',
})
SECRET_KEY_PAIRS = frozenset({('api', 'key'), ('private', 'key')})
ENV_REFERENCE_RE = re.compile(
    r'^(\$\{[A-Z_][A-Z0-9_]*\}|\$[A-Z_][A-Z0-9_]*|env:[A-Z_][A-Z0-9_]*)$',
)
SECRET_VALUE_PATTERNS = (
    re.compile(r'Bearer\s+[A-Za-z0-9._\-]{8,}', re.IGNORECASE),
    re.compile(r'gAAAA[A-Za-z0-9_\-=]{10,}'),
    re.compile(r'sk-[A-Za-z0-9_\-]{10,}'),
    re.compile(r'eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}'),
)


def _non_empty_str(value):
    return isinstance(value, str) and bool(value.strip())


def check_required_fields(raw):
    issues = []
    mode = raw['mode']
    outgoing = {}
    for edge in raw['edges']:
        outgoing.setdefault(edge['source'], []).append(edge)

    def missing(node, field, text=None):
        return _error(
            'missing_required_field',
            text or f'Узел {node["type"]} {node["id"]!r}: обязательное поле '
                   f'data.{field} не задано.',
            node_id=node['id'], path=f'data.{field}',
        )

    def invalid(node, field, text):
        return _error(
            'invalid_field', f'Узел {node["type"]} {node["id"]!r}: {text}',
            node_id=node['id'], path=f'data.{field}',
        )

    for node in raw['nodes']:
        node_id = node['id']
        node_type = node['type']
        data = node['data']
        if node_type == 'llm':
            if not _non_empty_str(data.get('model')):
                issues.append(missing(node, 'model'))
            if not _non_empty_str(data.get('prompt')):
                issues.append(missing(node, 'prompt'))
            if data.get('system_prompt') is not None and not isinstance(
                data.get('system_prompt'), str,
            ):
                issues.append(invalid(node, 'system_prompt',
                                      'system_prompt должен быть строкой.'))
            if data.get('output_schema') is not None and not isinstance(
                data.get('output_schema'), dict,
            ):
                issues.append(invalid(node, 'output_schema',
                                      'output_schema должен быть JSON-схемой (объектом).'))
            tools = data.get('tools')
            if mode == 'agent' and not isinstance(tools, list):
                issues.append(_error(
                    'missing_required_field',
                    f'Узел llm {node_id!r}: в режиме agent обязателен список '
                    f'доступных инструментов data.tools (может быть пустым).',
                    node_id=node_id, path='data.tools',
                ))
            if isinstance(tools, list):
                for index, item in enumerate(tools):
                    if not _non_empty_str(item):
                        issues.append(_error(
                            'invalid_field',
                            f'Узел llm {node_id!r}: элементы data.tools должны '
                            f'быть непустыми строками (имя инструмента).',
                            node_id=node_id, path=f'data.tools[{index}]',
                        ))
            if mode == 'multi-agent':
                handoffs = data.get('handoffs')
                if not isinstance(handoffs, list):
                    issues.append(_error(
                        'missing_required_field',
                        f'Узел llm {node_id!r}: в режиме multi-agent обязателен '
                        f'список портов передачи работы data.handoffs.',
                        node_id=node_id, path='data.handoffs',
                    ))
                else:
                    for index, item in enumerate(handoffs):
                        if isinstance(item, str):
                            target = item
                        elif isinstance(item, dict):
                            target = item.get('target')
                        else:
                            target = None
                        if not _non_empty_str(target):
                            issues.append(_error(
                                'invalid_handoff',
                                f'Узел llm {node_id!r}: элемент data.handoffs[{index}] '
                                f'должен быть id узла или объектом с непустым target.',
                                node_id=node_id, path=f'data.handoffs[{index}]',
                            ))
                        elif target not in {n['id'] for n in raw['nodes']}:
                            issues.append(_error(
                                'invalid_handoff',
                                f'Узел llm {node_id!r}: порт передачи работы '
                                f'data.handoffs[{index}] указывает на несуществующий '
                                f'узел {target!r}.',
                                node_id=node_id, path=f'data.handoffs[{index}].target',
                            ))
        elif node_type == 'tool':
            if not _non_empty_str(data.get('tool_name')):
                issues.append(missing(node, 'tool_name'))
            if not isinstance(data.get('input_schema'), dict):
                issues.append(missing(node, 'input_schema'))
            for flag in ('dangerous', 'requires_approval', 'idempotent'):
                if flag in data and not isinstance(data[flag], bool):
                    issues.append(invalid(node, flag, f'{flag} должен быть boolean.'))
        elif node_type == 'router':
            has_edge_condition = any(
                edge['condition'] for edge in outgoing.get(node_id, ())
            )
            conditions = data.get('conditions')
            has_data_condition = isinstance(conditions, list) and any(
                _non_empty_str(item) for item in conditions
            )
            if not has_edge_condition and not has_data_condition:
                issues.append(_error(
                    'missing_required_field',
                    f'Узел router {node_id!r}: нужно хотя бы одно условие перехода '
                    f'(condition на исходящем ребре или data.conditions).',
                    node_id=node_id, path='data.conditions',
                ))
            if conditions is not None:
                if not isinstance(conditions, list):
                    issues.append(invalid(node, 'conditions',
                                          'conditions должен быть списком непустых строк.'))
                else:
                    for index, item in enumerate(conditions):
                        if not _non_empty_str(item):
                            issues.append(_error(
                                'invalid_field',
                                f'Узел router {node_id!r}: элемент data.conditions[{index}] '
                                f'должен быть непустой строкой.',
                                node_id=node_id, path=f'data.conditions[{index}]',
                            ))
        elif node_type == 'memory':
            if not _non_empty_str(data.get('key')):
                issues.append(missing(node, 'key'))
            operation = data.get('operation')
            if operation is not None and operation not in MEMORY_OPERATIONS:
                issues.append(invalid(
                    node, 'operation',
                    'operation должен быть одним из: ' + ', '.join(MEMORY_OPERATIONS) + '.',
                ))
        elif node_type == 'guardrail':
            rule = data.get('rule')
            rules = data.get('rules')
            has_rule = _non_empty_str(rule)
            has_rules = isinstance(rules, list) and any(
                _non_empty_str(item) for item in rules
            )
            if not has_rule and not has_rules:
                issues.append(_error(
                    'missing_required_field',
                    f'Узел guardrail {node_id!r}: нужно правило проверки — '
                    f'непустое data.rule или непустой список data.rules.',
                    node_id=node_id, path='data.rule',
                ))
            if rule is not None and not isinstance(rule, str):
                issues.append(invalid(node, 'rule', 'rule должен быть строкой.'))
            if rules is not None:
                if not isinstance(rules, list):
                    issues.append(invalid(node, 'rules', 'rules должен быть списком строк.'))
                else:
                    for index, item in enumerate(rules):
                        if not _non_empty_str(item):
                            issues.append(_error(
                                'invalid_field',
                                f'Узел guardrail {node_id!r}: элемент data.rules[{index}] '
                                f'должен быть непустой строкой.',
                                node_id=node_id, path=f'data.rules[{index}]',
                            ))
            stage = data.get('stage')
            if stage is not None and stage not in GUARDRAIL_STAGES:
                issues.append(invalid(node, 'stage',
                                      'stage должен быть одним из: input, output, tool.'))
            action = data.get('action')
            if action is not None and action not in GUARDRAIL_ACTIONS:
                issues.append(invalid(node, 'action',
                                      'action должен быть одним из: block, mask.'))
        elif node_type == 'human-in-the-loop':
            if not _non_empty_str(data.get('message')):
                issues.append(missing(node, 'message'))
            options = data.get('options')
            if options is not None and (
                not isinstance(options, list)
                or not all(isinstance(item, str) for item in options)
            ):
                issues.append(invalid(node, 'options', 'options должен быть списком строк.'))
    return issues


def check_limits(raw, token_budget):
    """Лимиты (положительность) и бюджеты. Отсутствие — предупреждение."""
    issues = []
    settings = raw['settings']
    for key in REQUIRED_SETTINGS_LIMITS:
        if settings.get(key) is None:
            issues.append(_warning(
                'missing_limit',
                f'Лимит {key} не задан на графе — будет применено значение '
                f'по умолчанию {LIMIT_DEFAULTS[key]}.',
                path=f'settings.{key}',
            ))
        elif positive_number(settings[key]) is None:
            issues.append(_error(
                'invalid_limit',
                f'Лимит графа settings.{key}={settings[key]!r} должен быть '
                f'положительным числом.',
                path=f'settings.{key}',
            ))
    for key in ('max_handoffs', 'max_cost'):
        if settings.get(key) is not None and positive_number(settings[key]) is None:
            issues.append(_error(
                'invalid_limit',
                f'Лимит графа settings.{key}={settings[key]!r} должен быть '
                f'положительным числом.',
                path=f'settings.{key}',
            ))
    stop_rule = settings.get('stop_rule')
    if stop_rule is not None and not (
        _non_empty_str(stop_rule)
        or (isinstance(stop_rule, (dict, list)) and len(stop_rule) > 0)
    ):
        issues.append(_error(
            'invalid_field',
            'settings.stop_rule должен быть непустой строкой или непустым объектом.',
            path='settings.stop_rule',
        ))
    total_tokens = 0
    for node in raw['nodes']:
        node_id = node['id']
        data = node['data']
        for key in NODE_LIMIT_CHECK_KEYS:
            value = data.get(key)
            if value is None:
                continue
            number = positive_number(value)
            if number is None:
                issues.append(_error(
                    'invalid_limit',
                    f'Узел {node_id!r}: data.{key}={value!r} должен быть '
                    f'положительным числом.',
                    node_id=node_id, path=f'data.{key}',
                ))
            elif key == 'max_tokens' and node['type'] == 'llm':
                total_tokens += number
        if raw['mode'] == 'agent' and node['type'] == 'llm':
            if data.get('max_steps') is None and settings.get('max_steps') is None:
                issues.append(_warning(
                    'missing_limit',
                    f'Узел llm {node_id!r} в режиме agent без max_steps — будет '
                    f'применено значение по умолчанию {DEFAULT_MAX_STEPS}.',
                    node_id=node_id, path='data.max_steps',
                ))
    if total_tokens > token_budget:
        issues.append(_warning(
            'token_budget_exceeded',
            f'Сумма max_tokens llm-узлов ({total_tokens}) превышает настроенный '
            f'предел запуска ({token_budget}). Запуск будет остановлен по бюджету.',
            path='nodes',
        ))
    return issues


def _key_is_secret(key):
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', str(key)).lower()
    parts = [part for part in re.split(r'[^a-z0-9]+', text) if part]
    if any(part in SECRET_KEY_WORDS for part in parts):
        return True
    return any(
        (parts[index], parts[index + 1]) in SECRET_KEY_PAIRS
        for index in range(len(parts) - 1)
    )


def _is_empty_or_env_ref(value):
    if value is None or value is False:
        return True
    if isinstance(value, str):
        text = value.strip()
        return not text or bool(ENV_REFERENCE_RE.match(text))
    if isinstance(value, (dict, list, tuple)):
        return len(value) == 0
    return False


def _scan_secrets(value, path, node_id, issues):
    if isinstance(value, dict):
        for key, item in value.items():
            child = f'{path}.{key}' if path else str(key)
            if _key_is_secret(key):
                if not _is_empty_or_env_ref(item):
                    issues.append(_error(
                        'secret_in_graph',
                        f'Узел {node_id!r}: поле {child} похоже на секрет — секреты '
                        f'в графе запрещены; укажите имя переменной окружения '
                        f'(${{VAR}} или env:VAR) либо идентификатор конфигурации.',
                        node_id=node_id, path=child,
                    ))
                continue
            _scan_secrets(item, child, node_id, issues)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _scan_secrets(item, f'{path}[{index}]', node_id, issues)
    elif isinstance(value, str):
        if any(pattern.search(value) for pattern in SECRET_VALUE_PATTERNS):
            issues.append(_error(
                'secret_in_graph',
                f'Узел {node_id!r}: значение поля {path} похоже на токен/секрет — '
                f'секреты в графе запрещены (значение не приводится).',
                node_id=node_id, path=path,
            ))


def check_secrets(raw):
    issues = []
    for node in raw['nodes']:
        _scan_secrets(node['data'], 'data', node['id'], issues)
    return issues


def check_guardrails(raw):
    """Опасный/требующий одобрения tool достижим из start без ограждения."""
    nodes = raw['nodes']
    starts = [node['id'] for node in nodes if node['type'] == 'start']
    if not starts:
        return []
    by_id = {node['id']: node for node in nodes}
    adjacency = _adjacency(raw)
    blocked = {'guardrail', 'human-in-the-loop'}
    visited = set()
    stack = list(starts)
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        for target in adjacency.get(current, ()):
            if by_id[target]['type'] in blocked or target in visited:
                continue
            stack.append(target)
    issues = []
    for node in nodes:
        if node['type'] != 'tool':
            continue
        data = node['data']
        dangerous = data.get('dangerous') is True
        approval = data.get('requires_approval') is True
        if not (dangerous or approval):
            continue
        if node['id'] in visited:
            flag = 'dangerous' if dangerous else 'requires_approval'
            issues.append(_error(
                'missing_guardrail',
                f'Опасный инструмент {node["id"]!r} ({flag}) достижим из start '
                f'путём без guardrail/human-in-the-loop.',
                node_id=node['id'], path=f'data.{flag}',
            ))
    return issues
