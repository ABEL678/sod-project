"""Вход и выход К7 «Конструктор агентов» (волна 2.1B).

Вход — ручные проверки схемы (``K7ValidationError`` → 422 ``validation_error``
с ``details.reason``/``errors``); выход — сборщики dict из доменных сервисов
``agent_builder`` (без бизнес-логики). Время — ISO-8601 UTC с ``Z``.
"""

from __future__ import annotations

import re

from agent_builder.api.serializers import run_summary
from agent_builder.models import AgentGraph
from external_api.k7_errors import K7ValidationError
from external_api.k7_context import SOURCE_SOD

__all__ = [
    'parse_graph_create',
    'parse_version_save',
    'parse_validate',
    'parse_run_create',
    'parse_resume',
    'graph_card',
    'graph_detail',
    'run_external',
    'validate_result',
    'z_times',
]

RESUME_DECISIONS = ('approve', 'reject', 'edit')
COMMENT_LIMIT = 500
_UTC_RE = re.compile(r'^(\d{4}-\d{2}-\d{2}T[0-9:.]+)\+00:00$')


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _body(data):
    if not isinstance(data, dict):
        raise K7ValidationError(
            'Тело запроса должно быть JSON-объектом.',
            reason='invalid_body', field='non_field_errors',
            errors={'non_field_errors': ['Ожидается JSON-объект.']},
        )
    return data


def _invalid(field, message, reason='invalid_field'):
    raise K7ValidationError(
        message, reason=reason, field=field, errors={field: [message]},
    )


def parse_graph_create(data):
    """``POST graphs/``: ``name``, ``description?``, ``mode?``, ``project?``, ``graph``."""
    data = _body(data)
    name = data.get('name')
    if not isinstance(name, str) or not name.strip():
        _invalid('name', 'Поле name обязательно и должно быть непустой строкой.')
    if len(name) > 255:
        _invalid('name', 'Поле name длиннее 255 символов.')
    description = data.get('description', '')
    if description is None:
        description = ''
    if not isinstance(description, str):
        _invalid('description', 'Поле description должно быть строкой.')
    mode = data.get('mode', AgentGraph.Mode.WORKFLOW)
    if mode not in AgentGraph.Mode.values:
        _invalid('mode', 'Недопустимый режим графа.')
    project = data.get('project')
    if project is not None and not _is_int(project):
        _invalid('project', 'Поле project должно быть целым числом или null.')
    if 'graph' not in data:
        _invalid('graph', 'Поле graph обязательно.', reason='required')
    return {
        'name': name.strip(), 'description': description, 'mode': mode,
        'project': project, 'graph': data['graph'],
    }


def parse_version_save(data):
    """``PUT graphs/{id}/``: ``graph_json`` + ``base_version``."""
    data = _body(data)
    if 'graph_json' not in data:
        _invalid('graph_json', 'Поле graph_json обязательно.', reason='required')
    base_version = data.get('base_version')
    if not _is_int(base_version) or base_version < 0:
        _invalid('base_version', 'Поле base_version — целое число ≥ 0.')
    return {'graph_json': data['graph_json'], 'base_version': base_version}


def parse_validate(data):
    """``POST validate/``: ``graph_json``."""
    data = _body(data)
    if 'graph_json' not in data:
        _invalid('graph_json', 'Поле graph_json обязательно.', reason='required')
    return data['graph_json']


def parse_run_create(data):
    """``POST runs/``: селектор версии, ``input`` (объект), ``context`` (объект).

    Возвращает ``(selector, run_input, raw_context, canonical)``; ``canonical`` —
    подмножество тела для хеша идемпотентности (все поля, влияющие на запуск).
    """
    data = _body(data)
    graph_version = data.get('graph_version')
    if graph_version is not None:
        if not _is_int(graph_version):
            _invalid('graph_version', 'Поле graph_version должно быть целым числом.')
        selector = {'graph_version': graph_version}
    else:
        graph_id = data.get('graph')
        number = data.get('version')
        if graph_id is None or number is None:
            raise K7ValidationError(
                'Укажите graph_version или пару graph+version.',
                reason='graph_version_required', field='graph_version',
                errors={'graph_version': ['Обязательно graph_version или graph+version.']},
            )
        if not _is_int(graph_id) or not _is_int(number):
            _invalid('graph', 'Поля graph и version должны быть целыми числами.')
        selector = {'graph': graph_id, 'version': number}
    run_input = data.get('input', {})
    if run_input is None:
        run_input = {}
    if not isinstance(run_input, dict):
        _invalid('input', 'Поле input должно быть JSON-объектом.')
    raw_context = data.get('context')
    if raw_context is not None and not isinstance(raw_context, dict):
        _invalid('context', 'Поле context должно быть JSON-объектом.')
    canonical = {**selector, 'input': run_input, 'context': raw_context or {}}
    return selector, run_input, raw_context, canonical


def parse_resume(data):
    """``POST runs/{id}/resume/``: ``decision``, ``data?``, ``comment?``."""
    data = _body(data)
    decision = data.get('decision')
    if decision not in RESUME_DECISIONS:
        raise K7ValidationError(
            'Допустимые решения: approve, reject, edit.',
            reason='invalid_human_decision', field='decision',
            errors={'decision': ['Ожидается approve/reject/edit.']},
        )
    has_data = data.get('data') is not None
    if has_data and not isinstance(data.get('data'), dict):
        _invalid('data', 'Поле data должно быть JSON-объектом.')
    if decision == 'edit' and not has_data:
        raise K7ValidationError(
            'Решение edit требует data.',
            reason='invalid_human_decision', field='data',
            errors={'data': ['Обязательно для decision="edit".']},
        )
    comment = data.get('comment', '')
    if comment is None:
        comment = ''
    if not isinstance(comment, str):
        _invalid('comment', 'Поле comment должно быть строкой.')
    if len(comment) > COMMENT_LIMIT:
        _invalid('comment', f'Поле comment длиннее {COMMENT_LIMIT} символов.')
    return {'decision': decision, 'data': data.get('data'),
            'comment': comment, 'has_data': has_data}


def z_times(value):
    """Заменить ``+00:00`` на ``Z`` в ISO-строках времени (рекурсивно)."""
    if isinstance(value, str):
        return _UTC_RE.sub(r'\1Z', value)
    if isinstance(value, dict):
        return {key: z_times(item) for key, item in value.items()}
    if isinstance(value, list):
        return [z_times(item) for item in value]
    return value


def graph_card(graph, *, current_version=None, versions_count=None):
    """Карточка графа К7 (без служебного ``created_by``)."""
    if current_version is None:
        current_version = getattr(graph, 'current_version', None)
    if versions_count is None:
        versions_count = getattr(graph, 'versions_count', None)
    return {
        'id': graph.pk,
        'name': graph.name,
        'description': graph.description,
        'mode': graph.mode,
        'project': graph.project_id,
        'current_version': current_version,
        'versions_count': versions_count,
        'created_at': graph.created_at,
        'updated_at': graph.updated_at,
    }


def graph_detail(graph, version, *, current_version=None, versions_count=None):
    """Карточка + ``version`` и канонический ``graph_json`` версии."""
    if current_version is None:
        current_version = version.version
    if versions_count is None:
        versions_count = version.version
    card = graph_card(
        graph, current_version=current_version, versions_count=versions_count,
    )
    card['version'] = version.version
    card['graph_json'] = version.graph_json or {}
    return card


def run_external(run):
    """Запуск К7 = внутренний ``run_summary`` (маскирован) + ``context``."""
    data = run_summary(run)
    data['context'] = {
        'source': run.source or SOURCE_SOD,
        'project_external_id': run.project_external_id,
        'actor_external_id': run.actor_external_id,
        'on_behalf_of': run.on_behalf_of,
    }
    return data


def validate_result(result):
    """``POST validate/``: ``valid``, ``errors[]``, ``warnings[]``, ``count``."""
    errors = [item for item in result['issues'] if item.get('severity') == 'error']
    warnings = [item for item in result['issues'] if item.get('severity') == 'warning']
    return {
        'valid': bool(result['is_valid']),
        'errors': errors,
        'warnings': warnings,
        'count': len(errors) + len(warnings),
    }
