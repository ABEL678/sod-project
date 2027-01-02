"""Сервисы конвейера ИИ-задач (шаг 2.1, change ``agent-task-conveyor``).

Тонкий сервисный слой поверх домена Шага 1: создание пакета и задач из
состава якоря, ручной запуск пакета и задачи, идемпотентная сверка задач с
их запусками. Правила:

* переходы статусов — только через ``domain.conveyor.states.ensure_transition``
  и ``save(allow_status_change=True)``;
* каждое действие пишет событие ``AgentTaskEvent`` (append-only);
* операции транзакционны (``transaction.atomic()``);
* ошибки — ``ValidationError`` с ``code`` (явная валидация якоря ДО
  ``create`` — UI получает ``ValidationError``, а не ``IntegrityError``);
* запуск графа — через существующий сервис ``services.runs.create_run``
  (никаких ORM-вставок ``AgentRun`` в обход сервиса);
* ``input_ref`` и ``meta`` событий — соответствуют согласованному контракту.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from agent_builder.domain.conveyor import guards, plan, rules, states
from agent_builder.models import (
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)
from storage.domain.models import Document, Section
from waves.domain.models import Increment, IncrementItem, Wave

from .runs import create_run

__all__ = [
    'ANCHOR_TYPES',
    'SUPPORTED_KINDS',
    'create_batch',
    'preview_task_count',
    'start_batch',
    'start_task',
    'sync_batch_tasks',
]

ANCHOR_TYPES = ('wave', 'increment', 'section')
#: Виды задач, исполняемые в шаге 2 (остальные адаптеры — шаги 3–6).
SUPPORTED_KINDS = ('graph_run',)

SYNC_TASK_STATUSES = (
    AgentTask.TaskStatus.RUNNING,
    AgentTask.TaskStatus.AWAITING_HUMAN,
)


def _anchor_model(anchor_type):
    return {
        'wave': Wave,
        'increment': Increment,
        'section': Section,
    }.get(anchor_type)


def _resolve_anchor(project, anchor_type, anchor_id):
    """Якорь проекта по типу и id; чужой/несуществующий → ``anchor_invalid``.

    Явная проверка до любой записи в БД: UI получает ValidationError (400
    на форме), а не IntegrityError. Для ``Increment`` и ``Wave`` — FK
    ``project``, для ``Section`` — проект раздела.
    """
    model = _anchor_model(anchor_type)
    if model is None:
        raise ValidationError(
            f'Неизвестный тип якоря: {anchor_type!r}',
            code='anchor_invalid',
        )
    try:
        pk = int(str(anchor_id).strip())
    except (TypeError, ValueError):
        raise ValidationError(
            'Якорь не найден в проекте.',
            code='anchor_invalid',
        ) from None
    if pk <= 0:
        raise ValidationError(
            'Якорь не найден в проекте.',
            code='anchor_invalid',
        )
    anchor = model.objects.filter(pk=pk, project=project).first()
    if anchor is None:
        raise ValidationError(
            'Якорь не найден в проекте.',
            code='anchor_invalid',
        )
    return anchor


def _collect_anchor_items(project, anchor_type, anchor):
    """Позиции состава якоря: кортежи ``(document_id, title, version_id)``.

    Общая функция для ``create_batch`` и ``preview_task_count`` (DRY):
    * ``increment`` — позиции состава ``IncrementItem`` (ссылки на версии);
    * ``section`` — документы раздела с текущей версией на момент вызова;
    * ``wave`` — все комплекты цикла (позиции каждого комплекта).

    Порядок детерминирован; дубликаты не схлопываются (задача привязана к
    позиции состава).
    """
    if anchor_type == 'increment':
        items = (
            IncrementItem.objects.filter(increment=anchor)
            .select_related('document_version__document')
            .order_by('pk')
        )
        return [
            (
                item.document_version.document_id,
                item.document_version.document.name,
                item.document_version_id,
            )
            for item in items
        ]
    if anchor_type == 'section':
        documents = (
            Document.objects.filter(
                section=anchor, project=project, is_deleted=False,
            )
            .exclude(current_version__isnull=True)
            .select_related('current_version')
            .order_by('pk')
        )
        return [
            (document.pk, document.name, document.current_version_id)
            for document in documents
        ]
    # Якорь — цикл работ: комплекты цикла в порядке номеров.
    increments = (
        Increment.objects.filter(project=project, wave=anchor)
        .order_by('number', 'pk')
    )
    items = (
        IncrementItem.objects.filter(increment__in=increments)
        .select_related('document_version__document')
        .order_by('increment__number', 'increment_id', 'pk')
    )
    return [
        (
            item.document_version.document_id,
            item.document_version.document.name,
            item.document_version_id,
        )
        for item in items
    ]


def create_batch(*, project, anchor_type, anchor_id, name, mode, kind, graph,
                 max_parallel, max_retries, task_timeout_s, created_by):
    """Создать пакет ИИ-задач (``draft``) и задачи по составу якоря.

    Порядок проверок (каждая — до записи в БД):
    1. лимиты (``rules.validate_limits`` → ``limits_invalid``);
    2. режим и вид задачи (``guards.validate_batch_mode``);
    3. якорь проекта (``anchor_invalid``);
    4. вид задачи шага 2 — только ``graph_run`` (иначе ``adapter_missing``),
       граф обязателен и принадлежит компании проекта (иначе ``graph_invalid``);
    5. состав якоря → ``build_task_specs``; пусто → ``anchor_empty``;
    6. атомарно: пакет, задачи (``pending``), одно событие ``created``
       уровня пакета с ``meta`` ``{anchor_type, anchor_id, kind, task_count}``.
    """
    rules.validate_limits(max_parallel, max_retries, task_timeout_s)
    guards.validate_batch_mode(mode, {kind})
    anchor = _resolve_anchor(project, anchor_type, anchor_id)
    if kind not in SUPPORTED_KINDS:
        raise ValidationError(
            f'Тип задачи {kind!r} в шаге 2 не поддерживается.',
            code='adapter_missing',
        )
    if (
        graph is None
        or getattr(graph, 'pk', None) is None
        or graph.company_id != project.company_id
    ):
        raise ValidationError(
            'Граф не найден в компании проекта.',
            code='graph_invalid',
        )
    items = _collect_anchor_items(project, anchor_type, anchor)
    specs = plan.build_task_specs(items)
    if not specs:
        raise ValidationError(
            'Состав якоря пуст — задачи не из чего создать.',
            code='anchor_empty',
        )
    with transaction.atomic():
        batch = AgentTaskBatch.objects.create(
            company=project.company,
            project=project,
            wave=anchor if anchor_type == 'wave' else None,
            increment=anchor if anchor_type == 'increment' else None,
            section=anchor if anchor_type == 'section' else None,
            name=name,
            mode=mode,
            status=AgentTaskBatch.BatchStatus.DRAFT,
            max_parallel=max_parallel,
            max_retries=max_retries,
            task_timeout_s=task_timeout_s,
            created_by=created_by,
        )
        AgentTask.objects.bulk_create([
            AgentTask(
                batch=batch,
                kind=spec.kind,
                title=spec.title,
                graph=graph,
                input_ref=spec.input_ref,
                status=AgentTask.TaskStatus.PENDING,
            )
            for spec in specs
        ])
        AgentTaskEvent.objects.create(
            batch=batch,
            task=None,
            kind=AgentTaskEvent.EventKind.CREATED,
            actor=created_by,
            meta={
                'anchor_type': anchor_type,
                'anchor_id': anchor.pk,
                'kind': kind,
                'task_count': len(specs),
            },
        )
    return batch


def preview_task_count(project, anchor_type, anchor_id) -> int:
    """Число задач для будущего пакета (без записи в БД).

    Тот же алгоритм состава, что у ``create_batch`` (общая
    ``_collect_anchor_items``). Некорректный якорь → ``anchor_invalid``.
    """
    anchor = _resolve_anchor(project, anchor_type, anchor_id)
    items = _collect_anchor_items(project, anchor_type, anchor)
    return len(plan.build_task_specs(items))


def start_batch(batch, user):
    """Перевести пакет ``draft → running`` и записать событие ``started``.

    Повторный вызов отклоняется ``invalid_transition`` (переход
    ``running → running`` запрещён статусной машиной).
    """
    with transaction.atomic():
        states.ensure_transition('batch', batch.status, 'running')
        batch.status = AgentTaskBatch.BatchStatus.RUNNING
        batch.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=batch,
            task=None,
            kind=AgentTaskEvent.EventKind.STARTED,
            actor=user,
        )
    return batch


def start_task(task, user):
    """Ручной запуск задачи пакета в режиме ``manual``.

    Проверки: пакет в ``running`` (иначе ``batch_not_running``), задача
    ``pending`` (иначе ``task_not_pending``), вид ``graph_run`` и граф заданы
    (иначе ``adapter_missing``). Запуск создаётся существующим сервисом
    ``create_run`` (последняя версия графа); в той же транзакции задача
    переходит ``pending → running``, ``attempts += 1``, ``agent_run = run`` и
    пишется событие ``started`` (actor=user, run=run).
    """
    with transaction.atomic():
        batch = task.batch
        if batch.status != AgentTaskBatch.BatchStatus.RUNNING:
            raise ValidationError(
                'Пакет не в статусе «В работе» — задача не может стартовать.',
                code='batch_not_running',
            )
        if task.status != AgentTask.TaskStatus.PENDING:
            raise ValidationError(
                'Запускать можно только ожидающую задачу.',
                code='task_not_pending',
            )
        if task.kind != 'graph_run' or not task.graph_id:
            raise ValidationError(
                'Адаптер для задачи недоступен.',
                code='adapter_missing',
            )
        version = (
            AgentGraphVersion.objects.select_related('graph')
            .filter(graph_id=task.graph_id)
            .order_by('-version', '-pk')
            .first()
        )
        if version is None:
            raise ValidationError(
                'У графа нет версии — запуск невозможен.',
                code='adapter_missing',
            )
        run = create_run(
            version,
            input={'document_version_id': task.input_ref.get('document_version_id')},
            user=user,
            company=batch.company,
            project=batch.project,
            created_by=user,
        )
        states.ensure_transition('task', task.status, 'running')
        task.status = AgentTask.TaskStatus.RUNNING
        task.attempts = (task.attempts or 0) + 1
        task.agent_run = run
        task.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=batch,
            task=task,
            kind=AgentTaskEvent.EventKind.STARTED,
            actor=user,
            run=run,
        )
    return task


def _task_event(task, kind, run, *, meta=None):
    """Служебное событие сверки: actor=None, actor_label='dispatcher'."""
    AgentTaskEvent.objects.create(
        batch=task.batch,
        task=task,
        kind=kind,
        actor=None,
        actor_label='dispatcher',
        run=run,
        meta=meta or {},
    )


def _apply_task_outcome(task, new_status, *, event_kind, run,
                        error_code=None, meta=None):
    """Перевести задачу в итоговый статус запуска и записать событие.

    Если задача уже в целевом статусе — no-op (идемпотентность, без дублей
    событий).
    """
    if task.status == new_status:
        return False
    states.ensure_transition('task', task.status, new_status)
    task.status = new_status
    if error_code is not None:
        task.error_code = str(error_code)[:64]
    task.save(allow_status_change=True)
    _task_event(task, event_kind, run, meta=meta)
    return True


def _sync_one_task(task):
    """Сверка одной задачи с её запуском (чистая операция без внешних эффектов)."""
    run = task.agent_run
    # Статус запуска перечитываем из БД: инстанс мог устареть (воркер пишет
    # статус своим процессом), кэшу инстанса не верим.
    run.refresh_from_db()
    run_status = run.status
    if run_status in (AgentRun.Status.QUEUED, AgentRun.Status.RUNNING):
        if task.status != AgentTask.TaskStatus.RUNNING:
            states.ensure_transition('task', task.status, 'running')
            task.status = AgentTask.TaskStatus.RUNNING
            task.save(allow_status_change=True)
        return False
    if run_status == AgentRun.Status.PAUSED_HUMAN:
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.AWAITING_HUMAN,
            event_kind=AgentTaskEvent.EventKind.ESCALATED, run=run,
            meta={'reason': 'hitl_pause'},
        )
    if run_status == AgentRun.Status.SUCCEEDED:
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.SUCCEEDED,
            event_kind=AgentTaskEvent.EventKind.COMPLETED, run=run,
        )
    if run_status == AgentRun.Status.FAILED:
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.FAILED,
            event_kind=AgentTaskEvent.EventKind.FAILED, run=run,
            error_code=run.error_code or 'failed',
        )
    if run_status == AgentRun.Status.CANCELLED:
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.CANCELLED,
            event_kind=AgentTaskEvent.EventKind.CANCELLED, run=run,
        )
    if run_status == AgentRun.Status.BUDGET_EXCEEDED:
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.FAILED,
            event_kind=AgentTaskEvent.EventKind.FAILED, run=run,
            error_code='budget_exceeded',
        )
    if run_status == AgentRun.Status.GUARDRAIL_BLOCKED:
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.FAILED,
            event_kind=AgentTaskEvent.EventKind.FAILED, run=run,
            error_code='guardrail_blocked',
        )
    return False


def sync_batch_tasks(batch):
    """Идемпотентная сверка задач пакета с их запусками.

    Отбираются только задачи с ``agent_run`` в статусах ``running`` /
    ``awaiting_human``. Одна задача = одна чистая операция сверки
    (``_sync_one_task``) — функцию можно переиспользовать из колбэка
    завершения/сверочного тика шага 3. События сверки служебные
    (``actor=None``, ``actor_label='dispatcher'``).

    После сверки, если все задачи пакета в терминальных статусах и пакет в
    ``running``, пакет переходит в ``completed`` + событие ``completed``
    (task=NULL, actor_label='dispatcher').
    """
    with transaction.atomic():
        tasks = list(
            AgentTask.objects.filter(
                batch=batch,
                agent_run__isnull=False,
                status__in=SYNC_TASK_STATUSES,
            )
            .select_related('agent_run')
            .order_by('pk')
        )
        for task in tasks:
            _sync_one_task(task)
        if batch.status == AgentTaskBatch.BatchStatus.RUNNING:
            statuses = list(
                AgentTask.objects.filter(batch=batch)
                .values_list('status', flat=True)
            )
            if statuses and all(
                status in states.TERMINAL_TASK_STATUSES for status in statuses
            ):
                states.ensure_transition('batch', batch.status, 'completed')
                batch.status = AgentTaskBatch.BatchStatus.COMPLETED
                batch.save(allow_status_change=True)
                AgentTaskEvent.objects.create(
                    batch=batch,
                    task=None,
                    kind=AgentTaskEvent.EventKind.COMPLETED,
                    actor=None,
                    actor_label='dispatcher',
                )
    return batch
