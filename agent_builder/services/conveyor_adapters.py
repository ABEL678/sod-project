"""Адаптеры исполнения задач конвейера: ВОР и отчёт по пакету (шаги 6.1, 6.3).

``graph_run`` остаётся в ``services/conveyor.py`` без изменений. Этот модуль
импортирует помощники конвейера (``_apply_task_outcome``, ``_apply_retry``,
``_complete_batch_if_done``) и ``store_batch_report`` из
``conveyor_lifecycle``; ``conveyor.py`` обращается к адаптерам ленивым
импортом (без циклического импорта на уровне модулей).

Правила: секреты и токен Вор-билдера — ни в события, ни в ``result_ref``, ни
в логи; в ``result_ref`` переносятся только метаданные ответа 201
(``spec_id``, ``vor_id``, ``metrics``, ``validation_errors``,
``output_reference``, ``status``).
"""

from __future__ import annotations

import logging
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from agent_builder.domain.conveyor import plan, rules, states
from agent_builder.models import AgentTask, AgentTaskEvent
from storage.domain.models import DocumentVersion

from .conveyor import (
    _apply_retry,
    _apply_task_outcome,
    _complete_batch_if_done,
)
from .conveyor_lifecycle import store_batch_report

__all__ = [
    'REPORT_TITLE',
    'build_vor_specs',
    'build_report_specs',
    'mark_task_running',
    'enqueue_vor_task',
    'run_report_task',
    'run_vor_task',
]

logger = logging.getLogger(__name__)

REPORT_TITLE = 'Отчёт по пакету'

#: Поля ответа 201 Вор-билдера, переносимые в ``result_ref`` (без секретов).
VOR_RESULT_FIELDS = (
    'spec_id', 'vor_id', 'metrics', 'validation_errors',
    'output_reference', 'status',
)


def build_vor_specs(items, discipline):
    """Спецификации задач ``vor_generation`` по составу якоря (как graph_run).

    Заголовки и id-ссылки — из общей ``plan.build_task_specs``; вид меняется
    на ``vor_generation``, в ``input_ref`` каждой задачи добавляется
    ``discipline``.
    """
    return tuple(
        plan.TaskSpec(
            title=spec.title,
            kind='vor_generation',
            input_ref={**spec.input_ref, 'discipline': discipline},
        )
        for spec in plan.build_task_specs(items)
    )


def build_report_specs():
    """Ровно одна задача ``report``: состав якоря не собирается."""
    return (
        plan.TaskSpec(title=REPORT_TITLE, kind='report', input_ref={}),
    )


def mark_task_running(task) -> int:
    """Перевести ``pending → running``, ``attempts += 1`` (без события).

    Общий шаг роутинга ВОР/отчёта для диспетчера и ручного запуска; возвращает
    номер попытки.
    """
    states.ensure_transition('task', task.status, 'running')
    attempt_no = (task.attempts or 0) + 1
    task.status = AgentTask.TaskStatus.RUNNING
    task.attempts = attempt_no
    task.save(allow_status_change=True)
    return attempt_no


def enqueue_vor_task(task_id):
    """Поставить Celery-задачу ``conveyor_run_vor_task`` (отказ брокера — WARNING)."""
    try:
        from agent_builder import tasks

        tasks.conveyor_run_vor_task.delay(task_id)
    except Exception as exc:  # pragma: no cover — сбой брокера не роняет транзакцию
        logger.warning(
            'конвейер: не удалось поставить задачу ВОР %s: %s', task_id, exc,
        )


def _vor_input_ref(task):
    """Безопасное чтение ``input_ref`` задачи ВОР."""
    ref = task.input_ref if isinstance(task.input_ref, dict) else {}
    return ref


def _load_spec_bytes(version_id):
    """Байты файла версии СО и имя файла для multipart (FieldFile ``file``).

    Исключение → ``(None, None, 'invalid_input')``: задача не может быть
    исполнена, ретраить бессмысленно.
    """
    try:
        version = (
            DocumentVersion.objects.select_related('document')
            .get(pk=version_id)
        )
        with version.file.open('rb') as handle:
            data = handle.read()
        filename = Path(version.file.name or '').name or 'spec.xlsx'
    except Exception as exc:
        logger.warning(
            'конвейер: не удалось прочитать файл версии %s для ВОР: %s',
            version_id, exc,
        )
        return None, None, 'invalid_input'
    if not data:
        logger.warning(
            'конвейер: файл версии %s для ВОР пуст', version_id,
        )
        return None, None, 'invalid_input'
    return data, filename, ''


def run_vor_task(task_id):
    """Исполнить задачу вида ``vor_generation`` (вызывается Celery-задачей).

    Сетевой вызов Вор-билдера (до 60 с) выполняется вне блокировки строки:
    под блокировкой — проверка ``running`` и чтение параметров, затем вызов,
    затем под блокировкой — запись итога. Если за время вызова задача ушла из
    ``running`` (стоп-кран), итог не перезаписывается (no-op).

    Исходы:
    * 201, ``validation_errors`` пуст → ``succeeded``, событие ``completed``;
    * 201, ``validation_errors`` непусты → ``awaiting_human``, событие
      ``escalated`` с ``meta={'reason': 'validation_errors'}`` (+ уведомление
      в ``_apply_task_outcome``);
    * таймаут/сеть/ошибка Вор-билдера → код ``unavailable``: retry-политика
      ``rules.can_retry`` → ``pending`` + ``retry``, иначе ``failed``;
    * нет файла версии/пустой файл → ``failed`` с кодом ``invalid_input``.
    """
    with transaction.atomic():
        task = (
            AgentTask.objects.select_for_update(of=('self',))
            .select_related('batch')
            .get(pk=task_id)
        )
        if task.status != AgentTask.TaskStatus.RUNNING:
            return task
        input_ref = _vor_input_ref(task)
        version_id = input_ref.get('document_version_id')
        discipline = str(input_ref.get('discipline') or '').strip()

    spec_bytes, spec_filename, input_error = _load_spec_bytes(version_id)
    payload = None
    unavailable = bool(input_error == '')
    if unavailable and spec_bytes is not None:
        try:
            from vor_builder.adapters import client as vor_builder_client
            from vor_builder.errors import (
                VorBuilderTimeoutError,
                VorBuilderError,
            )

            payload = vor_builder_client.call_vor_generations(
                discipline=discipline,
                spec_bytes=spec_bytes,
                spec_filename=spec_filename,
                generator_type='template',
            )
        except (VorBuilderTimeoutError, VorBuilderError) as exc:
            logger.warning(
                'конвейер: Вор-билдер недоступен для задачи %s: %s',
                task_id, exc,
            )
            unavailable = True

    with transaction.atomic():
        task = (
            AgentTask.objects.select_for_update(of=('self',))
            .select_related('batch')
            .get(pk=task_id)
        )
        if task.status != AgentTask.TaskStatus.RUNNING:
            return task
        batch = task.batch
        if input_error:
            _apply_task_outcome(
                task, AgentTask.TaskStatus.FAILED,
                event_kind=AgentTaskEvent.EventKind.FAILED, run=None,
                error_code=input_error,
            )
            _complete_batch_if_done(batch)
            transaction.on_commit(_enqueue_dispatch_tick_safe)
            return task
        if payload is None:
            code = 'unavailable'
            if rules.can_retry(code, task.attempts, batch.max_retries):
                _apply_retry(task, None, code)
            else:
                _apply_task_outcome(
                    task, AgentTask.TaskStatus.FAILED,
                    event_kind=AgentTaskEvent.EventKind.FAILED, run=None,
                    error_code=code,
                )
            _complete_batch_if_done(batch)
            transaction.on_commit(_enqueue_dispatch_tick_safe)
            return task
        validation_errors = payload.get('validation_errors') or []
        if not isinstance(validation_errors, (list, tuple)):
            validation_errors = [validation_errors]
        task.result_ref = {
            key: payload.get(key) for key in VOR_RESULT_FIELDS
        }
        task.save(update_fields=['result_ref'])
        if validation_errors:
            _apply_task_outcome(
                task, AgentTask.TaskStatus.AWAITING_HUMAN,
                event_kind=AgentTaskEvent.EventKind.ESCALATED, run=None,
                error_code='', meta={'reason': 'validation_errors'},
            )
        else:
            _apply_task_outcome(
                task, AgentTask.TaskStatus.SUCCEEDED,
                event_kind=AgentTaskEvent.EventKind.COMPLETED, run=None,
                error_code='',
            )
        _complete_batch_if_done(batch)
        transaction.on_commit(_enqueue_dispatch_tick_safe)
    return task


def _enqueue_dispatch_tick_safe():
    """Тик диспетчера после итога ВОР (импорт из ``conveyor`` ленивый)."""
    from .conveyor import _enqueue_dispatch_tick

    _enqueue_dispatch_tick()


def run_report_task(task):
    """Исполнить задачу вида ``report`` (синхронно, быстро, без сети).

    Под блокировкой задачи: если статус не ``running`` — no-op. Иначе —
    ``store_batch_report(batch, user=None)``, ``result_ref =
    {"report_generated_at": <iso>}``, переход ``running → succeeded`` +
    событие ``completed`` (``actor_label='dispatcher'``, ``error_code=''``),
    затем ``_complete_batch_if_done``. Любое исключение из
    ``store_batch_report`` → задача ``failed`` с кодом ``report_failed``
    (тик не падает).
    """
    with transaction.atomic():
        locked = (
            AgentTask.objects.select_for_update(of=('self',))
            .select_related('batch')
            .get(pk=task.pk)
        )
        if locked.status != AgentTask.TaskStatus.RUNNING:
            return locked
        batch = locked.batch
        try:
            report = store_batch_report(batch, user=None)
        except Exception as exc:
            logger.warning(
                'конвейер: отчёт по пакету %s не сформирован: %s',
                batch.pk, exc,
            )
            _apply_task_outcome(
                locked, AgentTask.TaskStatus.FAILED,
                event_kind=AgentTaskEvent.EventKind.FAILED, run=None,
                error_code='report_failed',
            )
            _complete_batch_if_done(batch)
            return locked
        generated_at = (
            report.get('generated_at')
            if isinstance(report, dict) else None
        )
        locked.result_ref = {
            'report_generated_at': (
                generated_at or timezone.now().isoformat()
            ),
        }
        locked.save(update_fields=['result_ref'])
        _apply_task_outcome(
            locked, AgentTask.TaskStatus.SUCCEEDED,
            event_kind=AgentTaskEvent.EventKind.COMPLETED, run=None,
            error_code='',
        )
        _complete_batch_if_done(batch)
        return locked
