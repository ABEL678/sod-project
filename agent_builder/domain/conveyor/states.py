"""Статусные машины конвейера ИИ-задач (пакет ``agent-task-conveyor``, шаг 1.1).

Чистые данные и функции без Django-моделей: таблицы переходов пакета
``AgentTaskBatch`` и задачи ``AgentTask``, проверки перехода. Все смены
статусов выполняют сервисы конвейера; домен лишь отвечает на вопрос,
разрешён ли переход.

Семантика переходов:

* ``running → pending`` (задача) — повторная постановка (retry) после
  завершения попытки с транзиентным кодом ошибки;
* ``stopping`` (пакет) — стоп-кран в процессе: идущие запуски отменяются
  существующим механизмом отмены рантайма, ожидающие задачи переходят в
  ``cancelled``, затем пакет → ``cancelled``;
* ``completed`` (пакет) — все задачи в терминальном статусе;
* выход за известные статусы — запрет (fail-closed): неизвестный статус
  не считается разрешённым.
"""

from django.core.exceptions import ValidationError

__all__ = [
    'BATCH_STATUSES',
    'TASK_STATUSES',
    'BATCH_TRANSITIONS',
    'TASK_TRANSITIONS',
    'TERMINAL_BATCH_STATUSES',
    'TERMINAL_TASK_STATUSES',
    'can_transition',
    'ensure_transition',
]

BATCH_STATUSES = ('draft', 'running', 'paused', 'stopping', 'cancelled', 'completed')
TASK_STATUSES = ('pending', 'running', 'awaiting_human', 'succeeded', 'failed', 'cancelled', 'skipped')

BATCH_TRANSITIONS = {
    'draft': {'running', 'cancelled'},
    'running': {'paused', 'stopping', 'completed'},
    'paused': {'running', 'stopping', 'completed'},
    'stopping': {'cancelled'},
    'cancelled': frozenset(),
    'completed': frozenset(),
}
TASK_TRANSITIONS = {
    'pending': {'running', 'cancelled', 'skipped'},
    'running': {'succeeded', 'failed', 'awaiting_human', 'pending', 'cancelled'},
    'awaiting_human': {'running', 'succeeded', 'failed', 'cancelled'},
    'succeeded': frozenset(),
    'failed': frozenset(),
    'cancelled': frozenset(),
    'skipped': frozenset(),
}

TERMINAL_BATCH_STATUSES = frozenset({'cancelled', 'completed'})
TERMINAL_TASK_STATUSES = frozenset({'succeeded', 'failed', 'cancelled', 'skipped'})

# Таблицы переходов по имени сущности; неизвестная сущность — запрет.
_TRANSITIONS = {
    'batch': BATCH_TRANSITIONS,
    'task': TASK_TRANSITIONS,
}


def can_transition(entity: str, current: str, new: str) -> bool:
    """Разрешён ли переход ``current → new`` для сущности ``entity``.

    ``entity`` — ``'batch'`` (пакет) или ``'task'`` (задача). Выход за
    известные статусы или неизвестная сущность — ``False`` (fail-closed).
    """
    transitions = _TRANSITIONS.get(entity)
    if transitions is None:
        return False
    if current not in transitions or new not in transitions:
        return False
    return new in transitions[current]


def ensure_transition(entity: str, current: str, new: str) -> None:
    """Требовать разрешённый переход; иначе ``ValidationError``.

    Код ошибки — ``invalid_transition``; сообщение —
    «{current} → {new} запрещён для {entity}».
    """
    if not can_transition(entity, current, new):
        raise ValidationError(
            f'{current} → {new} запрещён для {entity}',
            code='invalid_transition',
        )
