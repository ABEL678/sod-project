"""Документ конфигурации агента должности в контексте компании (чистый домен).

Модуль без Django/БД/сети (stdlib): формат ``AgentProfile``, каноническая
сериализация и ревизия, проверки входящего PATCH (конверт, структура,
секреты, read-only/immutable/unknown, nullability блока ``limits``, ревизия).
Merge и валидацию значений ``limits`` выполняет ``settings_schema`` в
сервисном слое — здесь его нет.

Документ::

    {
      "apiVersion": "sod/v1",
      "kind": "AgentProfile",
      "spec": {
        "position": "<код должности>",
        "title": "...", "department": "...",
        "model": {"primary": "...", "fallback": "..."},
        "tools": ["..."],
        "memory": {"personal": false, "department": ""},
        "task_limits": {"cost": "12500.00"|null, "time_seconds": 60|null,
                        "parallel": 1|null},
        "limits": { ...normalized settings графа компании... } | null
      },
      "observed": {"graph": {"id": 1, "version": 2}|null,
                   "last_run": {"id": 5, "status": "succeeded"}|null},
      "configurationRevision": "<64 hex>"
    }

``observed`` и ``configurationRevision`` в канонизацию ``spec`` не входят
никогда. Сохранённые ключи-расширения внутри ``spec.limits`` допускаются
(их отклоняет только входящий PATCH — ``unknown_field`` через
``patch_settings``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from decimal import Decimal, ROUND_HALF_UP

__all__ = [
    'API_VERSION',
    'KIND',
    'PATCHABLE_SPEC_KEYS',
    'READ_ONLY_SPEC_KEYS',
    'IMMUTABLE_SPEC_KEYS',
    'AgentConfigError',
    'parse_agent_config',
    'canonical_agent_config',
    'agent_config_revision',
    'apply_agent_config_patch',
    'check_profile_secrets',
]

API_VERSION = 'sod/v1'
KIND = 'AgentProfile'

#: Единственная патчабельная часть spec (company-специфичные лимиты графа).
PATCHABLE_SPEC_KEYS = ('limits',)
#: Глобальные поля Position — только для чтения через профиль.
READ_ONLY_SPEC_KEYS = (
    'title', 'department', 'model', 'tools', 'memory', 'task_limits',
)
#: Код должности неизменяем.
IMMUTABLE_SPEC_KEYS = ('position',)

_REVISION_RE = re.compile(r'^[0-9a-f]{64}$')

_SECRET_PARTS = frozenset({
    'token', 'secret', 'secrets', 'password', 'passwd', 'pwd', 'credential',
    'credentials', 'authorization', 'apikey', 'bearer',
})
_SECRET_PAIRS = frozenset({('api', 'key'), ('private', 'key')})
_REFERENCE_RE = re.compile(
    r'^(?:\$\{[A-Z_][A-Z0-9_]*\}|\$[A-Z_][A-Z0-9_]*|'
    r'env:[A-Z_][A-Z0-9_]*|secret:[A-Za-z0-9._\-]+)$',
)

_TOP_LEVEL_KEYS = ('spec', 'expectedConfigurationRevision')
_TOP_LEVEL_READ_ONLY = {
    'observed': 'observed_read_only',
    'apiVersion': 'read_only_field',
    'kind': 'read_only_field',
}


class AgentConfigError(ValueError):
    """Доменная ошибка контракта конфигурации агента (JSON-конверт)."""

    def __init__(self, code, message, path=''):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.path = str(path)

    def to_dict(self):
        return {
            'code': self.code,
            'message': self.message,
            'path': self.path,
        }


def parse_agent_config(raw):
    """Разобрать и проверить формат документа ``AgentProfile``.

    Принимает словарь; ``apiVersion``/``kind`` обязательны; ``spec`` —
    объект; ``observed`` — необязательный объект. Сохранённые ключи-расширения
    внутри ``spec.limits`` не отклоняются. Возвращает исходный документ;
    при нарушении формата выбрасывает :class:`AgentConfigError`.
    """
    if not isinstance(raw, dict):
        raise AgentConfigError(
            'invalid_field', 'Документ должен быть JSON-объектом.', path='',
        )
    if raw.get('apiVersion') != API_VERSION:
        raise AgentConfigError(
            'unsupported_version',
            f'Неподдерживаемая версия документа: {raw.get("apiVersion")!r}. '
            f'Поддерживаемая версия: {API_VERSION!r}.',
            path='apiVersion',
        )
    if raw.get('kind') != KIND:
        raise AgentConfigError(
            'invalid_kind',
            f'Неизвестный kind документа: {raw.get("kind")!r}. '
            f'Допустимо: {KIND!r}.',
            path='kind',
        )
    spec = raw.get('spec')
    if not isinstance(spec, dict):
        raise AgentConfigError(
            'invalid_field', 'Поле spec должно быть JSON-объектом.', path='spec',
        )
    if 'limits' in spec:
        limits = spec['limits']
        if limits is not None and not isinstance(limits, dict):
            raise AgentConfigError(
                'invalid_field',
                'Поле limits должно быть JSON-объектом или null.', path='limits',
            )
    observed = raw.get('observed')
    if observed is not None and not isinstance(observed, dict):
        raise AgentConfigError(
            'invalid_field',
            'Поле observed должно быть JSON-объектом или null.', path='observed',
        )
    return raw


def _canonical_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        quantized = value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return str(quantized)
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(value[key])
            for key in sorted(value, key=str)
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    return value


def canonical_agent_config(value):
    """Каноническая JSON-сериализация: сортировка ключей, без пробелов.

    * ``dict`` — рекурсивная сортировка ключей; списки — без перестановки;
    * ``float`` с целой частью → ``int`` (``1`` и ``1.0`` — одно значение);
      дробный ``float`` — как есть; ``bool`` — не число;
    * ``Decimal`` → строка с двумя знаками после запятой (ROUND_HALF_UP),
      например ``"12500.00"``.
    """
    return json.dumps(
        _canonical_value(value), ensure_ascii=False, separators=(',', ':'),
    )


def agent_config_revision(spec):
    """``configurationRevision`` — sha256 канонического ``spec`` (64 hex).

    Content digest для сверки и оптимистичной блокировки, а не средство
    защиты от подделки. ``observed`` сюда не передаётся и в ревизию не входит.
    """
    digest = hashlib.sha256(
        canonical_agent_config(spec).encode('utf-8'),
    ).hexdigest()
    return digest


def _key_is_secret(name):
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', str(name)).lower()
    parts = [part for part in re.split(r'[^a-z0-9]+', text) if part]
    if any(part in _SECRET_PARTS for part in parts):
        return True
    return any(
        (left, right) in _SECRET_PAIRS
        for left, right in zip(parts, parts[1:])
    )


def _is_reference(value):
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    if not value.strip():
        return True
    return bool(_REFERENCE_RE.match(value.strip()))


def _scan_secrets(value, path, errors):
    if isinstance(value, dict):
        for key, item in value.items():
            child = f'{path}.{key}' if path else str(key)
            if _key_is_secret(key) or str(key).endswith('_ref'):
                if not _is_reference(item):
                    errors.append(AgentConfigError(
                        'secret_in_config',
                        f'Поле {child} похоже на секрет: допустимы только '
                        f'ссылки (пусто, ${{VAR}}, $VAR, env:VAR, secret:<id>), '
                        f'а не значение.',
                        path=child,
                    ))
                continue
            _scan_secrets(item, child, errors)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _scan_secrets(item, f'{path}[{index}]', errors)
    elif isinstance(value, str):
        # Сырые значения других полей не проверяем по шаблонам: контракт
        # профиля хранит только ссылки в полях с именем-секретом / *_ref.
        return


def check_profile_secrets(spec):
    """Найти нарушения контракта секретов в ``spec``.

    Для полей с именем-секретом (token/secret/password/credential/
    authorization/api-key/private-key/...) и полей ``*_ref`` допустимы только
    пустое значение и ссылки ``${VAR}``, ``$VAR``, ``env:VAR``, ``secret:<id>``;
    сырое значение → :class:`AgentConfigError` с кодом ``secret_in_config``
    и путём к полю. Возвращает список ошибок (ссылки не резолвятся).
    """
    errors = []
    _scan_secrets(spec, '', errors)
    return errors


def _validate_expected_revision(expected_revision):
    if not isinstance(expected_revision, str) or not _REVISION_RE.match(
        expected_revision,
    ):
        raise AgentConfigError(
            'invalid_revision',
            'expectedConfigurationRevision должен быть строкой из 64 '
            'hex-символов (0-9a-f).',
            path='expectedConfigurationRevision',
        )


def apply_agent_config_patch(document, patch, *, expected_revision=None):
    """Проверить PATCH-конверт и вернуть валидированный патч ``limits``.

    Выполняет только: структуру тела и конверта, скан секретов, запрет
    read-only/immutable/unknown полей, nullability блока ``limits``, формат и
    сверку ревизии. Merge и валидацию значений ``limits`` выполняет
    ``patch_settings`` (сервисный слой); сюда они не входят.

    Возвращает ``dict`` — патч ``limits`` (пустой ``{}``, если блока нет).
    """
    if not isinstance(patch, dict):
        raise AgentConfigError(
            'invalid_patch', 'Тело PATCH должно быть JSON-объектом.', path='',
        )
    for key in patch:
        if key in _TOP_LEVEL_KEYS:
            continue
        if key == 'observed':
            raise AgentConfigError(
                'observed_read_only',
                'Поле observed заполняется системой и не принимается в PATCH.',
                path='observed',
            )
        if key in ('apiVersion', 'kind'):
            raise AgentConfigError(
                'read_only_field',
                f'Поле {key} только для чтения.',
                path=str(key),
            )
        raise AgentConfigError(
            'invalid_patch',
            f'Недопустимый ключ тела PATCH: {key!r}.',
            path=str(key),
        )
    if expected_revision is None:
        expected_revision = patch.get('expectedConfigurationRevision')
    _validate_expected_revision(expected_revision)
    spec_patch = patch.get('spec', {})
    if not isinstance(spec_patch, dict):
        raise AgentConfigError(
            'invalid_patch', 'Поле spec патча должно быть JSON-объектом.',
            path='spec',
        )
    # 2. секреты — приоритетнее допустимости полей
    secret_errors = check_profile_secrets(spec_patch)
    if secret_errors:
        raise secret_errors[0]
    # 3. допустимость полей spec и nullability блока limits (до наличия графа)
    for key, value in spec_patch.items():
        if key == 'limits':
            if value is None:
                raise AgentConfigError(
                    'null_not_allowed',
                    'Поле limits не может быть null; передайте объект.',
                    path='limits',
                )
            if not isinstance(value, dict):
                raise AgentConfigError(
                    'invalid_field',
                    'Поле limits должно быть JSON-объектом.',
                    path='limits',
                )
            continue
        if key in IMMUTABLE_SPEC_KEYS:
            raise AgentConfigError(
                'immutable_field',
                f'Поле {key} неизменяемо через профиль.',
                path=str(key),
            )
        if key in READ_ONLY_SPEC_KEYS:
            raise AgentConfigError(
                'read_only_field',
                f'Поле {key} глобальное и доступно только для чтения.',
                path=str(key),
            )
        raise AgentConfigError(
            'unknown_field', f'Неизвестный ключ spec: {key!r}.',
            path=str(key),
        )
    # 4. сверка ревизии с текущим документом
    current_spec = document.get('spec') if isinstance(document, dict) else None
    if not isinstance(current_spec, dict):
        current_spec = {}
    if expected_revision != agent_config_revision(current_spec):
        raise AgentConfigError(
            'revision_conflict',
            'revision_conflict: ревизия конфигурации устарела — документ '
            'изменён; обновите документ и повторите патч.',
            path='expectedConfigurationRevision',
        )
    return dict(spec_patch.get('limits') or {})
