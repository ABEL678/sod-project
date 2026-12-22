"""Реестр обработчиков шагов скилла для координатора (S-31a).

Шаги скилла:
- ``deterministic`` — исполняются кодом-обработчиком, зарегистрированным по
  имени ``SkillStep.action``;
- ``llm`` — исполняются координатором через существующий конвейер
  ``ai_checks.domain.llm_journal.complete_and_log`` (LLMProvider + журнал).

Неизвестное действие/обработчик — deny (координатор останавливает прогон и
эскалирует человеку). Сборщик/верификатор S-15/S-16 и прочие будущие
сервисы регистрируют свои обработчики здесь (``register_handler``); сам
координатор их не реализует. Обработчик получает только контекст,
собранный из выданной версии скилла и разрешённых входов.

Контракт обработчика::

    def handler(context: dict) -> dict | None: ...
    register_handler('parse_section_index', handler)

``context`` содержит ``correlation_id``, ``run_id``, ``task_id``,
``position_code``, ``skill`` (code/version), ``step`` (step_id/kind/
action/prompt_ref/description/requires_citations/tools), ``inputs``
(только объявленные скиллом входы) и ``previous_outputs`` (результаты
уже завершённых шагов этого прогона). Возврат — JSON-сериализуемый dict
(или ``None`` = пустой результат). Исключение обработчика — ошибка шага
(повторяется в пределах лимита попыток шага).
"""

from __future__ import annotations

import logging
from threading import RLock

logger = logging.getLogger(__name__)

_LOCK = RLock()
_HANDLERS: dict[str, object] = {}


def register_handler(action: str, handler):
    """Зарегистрировать обработчик детерминированного шага (по action)."""
    name = (action or '').strip()
    if not name:
        raise ValueError('action обработчика не может быть пустым.')
    if not callable(handler):
        raise TypeError('Обработчик шага должен быть callable.')
    with _LOCK:
        _HANDLERS[name] = handler
    return handler


def unregister_handler(action: str) -> None:
    """Снять обработчик (для тестов и переконфигурации)."""
    with _LOCK:
        _HANDLERS.pop((action or '').strip(), None)


def get_handler(action: str):
    """Обработчик по имени действия; ``None`` — неизвестный шаг (deny)."""
    with _LOCK:
        return _HANDLERS.get((action or '').strip())


def registered_handlers() -> tuple[str, ...]:
    with _LOCK:
        return tuple(sorted(_HANDLERS))


def _noop_handler(context: dict) -> dict:
    """Безопасный штатный обработчик: ничего не делает, возвращает пустой итог."""
    return {'noop': True, 'step_id': context.get('step', {}).get('step_id', '')}


register_handler('noop', _noop_handler)
