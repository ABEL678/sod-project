"""Переиспользуемая строгая схема JSON-настроек (чистый домен, stdlib).

Модуль — единственный владелец правил настроек: значения по умолчанию и
приведение числовых лимитов, ограничения полей (положительность, непустота,
nullable, допустимые типы), кросс-полевые проверки, предупреждения об
опечатках в неизвестных ключах и частичное слияние (`patch_settings`).

Публичный API:
    ``NO_DEFAULT``, ``FieldSpec``, ``SettingsSchema``, ``SettingsIssue``,
    ``limits_schema()`` — схема лимитов графа из
    ``graph_schema.SETTINGS_KEYS``/``LIMIT_DEFAULTS``/``coerce_limit``;
    ``validate_settings(schema, value, *, apply_defaults=True, prefix='')``
    → ``(normalized, issues)``;
    ``patch_settings(source, patch, schema)`` — частичное обновление
    (отсутствует — не менять; ``null`` — только nullable; ``dict`` — merge
    по полю; список и скаляр — замена; неизвестный ключ → ``unknown_field``);
    ``unknown_key_warnings(value, schema, *, prefix='')`` — единственный
    источник предупреждений ``unknown_key`` (ключ сохраняется; подсказка —
    ближайший известный ключ по Левенштейну);
    ``nearest_key(key, candidates)``, ``format_issue(path, message)``,
    ``required_when(field, equals, required_fields)`` — фабрика кросс-полевой
    проверки.

Гарантии:
* ``validate_settings`` не выдаёт ``unknown_key`` — это делает только
  ``unknown_key_warnings`` (в валидации графа — ``check_unknown_keys``);
* сообщения ошибок не содержат значения секретных полей;
* путь к полю — строка с индексами массивов при переданном ``prefix``
  (например, ``nodes[2].data.max_steps``).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field as dataclass_field

from ..graph_schema import LIMIT_DEFAULTS, SETTINGS_KEYS, coerce_limit

__all__ = [
    'NO_DEFAULT',
    'FieldSpec',
    'SettingsSchema',
    'SettingsIssue',
    'limits_schema',
    'validate_settings',
    'patch_settings',
    'unknown_key_warnings',
    'nearest_key',
    'format_issue',
    'required_when',
]

NO_DEFAULT = object()

_NUMERIC_KINDS = ('int', 'number')


def format_issue(path, message):
    """Сообщение в едином формате ``path: message`` (без пути — текст)."""
    return f'{path}: {message}' if path else str(message)


@dataclass(frozen=True)
class SettingsIssue:
    """Замечание валидации/проверки настроек (сериализуемое)."""

    code: str
    message: str
    path: str = ''
    suggestion: str | None = None

    def to_dict(self):
        data = {'code': self.code, 'message': self.message, 'path': self.path}
        if self.suggestion is not None:
            data['suggestion'] = self.suggestion
        return data


@dataclass(frozen=True)
class FieldSpec:
    """Описание одного поля настроек.

    ``type`` — базовый тип (``int``/``number``/``str``/``bool``/``dict``/
    ``list``/``any``); ``allow_types`` — объединение допустимых типов
    (например, ``stop_rule``: ``str``/``dict``/``list``). ``positive`` —
    числовое значение > 0 (ошибка ``invalid_limit``); ``non_empty`` —
    непустые строка/словарь/список (ошибка ``invalid_field``);
    ``nullable`` — допустим ``null``; ``default`` — значение по умолчанию
    (``NO_DEFAULT`` — ключ не подставляется); ``choices`` — допустимые
    значения; ``nested`` — вложенная ``SettingsSchema`` для словаря.
    """

    type: str = 'any'
    default: object = NO_DEFAULT
    nullable: bool = False
    nested: SettingsSchema | None = None
    choices: tuple | None = None
    positive: bool = False
    non_empty: bool = False
    allow_types: tuple[str, ...] | None = None


@dataclass(frozen=True)
class SettingsSchema:
    """Схема настроек: поля и кросс-полевые проверки.

    ``checks`` — последовательность вызываемых правил ``(value) -> issues``;
    правило получает нормализованный словарь настроек и возвращает список
    ``SettingsIssue`` (например, из ``required_when``).
    """

    fields: dict = dataclass_field(default_factory=dict)
    checks: tuple = ()


def limits_schema():
    """Схема лимитов графа — единственный источник правил лимитов.

    Строится из ``graph_schema.SETTINGS_KEYS`` и ``LIMIT_DEFAULTS``;
    числовые лимиты положительные (int), ``max_cost`` — положительное число
    или ``null``, ``stop_rule`` — непустая строка/словарь/список или ``null``.
    """
    fields = {}
    for key in SETTINGS_KEYS:
        default = LIMIT_DEFAULTS[key]
        if key == 'max_cost':
            fields[key] = FieldSpec(
                type='number', default=default, nullable=True, positive=True,
            )
        elif key == 'stop_rule':
            fields[key] = FieldSpec(
                type='any', default=default, nullable=True,
                allow_types=('str', 'dict', 'list'), non_empty=True,
            )
        else:
            fields[key] = FieldSpec(
                type='int', default=default, positive=True,
            )
    return SettingsSchema(fields=fields)


def _matches_kind(value, kind):
    if kind == 'any':
        return True
    if kind == 'int':
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == 'number':
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
    if kind == 'str':
        return isinstance(value, str)
    if kind == 'bool':
        return isinstance(value, bool)
    if kind == 'dict':
        return isinstance(value, dict)
    if kind == 'list':
        return isinstance(value, list)
    return False


def _is_empty(spec, value):
    if not spec.non_empty:
        return False
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (dict, list)):
        return len(value) == 0
    return False


def _check_field(spec, value, path):
    """Проверить и нормализовать значение поля; вернуть (value, issues)."""
    kinds = spec.allow_types or (spec.type,)
    numeric_kinds = [kind for kind in kinds if kind in _NUMERIC_KINDS]
    if value is None:
        if spec.nullable:
            return None, []
        return None, [SettingsIssue(
            'null_not_allowed',
            format_issue(path, 'null не допускается'),
            path,
        )]
    coerced = value
    if numeric_kinds and not isinstance(value, bool):
        coerced = coerce_limit(value)
    if not any(_matches_kind(coerced, kind) for kind in kinds):
        if numeric_kinds:
            code, text = 'invalid_limit', 'значение должно быть числом'
        else:
            code, text = 'invalid_field', 'недопустимый тип значения'
        return coerced, [SettingsIssue(code, format_issue(path, text), path)]
    if spec.positive and numeric_kinds and not coerced > 0:
        return coerced, [SettingsIssue(
            'invalid_limit',
            format_issue(path, 'значение должно быть положительным числом'),
            path,
        )]
    if spec.non_empty and _is_empty(spec, coerced):
        return coerced, [SettingsIssue(
            'invalid_field',
            format_issue(path, 'значение не должно быть пустым'),
            path,
        )]
    if spec.choices is not None and coerced not in spec.choices:
        return coerced, [SettingsIssue(
            'invalid_field',
            format_issue(path, 'недопустимое значение'),
            path,
        )]
    return coerced, []


def _validate(schema, value, *, apply_defaults, prefix, issues):
    if not isinstance(value, dict):
        path = prefix or 'settings'
        issues.append(SettingsIssue(
            'invalid_field',
            format_issue(path, 'ожидается JSON-объект'),
            path,
        ))
        return {}
    normalized = {}
    for key, raw in value.items():
        spec = schema.fields.get(key)
        if spec is None:
            # Неизвестные ключи-расширения сохраняются; предупреждение
            # unknown_key выдаёт только unknown_key_warnings.
            normalized[key] = copy.deepcopy(raw)
            continue
        path = f'{prefix}.{key}' if prefix else str(key)
        checked, field_issues = _check_field(spec, raw, path)
        issues.extend(field_issues)
        if (
            spec.nested is not None
            and isinstance(checked, dict)
            and not field_issues
        ):
            normalized[key] = _validate(
                spec.nested, checked,
                apply_defaults=apply_defaults, prefix=path, issues=issues,
            )
        else:
            normalized[key] = checked
    for key, spec in schema.fields.items():
        if key in value:
            continue
        if apply_defaults and spec.default is not NO_DEFAULT:
            normalized[key] = copy.deepcopy(spec.default)
    for check in schema.checks:
        issues.extend(check(normalized))
    return normalized


def validate_settings(schema, value, *, apply_defaults=True, prefix=''):
    """Проверить настройки по схеме; вернуть ``(normalized, issues)``.

    * дефолты подставляются только для известных ключей с ``default`` при
      ``apply_defaults=True``; необязательный ключ без дефолта не добавляется;
    * числовые лимиты приводятся через ``coerce_limit``; нечисловое или
      неположительное значение → ``invalid_limit``; непустота/тип → 
      ``invalid_field``; ``null`` для не-nullable → ``null_not_allowed``;
    * неизвестные ключи сохраняются в ``normalized``, но НЕ дают
      предупреждений ``unknown_key`` (это прерогатива
      ``unknown_key_warnings``);
    * ``prefix`` — префикс пути (например, ``settings`` или
      ``nodes[2].data``).
    """
    issues = []
    normalized = _validate(
        schema, value,
        apply_defaults=apply_defaults, prefix=prefix, issues=issues,
    )
    return normalized, issues


def required_when(field, equals, required_fields):
    """Фабрика кросс-полевой проверки.

    Если ``value[field] == equals``, поля ``required_fields`` должны быть
    непустыми (иначе ``missing_required_field`` с путём к полю).
    """
    required = tuple(required_fields)

    def check(value):
        if not isinstance(value, dict) or value.get(field) != equals:
            return []
        found = []
        for name in required:
            item = value.get(name)
            empty = item is None or (
                isinstance(item, str) and not item.strip()
            )
            if empty:
                found.append(SettingsIssue(
                    'missing_required_field',
                    format_issue(
                        name, f'обязательное поле при {field}={equals!r}',
                    ),
                    name,
                ))
        return found

    return check


def _levenshtein(left, right):
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for row, left_char in enumerate(left, 1):
        current = [row]
        for column, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            current.append(min(
                current[column - 1] + 1,
                previous[column] + 1,
                previous[column - 1] + cost,
            ))
        previous = current
    return previous[-1]


def nearest_key(key, candidates):
    """Ближайший известный ключ по Левенштейну или ``None``.

    Сравнение без учёта регистра. Порог: 2, если максимум из длин ключа и
    кандидата >= 8, иначе 1. При равенстве расстояний — лексикографически
    первый кандидат.
    """
    needle = str(key).casefold()
    best = None
    for candidate in sorted(str(item) for item in candidates):
        normalized = candidate.casefold()
        distance = _levenshtein(needle, normalized)
        threshold = 2 if max(len(needle), len(normalized)) >= 8 else 1
        if distance > threshold:
            continue
        if best is None or distance < best[0]:
            best = (distance, candidate)
    return best[1] if best is not None else None


def unknown_key_warnings(value, schema, *, prefix=''):
    """Предупреждения ``unknown_key`` для неизвестных ключей (ключ сохраняется).

    Ищет неизвестные ключи на верхнем уровне словаря и во вложенных
    словарях, описанных ``FieldSpec.nested``. Подсказка ``suggestion``
    дублируется в тексте ``message``.
    """
    if not isinstance(value, dict):
        return []
    issues = []
    for key in sorted(value, key=str):
        item = value[key]
        path = f'{prefix}.{key}' if prefix else str(key)
        spec = schema.fields.get(key)
        if spec is not None:
            if spec.nested is not None and isinstance(item, dict):
                issues.extend(unknown_key_warnings(
                    item, spec.nested, prefix=path,
                ))
            continue
        suggestion = nearest_key(key, schema.fields.keys())
        if suggestion is not None:
            text = (
                f'неизвестный ключ {key!r} — возможно, вы имели в виду '
                f'{suggestion!r}; ключ сохранён'
            )
        else:
            text = f'неизвестный ключ {key!r}; ключ сохранён'
        issues.append(SettingsIssue(
            'unknown_key', format_issue(path, text), path, suggestion,
        ))
    return issues


def _merge_dict(current, patch):
    """Рекурсивный merge словарей: вложенные словари сливаются, прочее заменяется."""
    merged = copy.deepcopy(current)
    for key, value in patch.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            merged[key] = _merge_dict(existing, value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def patch_settings(source, patch, schema):
    """Частичное обновление настроек — единственный владелец merge и валидации.

    Правила:
    * ключ отсутствует в патче — значение ``source`` сохраняется;
    * ``null`` — очищает только ``nullable``-поле, иначе ``null_not_allowed``;
    * ``dict`` — рекурсивный merge по полю с текущим словарём (если он
      словарь), иначе замена;
    * список и скаляр — замена целиком;
    * неизвестный ключ патча → ``unknown_field``;
    * пустые значения ``non_empty``-поля (``""``, ``[]``, ``{}``)
      проверяются ДО merge и дают ``invalid_field`` (не no-op);
    * неизвестные ключи-расширения ``source`` сохраняются.

    После применения патча выполняется ``validate_settings`` результата
    (``apply_defaults=False``). Возвращает ``(merged, issues)``.
    """
    if not isinstance(source, dict):
        return {}, [SettingsIssue(
            'invalid_field', format_issue('settings', 'ожидается объект'), 'settings',
        )]
    if not isinstance(patch, dict):
        return copy.deepcopy(source), [SettingsIssue(
            'invalid_field', format_issue('patch', 'ожидается объект'), 'patch',
        )]
    result = copy.deepcopy(source)
    issues = []
    for key, value in patch.items():
        spec = schema.fields.get(key)
        if spec is None:
            path = str(key)
            issues.append(SettingsIssue(
                'unknown_field',
                format_issue(path, 'неизвестный ключ'),
                path,
            ))
            continue
        if value is None:
            if spec.nullable:
                result[key] = None
            else:
                issues.append(SettingsIssue(
                    'null_not_allowed',
                    format_issue(key, 'null не допускается'),
                    str(key),
                ))
            continue
        if spec.non_empty and _is_empty(spec, value):
            issues.append(SettingsIssue(
                'invalid_field',
                format_issue(key, 'значение не должно быть пустым'),
                str(key),
            ))
            continue
        kinds = spec.allow_types or (spec.type,)
        if isinstance(value, dict) and 'dict' in kinds:
            current = result.get(key)
            if isinstance(current, dict):
                result[key] = _merge_dict(current, value)
            else:
                result[key] = copy.deepcopy(value)
        else:
            result[key] = copy.deepcopy(value)
    if issues:
        return result, issues
    normalized, validation_issues = validate_settings(
        schema, result, apply_defaults=False,
    )
    return normalized, validation_issues
