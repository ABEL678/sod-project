"""Сервисы конвейера ИИ-задач (шаги 2.1, 3.1–3.2, change ``agent-task-conveyor``).

Тонкий сервисный слой поверх домена: создание пакета и задач из состава
якоря, ручной запуск пакета и задачи, диспетчер (режимы ``semi``/``auto``),
retry-политика сверки, колбэк завершения запуска. Правила:

* переходы статусов — только через ``domain.conveyor.states.ensure_transition``
  и ``save(allow_status_change=True)``;
* каждое действие пишет событие ``AgentTaskEvent`` (append-only);
* операции транзакционны (``transaction.atomic()``);
* ошибки — ``ValidationError`` с ``code`` (явная валидация якоря ДО
  ``create`` — UI получает ``ValidationError``, а не ``IntegrityError``);
* запуск графа — через существующий сервис ``services.runs.create_run``
  с ``idempotency_key`` (защита от двойной постановки одной попытки);
* ``input_ref`` и ``meta`` событий — соответствуют согласованному контракту.
"""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from agent_builder.domain.conveyor import (
    dispatch as conveyor_dispatch,
    guards,
    plan,
    reporting,
    rules,
    states,
)
from agent_builder.models import (
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
    AgentTask,
    AgentTaskBatch,
    AgentTaskEvent,
)
from storage.domain.models import (
    Document,
    DocumentVersion,
    Section,
    SectionAssignment,
)
from waves.domain.models import Increment, IncrementItem, Wave

from .errors import InvalidRunStateError, RunServiceError
from .runs import cancel_run, create_run

__all__ = [
    'ANCHOR_TYPES',
    'SUPPORTED_KINDS',
    'create_batch',
    'preview_task_count',
    'start_batch',
    'start_task',
    'sync_batch_tasks',
    'dispatch_batch',
    'conveyor_on_run_finished',
    'stop_batch',
    'pause_batch',
    'resume_batch',
    'store_batch_report',
]

logger = logging.getLogger(__name__)

ANCHOR_TYPES = ('wave', 'increment', 'section')
#: Виды задач, исполняемые в шаге 2 (остальные адаптеры — шаги 3–6).
SUPPORTED_KINDS = ('graph_run',)

#: Режимы, в которых задачи запускает диспетчер (ручной не трогаем).
DISPATCH_MODES = (
    AgentTaskBatch.BatchMode.SEMI,
    AgentTaskBatch.BatchMode.AUTO,
)

SYNC_TASK_STATUSES = (
    AgentTask.TaskStatus.RUNNING,
    AgentTask.TaskStatus.AWAITING_HUMAN,
)

#: Терминальные статусы пакета (стоп-кран на них — no-op).
TERMINAL_BATCH_STATUSES = (
    AgentTaskBatch.BatchStatus.CANCELLED,
    AgentTaskBatch.BatchStatus.COMPLETED,
)

#: Активные статусы запуска (их гасит ``cancel_run``).
ACTIVE_RUN_STATUSES = (
    AgentRun.Status.QUEUED,
    AgentRun.Status.RUNNING,
    AgentRun.Status.PAUSED_HUMAN,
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


def _enqueue_dispatch_tick():
    """Поставить Celery-тик диспетчера (через ``on_commit``).

    Отказ постановки (брокер недоступен) не должен ломать основной сценарий
    (старт пакета, завершение запуска, финализацию): только WARNING.
    """
    try:
        from agent_builder import tasks

        tasks.conveyor_dispatch_tick.delay()
    except Exception as exc:  # pragma: no cover — сбой брокера не роняет транзакцию
        logger.warning(
            'конвейер: не удалось поставить тик диспетчера: %s', exc,
        )


def start_batch(batch, user):
    """Перевести пакет ``draft → running`` и записать событие ``started``.

    Повторный вызов отклоняется ``invalid_transition`` (переход
    ``running → running`` запрещён статусной машиной). Для режимов
    ``semi``/``auto`` после коммита ставится тик диспетчера — первая волна
    не ждёт минуту.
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
        if batch.mode in DISPATCH_MODES:
            transaction.on_commit(_enqueue_dispatch_tick)
    return batch


def start_task(task, user=None, *, actor_label=''):
    """Запуск задачи пакета: ручной (``user``) или диспетчером (``user=None``).

    Проверки (под блокировкой строки задачи — TOCTOU-fix: двойной клик или
    гонка с диспетчером даёт ``task_not_pending``): пакет в ``running``
    (``batch_not_running``), задача ``pending`` (``task_not_pending``), вид
    ``graph_run`` и граф заданы (``adapter_missing``). Запуск создаётся
    существующим сервисом ``create_run`` (последняя версия графа) с
    ``idempotency_key='conveyor:task:{task.pk}:{попытка}'`` — защита от
    двойной постановки одного Attempt. В той же транзакции задача переходит
    ``pending → running``, ``attempts += 1``, ``agent_run = run``; пишется
    событие ``started`` (``actor=user``, ``actor_label`` — у диспетчера
    ``'dispatcher'``; ручной путь — без изменений).
    """
    with transaction.atomic():
        locked = (
            AgentTask.objects.select_for_update(of=('self',))
            .select_related('batch', 'graph')
            .get(pk=task.pk)
        )
        batch = locked.batch
        if batch.status != AgentTaskBatch.BatchStatus.RUNNING:
            raise ValidationError(
                'Пакет не в статусе «В работе» — задача не может стартовать.',
                code='batch_not_running',
            )
        if locked.status != AgentTask.TaskStatus.PENDING:
            raise ValidationError(
                'Запускать можно только ожидающую задачу.',
                code='task_not_pending',
            )
        if locked.kind != 'graph_run' or not locked.graph_id:
            raise ValidationError(
                'Адаптер для задачи недоступен.',
                code='adapter_missing',
            )
        version = (
            AgentGraphVersion.objects.select_related('graph')
            .filter(graph_id=locked.graph_id)
            .order_by('-version', '-pk')
            .first()
        )
        if version is None:
            raise ValidationError(
                'У графа нет версии — запуск невозможен.',
                code='adapter_missing',
            )
        attempt_no = (locked.attempts or 0) + 1
        run = create_run(
            version,
            input={'document_version_id': locked.input_ref.get('document_version_id')},
            user=user,
            company=batch.company,
            project=batch.project,
            created_by=user,
            idempotency_key=f'conveyor:task:{locked.pk}:{attempt_no}',
        )
        states.ensure_transition('task', locked.status, 'running')
        locked.status = AgentTask.TaskStatus.RUNNING
        locked.attempts = attempt_no
        locked.agent_run = run
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=batch,
            task=locked,
            kind=AgentTaskEvent.EventKind.STARTED,
            actor=user,
            actor_label=actor_label,
            run=run,
        )
    return locked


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


def _escalation_recipients(task):
    """Получатели уведомления об эскалации (без дублей по ``user.pk``).

    Базовый получатель — ГИП проекта (или автор пакета ``created_by``, если
    ГИП не назначен). Дополнительно — руководитель группы раздела задачи
    (``SectionAssignment``): для якоря-раздела это ``batch.section``, для
    комплекта/цикла — раздел документа из
    ``task.input_ref['document_version_id']`` (только в пределах проекта).
    """
    batch = task.batch
    project = batch.project
    recipients = []
    seen = set()

    def add(user):
        if user is None or user.pk in seen:
            return
        seen.add(user.pk)
        recipients.append(user)

    add(project.gip or batch.created_by)
    section_ids = set()
    if batch.section_id:
        section_ids.add(batch.section_id)
    input_ref = task.input_ref if isinstance(task.input_ref, dict) else {}
    version_id = input_ref.get('document_version_id')
    if version_id is not None:
        section_ids.update(
            DocumentVersion.objects.filter(
                pk=version_id, document__project_id=project.pk,
            ).values_list('document__section_id', flat=True)
        )
    if section_ids:
        assignments = (
            SectionAssignment.objects.filter(
                project=project, section_id__in=section_ids,
            )
            .select_related('user')
            .order_by('pk')
        )
        for assignment in assignments:
            add(assignment.user)
    return recipients


def _notify_escalation(task, run):
    """Уведомления колокольчика об эскалации (задача ждёт решения человека).

    Использует существующий серверный API уведомлений
    ``issues.notify.create_notification`` (Волна 3, модель
    ``issues.Notification``); новый канал не заводится. Получатели (без
    дублей — ГИП может быть и руководителем раздела): ГИП проекта (или
    автор пакета, если ГИП не назначен) и руководитель группы раздела
    задачи (``SectionAssignment``). Ошибка уведомления не ломает сверку.
    """
    try:
        from issues.notify import create_notification

        batch = task.batch
        project = batch.project
        recipients = _escalation_recipients(task)
        if not recipients:
            return
        url = ''
        if run is not None:
            url = reverse('agent_builder:run-detail', args=[run.pk])
        run_label = f' #{run.pk}' if run is not None else ''
        message = (
            f'Задача конвейера «{task.title[:120]}» ждёт решения человека '
            f'(запуск{run_label}).'
        )
        for recipient in recipients:
            try:
                create_notification(
                    recipient=recipient,
                    actor=None,
                    verb='status_changed',
                    project=project,
                    message=message,
                    url=url,
                )
            except Exception as exc:  # уведомления не роняют основной сценарий
                logger.warning(
                    'конвейер: не удалось создать уведомление об эскалации '
                    'задачи %s для пользователя %s: %s',
                    getattr(task, 'pk', None),
                    getattr(recipient, 'pk', None), exc,
                )
    except Exception as exc:  # уведомления не роняют основной сценарий
        logger.warning(
            'конвейер: не удалось создать уведомление об эскалации задачи %s: %s',
            getattr(task, 'pk', None), exc,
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
    # Аудит Шага 3 (п. 2.6): успех после retry не должен тащить старый
    # error_code — без нового кода поле очищается.
    task.error_code = str(error_code)[:64] if error_code is not None else ''
    task.save(allow_status_change=True)
    _task_event(task, event_kind, run, meta=meta)
    if new_status == AgentTask.TaskStatus.AWAITING_HUMAN:
        _notify_escalation(task, run)
    return True


def _apply_retry(task, run, error_code):
    """Транзиентная ошибка запуска: вернуть задачу в ``pending`` (retry).

    ``error_code`` сохраняется; событие ``retry`` с meta
    ``{"error_code": ..., "attempt": task.attempts}`` (actor_label
    'dispatcher'). Диспетчер поднимет задачу следующим тиком.
    """
    if task.status == AgentTask.TaskStatus.PENDING:
        return False
    states.ensure_transition('task', task.status, 'pending')
    attempt = task.attempts or 0
    task.status = AgentTask.TaskStatus.PENDING
    task.error_code = str(error_code)[:64]
    task.save(allow_status_change=True)
    _task_event(
        task, AgentTaskEvent.EventKind.RETRY, run,
        meta={'error_code': error_code, 'attempt': attempt},
    )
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
        error_code = run.error_code or ''
        if (
            task.status == AgentTask.TaskStatus.RUNNING
            and error_code in rules.TRANSIENT_ERROR_CODES
            and rules.can_retry(
                error_code, task.attempts, task.batch.max_retries,
            )
        ):
            return _apply_retry(task, run, error_code)
        return _apply_task_outcome(
            task, AgentTask.TaskStatus.FAILED,
            event_kind=AgentTaskEvent.EventKind.FAILED, run=run,
            error_code=error_code or 'failed',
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


def _complete_batch_if_done(batch):
    """Завершить пакет, если все его задачи в терминальных статусах.

    Пишет событие ``completed`` уровня пакета (actor=None,
    actor_label='dispatcher'). Возвращает True, если пакет завершён.
    """
    if batch.status != AgentTaskBatch.BatchStatus.RUNNING:
        return False
    statuses = list(
        AgentTask.objects.filter(batch=batch).values_list('status', flat=True)
    )
    if not statuses or not all(
        status in states.TERMINAL_TASK_STATUSES for status in statuses
    ):
        return False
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
    # Автосборка отчёта диспетчера при завершении пакета (шаг 4.2).
    store_batch_report(batch, user=None)
    return True


def sync_batch_tasks(batch):
    """Идемпотентная сверка задач пакета с их запусками.

    Отбираются только задачи с ``agent_run`` в статусах ``running`` /
    ``awaiting_human``. Одна задача = одна чистая операция сверки
    (``_sync_one_task``); для транзиентных ошибок запуска работает
    retry-политика (``_apply_retry``). События сверки служебные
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
            .select_related('agent_run', 'batch')
            .order_by('pk')
        )
        for task in tasks:
            _sync_one_task(task)
        _complete_batch_if_done(batch)
    return batch


def _skip_task(task, reason):
    """Задача не стартует в semi/auto: ``skipped``, ``error_code``, событие."""
    states.ensure_transition('task', task.status, 'skipped')
    task.status = AgentTask.TaskStatus.SKIPPED
    task.error_code = str(reason)[:64]
    task.save(allow_status_change=True)
    _task_event(
        task, AgentTaskEvent.EventKind.DISPATCHED, None,
        meta={'result': 'skipped', 'reason': reason},
    )


def dispatch_batch(batch) -> int:
    """Тик диспетчера по одному пакету в режиме ``semi``/``auto``.

    Ручные пакеты диспетчер не трогает (``0``). Под блокировкой строки
    пакета: свежая сверка (``sync_batch_tasks``), подсчёт занятых слотов
    (``running`` + ``awaiting_human``), план ``dispatch_plan``; задачи по
    порядку ``pk``:

    * ``kind != 'graph_run'`` или нет графа → ``skipped``/``adapter_missing``
      + событие ``dispatched`` с meta ``{"result": "skipped", "reason":
      "adapter_missing"}``;
    * у последней версии графа нет узла ``verification`` → ``skipped``/
      ``verification_required`` + событие ``dispatched`` с meta;
    * иначе событие ``dispatched`` (пустой meta) → ``start_task`` от имени
      диспетчера.

    Возвращает число запущенных задач (skipped не считаются). Если все
    задачи оказались терминальными — пакет завершается ``completed``.
    """
    with transaction.atomic():
        locked_batch = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        if (
            locked_batch.status != AgentTaskBatch.BatchStatus.RUNNING
            or locked_batch.mode not in DISPATCH_MODES
        ):
            return 0
        sync_batch_tasks(locked_batch)
        if locked_batch.status != AgentTaskBatch.BatchStatus.RUNNING:
            return 0
        tasks = list(
            AgentTask.objects.filter(batch=locked_batch)
            .select_related('batch', 'graph')
            .order_by('pk')
        )
        pending = [
            task for task in tasks
            if task.status == AgentTask.TaskStatus.PENDING
        ]
        occupied = sum(
            1 for task in tasks
            if task.status in (
                AgentTask.TaskStatus.RUNNING,
                AgentTask.TaskStatus.AWAITING_HUMAN,
            )
        )
        limit = conveyor_dispatch.dispatch_plan(
            len(pending), occupied, locked_batch.max_parallel,
        )
        started = 0
        for task in pending[:limit]:
            if task.kind != 'graph_run' or not task.graph_id:
                _skip_task(task, 'adapter_missing')
                continue
            version = (
                AgentGraphVersion.objects.filter(graph_id=task.graph_id)
                .order_by('-version', '-pk')
                .first()
            )
            graph_json = version.graph_json if version is not None else None
            if not conveyor_dispatch.graph_has_verification_node(graph_json):
                _skip_task(task, 'verification_required')
                continue
            _task_event(task, AgentTaskEvent.EventKind.DISPATCHED, None)
            start_task(task, actor_label='dispatcher')
            started += 1
        sync_batch_tasks(locked_batch)
        return started


def conveyor_on_run_finished(run_id):
    """Колбэк завершения запуска (хук ``events.append_events``).

    Задачи с ``agent_run_id == run_id`` нет → no-op. Иначе под блокировкой
    задачи — сверка одной задачи (``_sync_one_task``), при необходимости
    завершение пакета и ``transaction.on_commit`` → постановка тика
    диспетчера (следующий слот занимает без ожидания минуты).
    """
    task_id = (
        AgentTask.objects.filter(agent_run_id=run_id)
        .values_list('pk', flat=True).first()
    )
    if task_id is None:
        return None
    with transaction.atomic():
        locked = (
            AgentTask.objects.select_for_update(of=('self',))
            .select_related('batch', 'batch__project', 'agent_run')
            .filter(pk=task_id, agent_run_id=run_id).first()
        )
        if locked is None:
            return None
        if locked.status in SYNC_TASK_STATUSES:
            _sync_one_task(locked)
            _complete_batch_if_done(locked.batch)
        transaction.on_commit(_enqueue_dispatch_tick)
    return None


def _sync_task_if_terminable(task):
    """Сверить одну задачу, если её статус допускает сверку с запуском."""
    if task.status in SYNC_TASK_STATUSES:
        _sync_one_task(task)


def stop_batch(batch, user):
    """Идемпотентный стоп-кран пакета (шаг 4.1).

    Терминальный пакет (``cancelled``/``completed``) → no-op без событий.
    ``draft`` → сразу ``draft → cancelled`` (запусков нет), событие
    ``stopped``, ``stopped_by``/``stopped_at``. ``running``/``paused`` → под
    блокировкой пакета: ``→ stopping``, свежая сверка (доехавшие сами задачи
    сохраняют свой итог), затем по перечитанным заново задачам: активный
    запуск гасится существующим ``cancel_run`` (гонка ``run_terminal`` —
    сначала сверка задачи), задача → ``cancelled`` + событие ``cancelled``;
    затем пакет ``stopping → cancelled`` + событие ``stopped``. События —
    с ``actor=user`` (человеческий акт).
    """
    with transaction.atomic():
        locked = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        if locked.status in TERMINAL_BATCH_STATUSES:
            return locked
        now = timezone.now()
        if locked.status == AgentTaskBatch.BatchStatus.DRAFT:
            states.ensure_transition('batch', locked.status, 'cancelled')
            locked.status = AgentTaskBatch.BatchStatus.CANCELLED
            locked.stopped_by = user
            locked.stopped_at = now
            locked.save(allow_status_change=True)
            AgentTaskEvent.objects.create(
                batch=locked,
                task=None,
                kind=AgentTaskEvent.EventKind.STOPPED,
                actor=user,
            )
            return locked
        states.ensure_transition('batch', locked.status, 'stopping')
        locked.status = AgentTaskBatch.BatchStatus.STOPPING
        locked.save(allow_status_change=True)
        sync_batch_tasks(locked)
        task_ids = list(
            AgentTask.objects.filter(batch=locked)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        for task_id in task_ids:
            task = (
                AgentTask.objects.select_for_update(of=('self',))
                .select_related('batch', 'agent_run', 'batch__project')
                .get(pk=task_id)
            )
            if task.status in states.TERMINAL_TASK_STATUSES:
                continue
            run = task.agent_run
            if run is not None:
                run.refresh_from_db()
                if run.status in ACTIVE_RUN_STATUSES:
                    try:
                        cancel_run(run.pk, actor=user)
                    except (InvalidRunStateError, RunServiceError) as exc:
                        if getattr(exc, 'code', '') != 'run_terminal':
                            raise
                        _sync_task_if_terminable(task)
                else:
                    # Запуск завершился сам (гонка): сверить итог задачи.
                    _sync_task_if_terminable(task)
            task.refresh_from_db()
            if task.status in states.TERMINAL_TASK_STATUSES:
                continue
            states.ensure_transition('task', task.status, 'cancelled')
            task.status = AgentTask.TaskStatus.CANCELLED
            task.save(allow_status_change=True)
            AgentTaskEvent.objects.create(
                batch=locked,
                task=task,
                kind=AgentTaskEvent.EventKind.CANCELLED,
                actor=user,
            )
        states.ensure_transition('batch', locked.status, 'cancelled')
        locked.status = AgentTaskBatch.BatchStatus.CANCELLED
        locked.stopped_by = user
        locked.stopped_at = now
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=locked,
            task=None,
            kind=AgentTaskEvent.EventKind.STOPPED,
            actor=user,
        )
    return locked


def pause_batch(batch, user):
    """Пауза пакета: ``running → paused`` + событие ``paused`` (actor=user).

    Не-``running`` → ``ValidationError`` ``invalid_transition`` от статусной
    машины (как в ``start_batch``).
    """
    with transaction.atomic():
        locked = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        states.ensure_transition('batch', locked.status, 'paused')
        locked.status = AgentTaskBatch.BatchStatus.PAUSED
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=locked,
            task=None,
            kind=AgentTaskEvent.EventKind.PAUSED,
            actor=user,
        )
    return locked


def resume_batch(batch, user):
    """Резюм пакета: ``paused → running`` + событие ``resumed`` (actor=user).

    Затем ``sync_batch_tasks``: если во время паузы все задачи доехали до
    терминальных — пакет завершается ``completed`` здесь же (с автосборкой
    отчёта). Если режим ``semi``/``auto`` и пакет всё ещё ``running`` —
    после коммита ставится тик диспетчера.
    """
    with transaction.atomic():
        locked = (
            AgentTaskBatch.objects.select_for_update()
            .select_related('project', 'company')
            .get(pk=batch.pk)
        )
        states.ensure_transition('batch', locked.status, 'running')
        locked.status = AgentTaskBatch.BatchStatus.RUNNING
        locked.save(allow_status_change=True)
        AgentTaskEvent.objects.create(
            batch=locked,
            task=None,
            kind=AgentTaskEvent.EventKind.RESUMED,
            actor=user,
        )
        sync_batch_tasks(locked)
        if (
            locked.status == AgentTaskBatch.BatchStatus.RUNNING
            and locked.mode in DISPATCH_MODES
        ):
            transaction.on_commit(_enqueue_dispatch_tick)
    return locked


def store_batch_report(batch, *, user=None):
    """Собрать и сохранить отчёт диспетчера в ``batch.report`` (шаг 4.2).

    ``tasks_data``/``events_data`` — плоские значения из БД (без промптов и
    секретов); уроки (``AgentLesson``) пока недоступны — change
    ``agent-lessons-skill-evolution`` не применён → ``lessons.available=False``,
    ``lessons.count=None``. Событие ``report_built``: ``actor=user`` для
    кнопки; ``actor=None``, ``actor_label='dispatcher'`` для автосборки.
    Повторная сборка перезаписывает снимок (история — в событиях).
    """
    tasks_data = list(
        AgentTask.objects.filter(batch=batch).values(
            'id', 'status', 'error_code', 'attempts', 'verdict',
        )
    )
    events_data = list(
        AgentTaskEvent.objects.filter(batch=batch).values(
            'task_id', 'kind', 'created_at',
        )
    )
    try:
        from institute.domain.models import AgentLesson  # noqa: F401
    except ImportError:
        lessons_available = False
    else:
        lessons_available = True
    report = reporting.build_batch_report(
        tasks_data, events_data, now=timezone.now(),
        lessons_available=lessons_available,
    )
    with transaction.atomic():
        batch.report = report
        batch.save(update_fields=['report'])
        AgentTaskEvent.objects.create(
            batch=batch,
            task=None,
            kind=AgentTaskEvent.EventKind.REPORT_BUILT,
            actor=user if user is not None else None,
            actor_label='' if user is not None else 'dispatcher',
        )
    return report
