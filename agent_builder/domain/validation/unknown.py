"""Проверка неизвестных ключей графа — единственный эмиттер ``unknown_key``.

Известные ключи:
* ``settings`` — ``graph_schema.SETTINGS_KEYS`` (неизвестные ключи-расширения
  сохраняются в JSON, предупреждение не блокирует сохранение и запуск);
* ``data`` узла — ``graph_schema.NODE_DATA_KEYS`` по типу узла (общие
  ``NODE_COMMON_DATA_KEYS`` допустимы у всех типов, включая ``start``/``end``).

Порядок детерминирован: ключи внутри блока — по алфавиту (sorted), узлы — в
порядке документа. На каждый неизвестный ключ — ровно одно предупреждение
(``suggestion`` — ближайший известный ключ, если он есть).
"""

from __future__ import annotations

from ..graph_schema import NODE_DATA_KEYS, SETTINGS_KEYS
from .issues import warning as _warning
from .settings_schema import FieldSpec, SettingsSchema, unknown_key_warnings

__all__ = ['check_unknown_keys']

_SETTINGS_SCHEMA = SettingsSchema(
    fields={key: FieldSpec(type='any') for key in SETTINGS_KEYS},
)


def _data_schema(node_type):
    known = NODE_DATA_KEYS.get(node_type, frozenset())
    return SettingsSchema(fields={key: FieldSpec(type='any') for key in known})


def check_unknown_keys(raw):
    """Предупреждения ``unknown_key`` по ``settings`` и ``data`` узлов.

    Возвращает список :class:`ValidationIssue` (severity ``warning``):
    ``path='settings.<key>'`` или ``path='data.<key>'`` (с ``node_id``),
    необязательный ``suggestion`` и подсказка в ``message``.
    """
    issues = []
    settings = raw.get('settings') or {}
    for item in unknown_key_warnings(
        settings, _SETTINGS_SCHEMA, prefix='settings',
    ):
        issues.append(_warning(
            'unknown_key', item.message,
            path=item.path, suggestion=item.suggestion,
        ))
    for node in raw.get('nodes') or ():
        schema = _data_schema(node.get('type'))
        for item in unknown_key_warnings(
            node.get('data') or {}, schema, prefix='data',
        ):
            issues.append(_warning(
                'unknown_key', item.message,
                node_id=node.get('id'), path=item.path,
                suggestion=item.suggestion,
            ))
    return issues
