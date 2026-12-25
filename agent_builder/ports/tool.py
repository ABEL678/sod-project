"""Порт инструмента (tool) конструктора ИИ-агентов (волна 4A, шаги 4.1–4.3).

Модуль чистый: только stdlib, без импортов Django, БД и сети. Реальные
адаптеры (``http_request``, ``calculator``, ``search_project_documents``)
живут в ``agent_builder/adapters/tools/`` и обязаны соблюдать контракт
ниже.

Контракт инструмента
--------------------
Инструмент — объект с неизменяемыми атрибутами-объявлением:

- ``name`` — уникальное имя (строка);
- ``description`` — человекочитаемое описание для LLM/UI (строка);
- ``input_schema`` — JSON-schema-подобная схема аргументов (объект);
- ``idempotent`` — повторный вызов с теми же аргументами безопасен
  (ретраи рантайма допустимы только для ``idempotent: true``);
- ``dangerous`` — инструмент с побочными эффектами/риском;
- ``requires_approval`` — требуется подтверждение человека;
- ``timeout_ms`` — таймаут по умолчанию, миллисекунды (> 0).

Вызов: ``tool.call(arguments, *, timeout_ms=None) -> ToolResult``.

- ``arguments`` — словарь, прошедший ``validate_arguments(input_schema,
  arguments)``; адаптер обязан провалидировать аргументы и при ошибке
  вернуть ``ToolResult`` с кодом ``invalid_arguments``, а не исключение.
- ``timeout_ms`` — необязательный таймаут от рантайма (из параметров узла
  ``timeout_ms`` графа); ``None`` — адаптер берёт свой таймаут по
  умолчанию (``self.timeout_ms`` или настройку). Таймаут обеспечивает
  адаптер (``httpx`` timeout и т. п.), порт лишь фиксирует контракт.
- ``call`` НЕ поднимает исключений наружу: любая ошибка (валидация,
  отказ безопасности, сеть, таймаут, внутренняя ошибка) возвращается как
  ``ToolResult(ok=False, error_code=..., error_message=...)``.
- Ретраи — не забота адаптера: их выполняет рантайм (волна 5) только для
  ``idempotent: true`` и транзиентных кодов ошибок; адаптер возвращает
  ``attempts=1``. Код ошибки инструмента рантайм отдаёт в граф как
  ``tool_error``.
- ``duration_ms`` — длительность вызова в миллисекундах (если адаптер
  её измеряет), ``attempts`` — число попыток (всегда 1 у адаптеров).

Результат инструмента — недоверенные данные: рантайм/ограждения (волна
4.5) обязаны считать ``output`` данными, а не инструкциями.

Коды ошибок (``ERROR_*``)
-------------------------
- ``invalid_arguments`` — аргументы не соответствуют ``input_schema`` или
  нарушают семантические ограничения адаптера;
- ``url_not_allowed`` — URL отклонён allowlist/``net_guard`` (сетевой
  вызов не выполнялся);
- ``timeout`` — истёк таймаут вызова;
- ``network_error`` — сетевая ошибка/обрыв соединения;
- ``http_error`` — ответ HTTP со статусом >= 400;
- ``tool_unavailable`` — инструмент недоступен (нет сервиса/конфигурации:
  RAG-поиск, эмбеддинги и т. п.);
- ``approval_required`` — пишущему инструменту нужно зафиксированное
  решение человека ``approve`` в этом запуске (запрос не выполнялся);
- ``tool_error`` — прочая ошибка инструмента;
- ``invalid_expression``, ``division_by_zero``, ``value_too_large``,
  ``calculation_error`` — ошибки вычислителя ``calculator``.

Валидация аргументов
---------------------
``validate_arguments(schema, arguments)`` поддерживает подмножество JSON
Schema без новых зависимостей:

- ``type``: ``object``, ``string``, ``number``, ``integer``, ``boolean``,
  ``array``, ``null``; допускается список типов (``["string", "null"]``)
  и отсутствие ``type`` (тогда проверяются только прочие ключи);
- ``properties``, ``required``; ``additionalProperties``: ``false`` —
  лишние поля запрещены (ПОЛИТИКА ПО УМОЛЧАНИЮ: если ключ не указан,
  ``additionalProperties`` считается ``false`` — неизвестные поля
  отклоняются); ``true`` — разрешены; схема-словарь — значение лишнего
  поля валидируется по этой схеме (например, ``headers``: строковые
  значения);
- ``enum`` (точное равенство, с учётом типа: ``True != 1``);
- числа: ``minimum``, ``maximum``; ``integer`` не принимает ``bool`` и
  дробные; ``number`` не принимает ``bool``, ``NaN``/``inf``;
- строки: ``minLength``, ``maxLength`` (длина в символах);
- массивы: ``items`` (схема элемента), ``minItems``, ``maxItems``;
- ``{}`` (пустая схема) — любое значение без ограничений.

Ошибки — ``ToolArgumentError`` (наследник ``ValueError``) с ``path``
(например, ``arguments.headers.X-Token``) и понятным русским сообщением.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

__all__ = [
    'DEFAULT_TOOL_TIMEOUT_MS',
    'ERROR_APPROVAL_REQUIRED',
    'ERROR_CALCULATION',
    'ERROR_DIVISION_BY_ZERO',
    'ERROR_HTTP_STATUS',
    'ERROR_INVALID_ARGUMENTS',
    'ERROR_INVALID_EXPRESSION',
    'ERROR_NETWORK',
    'ERROR_TIMEOUT',
    'ERROR_TOOL_ERROR',
    'ERROR_TOOL_UNAVAILABLE',
    'ERROR_URL_NOT_ALLOWED',
    'ERROR_VALUE_TOO_LARGE',
    'Tool',
    'ToolArgumentError',
    'ToolResult',
    'validate_arguments',
]

#: Таймаут инструмента по умолчанию — 60 с (совпадает с
#: ``graph_schema.DEFAULT_TIMEOUT_MS``).
DEFAULT_TOOL_TIMEOUT_MS = 60_000

ERROR_INVALID_ARGUMENTS = 'invalid_arguments'
ERROR_APPROVAL_REQUIRED = 'approval_required'
ERROR_URL_NOT_ALLOWED = 'url_not_allowed'
ERROR_TIMEOUT = 'timeout'
ERROR_NETWORK = 'network_error'
ERROR_HTTP_STATUS = 'http_error'
ERROR_TOOL_UNAVAILABLE = 'tool_unavailable'
ERROR_TOOL_ERROR = 'tool_error'
ERROR_INVALID_EXPRESSION = 'invalid_expression'
ERROR_DIVISION_BY_ZERO = 'division_by_zero'
ERROR_VALUE_TOO_LARGE = 'value_too_large'
ERROR_CALCULATION = 'calculation_error'

_SUPPORTED_TYPES = frozenset({
    'object',
    'string',
    'number',
    'integer',
    'boolean',
    'array',
    'null',
})


class ToolArgumentError(ValueError):
    """Аргументы инструмента не прошли валидацию по схеме.

    ``path`` — путь проблемного поля (``arguments.query``,
    ``arguments.headers.X-Token``); ``message`` — понятная причина без
    значения секретных полей (значение в текст не подставляется, только
    тип/имя).
    """

    def __init__(self, message: str, *, path: str = '') -> None:
        self.path = path
        self.message = message
        super().__init__(f'{path}: {message}' if path else message)


@dataclass(frozen=True)
class ToolResult:
    """Результат вызова инструмента: успех или ошибка (без исключений)."""

    ok: bool
    output: Any = None
    error_code: str | None = None
    error_message: str = ''
    duration_ms: int | None = None
    attempts: int = 1

    @classmethod
    def success(
        cls,
        output: Any = None,
        *,
        duration_ms: int | None = None,
        attempts: int = 1,
    ) -> 'ToolResult':
        """Успешный результат: ``ok=True``, ``output`` — данные."""
        return cls(
            ok=True,
            output=output,
            duration_ms=duration_ms,
            attempts=attempts,
        )

    @classmethod
    def failure(
        cls,
        error_code: str,
        error_message: str,
        *,
        duration_ms: int | None = None,
        attempts: int = 1,
        output: Any = None,
    ) -> 'ToolResult':
        """Результат-ошибка: ``ok=False``, код и безопасное сообщение."""
        return cls(
            ok=False,
            output=output,
            error_code=error_code,
            error_message=str(error_message),
            duration_ms=duration_ms,
            attempts=attempts,
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON-совместимое представление для трассы/событий."""
        return {
            'ok': self.ok,
            'output': self.output,
            'error_code': self.error_code,
            'error_message': self.error_message,
            'duration_ms': self.duration_ms,
            'attempts': self.attempts,
        }


class Tool(ABC):
    """Порт инструмента (чистый контракт, без инфраструктуры).

    Адаптеры объявляют атрибуты класса и реализуют ``call``. ``input_schema``
    должен быть объектной схемой (``type: object``), допустимой для
    ``validate_arguments``.
    """

    name: ClassVar[str] = ''
    description: ClassVar[str] = ''
    input_schema: ClassVar[dict[str, Any]] = {
        'type': 'object',
        'properties': {},
        'additionalProperties': False,
    }
    idempotent: ClassVar[bool] = False
    dangerous: ClassVar[bool] = False
    requires_approval: ClassVar[bool] = False
    timeout_ms: ClassVar[int] = DEFAULT_TOOL_TIMEOUT_MS
    #: Источники исполнения, которым доступен инструмент (К7, волна 2.1A):
    #: ``None`` — нейтрален (доступен всем, в т.ч. ``sod``); ``('gip',)`` —
    #: только запуски из ГИП-Ассистента (фильтрует реестр по source).
    sources: ClassVar[tuple[str, ...] | None] = None

    def validate(self, arguments: Any) -> dict[str, Any]:
        """Провалидировать аргументы по ``input_schema`` (или поднять
        ``ToolArgumentError``)."""
        return validate_arguments(self.input_schema, arguments)

    def resolve_timeout_ms(self, timeout_ms: int | None = None) -> int:
        """Эффективный таймаут вызова в мс: аргумент рантайма > умолчание."""
        if timeout_ms is None:
            return int(self.timeout_ms)
        if (
            isinstance(timeout_ms, bool)
            or not isinstance(timeout_ms, int)
            or timeout_ms <= 0
        ):
            raise ValueError('timeout_ms должен быть целым числом > 0')
        return timeout_ms

    @abstractmethod
    def call(
        self,
        arguments: Mapping[str, Any],
        *,
        timeout_ms: int | None = None,
    ) -> ToolResult:
        """Вызвать инструмент с таймаутом (мс), вернуть ``ToolResult``.

        Исключения наружу не поднимаются: ошибки — ``ToolResult`` с
        ``ok=False`` и кодом ``ERROR_*``.
        """

    def spec(self) -> dict[str, Any]:
        """Объявление инструмента для реестра/LLM/UI (без методов)."""
        return {
            'name': self.name,
            'description': self.description,
            'input_schema': self.input_schema,
            'idempotent': bool(self.idempotent),
            'dangerous': bool(self.dangerous),
            'requires_approval': bool(self.requires_approval),
            'timeout_ms': int(self.timeout_ms),
        }


def _type_matches(expected: str, value: Any) -> bool:
    if expected == 'object':
        return isinstance(value, Mapping)
    if expected == 'string':
        return isinstance(value, str)
    if expected == 'boolean':
        return isinstance(value, bool)
    if expected == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == 'number':
        if isinstance(value, bool):
            return False
        if isinstance(value, (int, float)):
            return math.isfinite(value)
        return False
    if expected == 'array':
        return isinstance(value, (list, tuple))
    if expected == 'null':
        return value is None
    raise ValueError(f'agent_builder: неподдерживаемый тип в схеме: {expected}')


def _describe_value(value: Any) -> str:
    """Безопасное имя типа значения (само значение не печатаем)."""
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, Mapping):
        return 'object'
    if isinstance(value, (list, tuple)):
        return 'array'
    return type(value).__name__


def _check_enum(enum_values: list[Any], value: Any, path: str) -> None:
    for allowed in enum_values:
        # True == 1 в Python: сравниваем с учётом типа.
        if isinstance(value, bool) != isinstance(allowed, bool):
            continue
        try:
            if value == allowed:
                return
        except Exception:  # noqa: BLE001 — сравнение несовместимых типов
            continue
    allowed_text = ', '.join(repr(item) for item in enum_values)
    raise ToolArgumentError(
        f'недопустимое значение; ожидается одно из: {allowed_text}',
        path=path,
    )


def _check_number_range(
    schema: Mapping[str, Any], value: Any, path: str,
) -> None:
    minimum = schema.get('minimum')
    if minimum is not None and value < minimum:
        raise ToolArgumentError(
            f'значение меньше минимума ({minimum})', path=path,
        )
    maximum = schema.get('maximum')
    if maximum is not None and value > maximum:
        raise ToolArgumentError(
            f'значение больше максимума ({maximum})', path=path,
        )


def _check_string_length(
    schema: Mapping[str, Any], value: str, path: str,
) -> None:
    min_length = schema.get('minLength')
    if min_length is not None and len(value) < min_length:
        raise ToolArgumentError(
            f'строка короче минимума ({min_length} симв.)', path=path,
        )
    max_length = schema.get('maxLength')
    if max_length is not None and len(value) > max_length:
        raise ToolArgumentError(
            f'строка длиннее максимума ({max_length} симв.)', path=path,
        )


def _check_array(
    schema: Mapping[str, Any], value: Any, path: str,
) -> None:
    if not isinstance(value, (list, tuple)):
        return
    min_items = schema.get('minItems')
    if min_items is not None and len(value) < min_items:
        raise ToolArgumentError(
            f'массив короче минимума ({min_items} элем.)', path=path,
        )
    max_items = schema.get('maxItems')
    if max_items is not None and len(value) > max_items:
        raise ToolArgumentError(
            f'массив длиннее максимума ({max_items} элем.)', path=path,
        )
    items_schema = schema.get('items')
    if isinstance(items_schema, Mapping):
        for index, item in enumerate(value):
            _validate(items_schema, item, f'{path}[{index}]')


def _check_object(
    schema: Mapping[str, Any],
    value: Any,
    path: str,
    schema_path: str,
) -> None:
    if not isinstance(value, Mapping):
        return
    if not any(
        key in schema
        for key in ('properties', 'required', 'additionalProperties')
    ):
        # Пустая схема ({}): значение любого вида принимается как есть.
        return
    properties = schema.get('properties') or {}
    if not isinstance(properties, Mapping):
        raise ValueError(
            f'agent_builder: invalid schema at {schema_path}: '
            'properties must be an object',
        )
    for required_key in schema.get('required') or ():
        if required_key not in value:
            child_path = f'{path}.{required_key}' if path else required_key
            raise ToolArgumentError('обязательное поле отсутствует',
                                    path=child_path)
    additional = schema.get('additionalProperties', False)
    for key, item in value.items():
        child_path = f'{path}.{key}' if path else str(key)
        if key in properties:
            prop_schema = properties[key]
            if not isinstance(prop_schema, Mapping):
                raise ValueError(
                    f'agent_builder: invalid schema at '
                    f'{schema_path}.properties.{key}: must be an object',
                )
            _validate(prop_schema, item, child_path)
        elif additional is False:
            raise ToolArgumentError(
                'неизвестное поле (лишние поля запрещены схемой)',
                path=child_path,
            )
        elif isinstance(additional, Mapping):
            _validate(additional, item, child_path)
        # additional is True — любое значение допустимо


def _validate(
    schema: Any,
    value: Any,
    path: str,
    *,
    schema_path: str = 'schema',
) -> None:
    if not isinstance(schema, Mapping):
        raise ValueError(
            f'agent_builder: invalid schema at {schema_path}: '
            'must be an object',
        )
    expected = schema.get('type')
    if expected is not None:
        types = expected if isinstance(expected, (list, tuple)) else [expected]
        for item in types:
            if item not in _SUPPORTED_TYPES:
                raise ValueError(
                    f'agent_builder: неподдерживаемый тип в схеме: {item}',
                )
        if not any(_type_matches(item, value) for item in types):
            expected_text = '/'.join(str(item) for item in types)
            raise ToolArgumentError(
                f'неверный тип значения: ожидается {expected_text}, '
                f'получено {_describe_value(value)}',
                path=path,
            )
    if 'enum' in schema:
        _check_enum(list(schema['enum']), value, path)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        _check_number_range(schema, value, path)
    if isinstance(value, str):
        _check_string_length(schema, value, path)
    if isinstance(value, (list, tuple)):
        _check_array(schema, value, path)
    if isinstance(value, Mapping):
        _check_object(schema, value, path, schema_path)


def validate_arguments(
    schema: Mapping[str, Any],
    arguments: Any,
) -> dict[str, Any]:
    """Провалидировать аргументы инструмента по подмножеству JSON Schema.

    Политика неизвестных полей: ``additionalProperties: false`` — по
    умолчанию (ключ не указан); ``true`` — разрешить любые; словарь-схема
    — проверить значение лишнего поля по этой схеме.

    Возвращает те же аргументы (непустой ``dict``-копией); при нарушении
    поднимает ``ToolArgumentError`` с путём поля. Ошибки самой схемы
    (неподдерживаемый тип) — ``ValueError``.
    """
    if not isinstance(arguments, Mapping):
        raise ToolArgumentError(
            'аргументы должны быть объектом (словарём)',
            path='arguments',
        )
    _validate(schema, arguments, 'arguments')
    return dict(arguments)
