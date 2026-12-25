"""Контекст внешнего запуска К7: разбор, проверка, проект по реестру, хеш тела.

Правила — ``docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md`` §4–§4.1, §6.
Чистые функции без БД, кроме :func:`resolve_project_by_external_id`.
"""

from __future__ import annotations

import hashlib
import json

from external_api.k7_errors import K7ValidationError

__all__ = [
    'TEXT_LIMITS',
    'CONTEXT_FIELDS',
    'EXTERNAL_ID_MAX_LENGTH',
    'parse_context',
    'parse_initiator',
    'resolve_project_by_external_id',
    'canonical_payload_hash',
    'key_hash',
]

TEXT_LIMITS = {
    'project_external_id': 100,
    'actor_external_id': 100,
    'on_behalf_of': 255,
}
CONTEXT_FIELDS = ('source', *TEXT_LIMITS)
EXTERNAL_ID_MAX_LENGTH = 100
ALLOWED_SOURCES = ('sod', 'gip')
SOURCE_SOD = 'sod'
SOURCE_GIP = 'gip'


def _check_text(name, value):
    """Строка/null в пределах ширины поля; иначе ``K7ValidationError``."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise K7ValidationError(
            f'Поле context.{name} должно быть строкой или null.',
            reason='invalid_context', field=f'context.{name}',
            errors={f'context.{name}': ['Ожидается строка или null.']},
        )
    if len(value) > TEXT_LIMITS[name]:
        raise K7ValidationError(
            f'Поле context.{name} длиннее {TEXT_LIMITS[name]} символов.',
            reason='invalid_context', field=f'context.{name}',
            errors={f'context.{name}': [f'Максимум {TEXT_LIMITS[name]} символов.']},
        )
    return value


def parse_context(raw):
    """Проверить ``context`` (``None`` — внутренний запуск ``sod``).

    Возвращает словарь полей контекста для ``ExecutionContext``/``create_run``.
    """
    if raw is None:
        return {'source': SOURCE_SOD}
    if not isinstance(raw, dict):
        raise K7ValidationError(
            'context должен быть JSON-объектом.',
            reason='invalid_context', field='context',
            errors={'context': ['Ожидается JSON-объект.']},
        )
    unknown = sorted(set(raw) - set(CONTEXT_FIELDS))
    if unknown:
        raise K7ValidationError(
            'Неизвестные поля контекста исполнения: ' + ', '.join(unknown) + '.',
            reason='unknown_context_field', field=f'context.{unknown[0]}',
            errors={f'context.{name}': ['Неизвестное поле контекста.'] for name in unknown},
        )
    source = raw.get('source', SOURCE_SOD)
    if not isinstance(source, str) or source not in ALLOWED_SOURCES:
        raise K7ValidationError(
            f'Неизвестный source контекста исполнения: {source!r}. '
            f'Допустимые значения: {", ".join(ALLOWED_SOURCES)}.',
            reason='invalid_source', field='context.source',
            errors={'context.source': [
                f'Недопустимый source: {source!r}. Допустимо: {", ".join(ALLOWED_SOURCES)}.',
            ]},
        )
    values = {name: _check_text(name, raw.get(name)) for name in TEXT_LIMITS}
    external_id = values['project_external_id']
    if source == SOURCE_GIP:
        if external_id is None or not external_id.strip():
            raise K7ValidationError(
                'Для source="gip" обязателен project_external_id.',
                reason='project_external_id_required',
                field='context.project_external_id',
                errors={'context.project_external_id': ['Обязательное поле для source="gip".']},
            )
    elif external_id:
        raise K7ValidationError(
            'project_external_id допустим только при source="gip".',
            reason='project_external_id_not_allowed',
            field='context.project_external_id',
            errors={'context.project_external_id': ['Запрещено при source="sod".']},
        )
    return {'source': source, **values}


def parse_initiator(data):
    """Необязательные ``actor_external_id``/``on_behalf_of`` тела cancel/resume."""
    if not isinstance(data, dict):
        raise K7ValidationError(
            'Тело запроса должно быть JSON-объектом.',
            reason='invalid_body', field='non_field_errors',
        )
    values = {}
    for name in ('actor_external_id', 'on_behalf_of'):
        value = data.get(name)
        if value is None:
            values[name] = None
            continue
        if not isinstance(value, str):
            raise K7ValidationError(
                f'Поле {name} должно быть строкой или null.',
                reason='invalid_initiator', field=name,
                errors={name: ['Ожидается строка или null.']},
            )
        if len(value) > TEXT_LIMITS[name]:
            raise K7ValidationError(
                f'Поле {name} длиннее {TEXT_LIMITS[name]} символов.',
                reason='invalid_initiator', field=name,
                errors={name: [f'Максимум {TEXT_LIMITS[name]} символов.']},
            )
        values[name] = value
    return values


def resolve_project_by_external_id(company, external_id):
    """Проект компании по активной записи реестра ``object_type='project'``.

    ``None`` — записи нет, она чужая/неактивна или другого типа (→ 404).
    """
    from storage.domain.spine_models import SpineExternalId

    row = (
        SpineExternalId.objects.filter(
            project__company=company,
            external_id=external_id,
            object_type=SpineExternalId.ObjectType.PROJECT,
            is_active=True,
        )
        .select_related('project')
        .first()
    )
    return row.project if row is not None else None


def canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
    )


def canonical_payload_hash(payload):
    """SHA-256 канонического JSON тела запуска (ключи отсортированы, без пробелов)."""
    return hashlib.sha256(canonical_json(payload).encode('utf-8')).hexdigest()


def key_hash(key):
    """Хеш значения ``Idempotency-Key`` для аудита (сырой ключ не хранится)."""
    return hashlib.sha256(str(key).encode('utf-8')).hexdigest()
