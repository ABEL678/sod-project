"""Сервисы команд запуска: создание (5.1), отмена (5.7), возобновление (5.8)."""

from __future__ import annotations

import json

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from agent_builder.domain.masking import mask_secrets
from agent_builder.domain.runtime import (
    ACTIVE_STATUSES,
    ExecutionContext,
    ExecutionContextError,
    InvalidTransition,
    apply_human_decision,
    state_from_json,
    state_to_json,
    transition,
)
from agent_builder.domain.validation import validate_graph
from agent_builder.models import AgentGraph, AgentGraphVersion, AgentRun

from .errors import (
    HumanTimeoutError,
    InvalidContextError,
    InvalidGraphError,
    InvalidRunStateError,
    RunNotFoundError,
    RunServiceError,
)
from .events import append_events
from .execution import EXECUTION_TOKEN_KEY
from .finalize import decimal_or_none, finalize_run, finished_payload
from .audit import record_human_decision_audit
from .timeouts import HUMAN_TIMEOUT_MESSAGE, human_timeout_expired

__all__ = ['create_run', 'cancel_run', 'resume_run']

COMMENT_TEXT_LIMIT = 500


def _graph_version(graph_version):
    """Версия графа из объекта или pk (с загрузкой графа компании)."""
    if isinstance(graph_version, AgentGraphVersion):
        return graph_version
    version = (
        AgentGraphVersion.objects.select_related('graph')
        .filter(pk=graph_version).first()
    )
    if version is None:
        raise RunNotFoundError(
            'Версия графа не найдена.', code='graph_version_not_found',
        )
    return version


def _enqueue_execute(run_id):
    """Поставить Celery-задачу исполнения запуска (patchable ``.delay``)."""
    from agent_builder import tasks

    tasks.execute_run.delay(run_id)


def create_run(graph_version, input=None, *, user=None, company=None,
               project=None, created_by=None, context=None,
               idempotency_key=None):
    """Создать запуск ``queued`` и поставить ``execute_run`` после коммита.

    * повторная валидация графа версии (``validate_graph``): ошибки →
      :class:`InvalidGraphError`, запись запуска не создаётся;
    * компания — из ``company`` или профиля ``user`` (должна совпадать с
      компанией графа версии, иначе ``graph_forbidden``);
    * ``project`` — аргумент, иначе проект графа (должен принадлежать компании);
    * ``input`` сохраняется как есть (``None`` → ``{}``);
    * ``execute_run.delay(run.pk)`` ставится через ``transaction.on_commit``:
      при откате транзакции задача не ставится, при коммите — ровно один раз.
    * ``context`` — контекст запуска (К7: ``source``, ``project_external_id``,
      ``actor_external_id``, ``on_behalf_of``); ``None`` — внутренний запуск
      СОД (``source='sod'``). Недопустимый контекст → :class:`InvalidContextError`
      (422 ``validation_error``) без создания запуска;
    * ``idempotency_key`` (волна 3, необязательный) — повторный вызов с тем же
      ключом в компании возвращает уже созданный запуск того же графа без
      новой записи и без повторной постановки задачи; ключ на другом графе →
      :class:`RunServiceError` ``idempotency_key_conflict`` (409). ``None``/'' —
      прежнее поведение (без ключа).
    """
    try:
        execution_context = ExecutionContext.from_data(context)
    except ExecutionContextError as exc:
        raise InvalidContextError(str(exc)) from exc
    version = _graph_version(graph_version)
    graph = version.graph
    graph_company = graph.company
    owner = company if company is not None else None
    if owner is None and user is not None:
        profile = getattr(user, 'userprofile', None)
        owner = getattr(profile, 'company', None)
    if owner is None:
        owner = graph_company
    if getattr(owner, 'pk', None) != graph_company.pk:
        raise RunServiceError(
            'Граф принадлежит другой компании.', code='graph_forbidden',
            http_status=403,
        )
    result = validate_graph(version.graph_json)
    if not result.is_valid:
        issues = [issue.to_dict() for issue in result.errors]
        raise InvalidGraphError(
            'Граф не прошёл валидацию: ' + '; '.join(
                str(item.get('message') or item.get('code')) for item in issues[:3]
            ),
            issues=issues,
        )
    target_project = project if project is not None else graph.project
    if target_project is not None and target_project.company_id != owner.pk:
        raise RunServiceError(
            'Проект принадлежит другой компании.', code='project_forbidden',
            http_status=403,
        )
    author = created_by if created_by is not None else user
    run_input = {} if input is None else input
    key = None if idempotency_key in (None, '') else str(idempotency_key)[:128]
    with transaction.atomic():
        if key is not None:
            # Сериализуем конкурентные запуски одного графа: блокировка строки
            # графа + проверка существующего запуска по ключу в компании.
            AgentGraph.objects.select_for_update().filter(pk=graph.pk).first()
            existing = (
                AgentRun.objects.select_related('graph_version__graph')
                .filter(company=owner, idempotency_key=key).first()
            )
            if existing is not None:
                existing_graph = getattr(existing.graph_version, 'graph_id', None)
                if existing_graph != graph.pk:
                    raise RunServiceError(
                        'Ключ идемпотентности уже использован другим графом.',
                        code='idempotency_key_conflict', http_status=409,
                    )
                return existing
        try:
            run = AgentRun.objects.create(
                graph_version=version, company=owner, project=target_project,
                status=AgentRun.Status.QUEUED, input=run_input, state={},
                created_by=author,
                source=execution_context.source,
                project_external_id=execution_context.project_external_id,
                actor_external_id=execution_context.actor_external_id,
                on_behalf_of=execution_context.on_behalf_of,
                idempotency_key=key,
            )
        except IntegrityError as exc:
            # Гонка по ключу на разных графах компании: ограничение БД.
            raise RunServiceError(
                'Ключ идемпотентности уже использован.',
                code='idempotency_key_conflict', http_status=409,
            ) from exc
        run_id = run.pk
        transaction.on_commit(lambda: _enqueue_execute(run_id))
    return run


def _actor_name(actor):
    """Имя актора для событий/решений (``username`` пользователя или строка)."""
    if actor is None:
        return ''
    if isinstance(actor, str):
        return actor[:150]
    username = getattr(actor, 'username', None)
    if username:
        return str(username)[:150]
    return str(getattr(actor, 'pk', '') or '')[:150]


def cancel_run(run_id, actor=None):
    """Отменить активный запуск: ``cancelled`` (терминальный), ``cancel_requested=True``.

    Активные статусы — ``queued``/``running``/``paused_human``; терминальный
    запуск → :class:`InvalidRunStateError` (код ``run_terminal``, 409) без
    изменений. Воркер проверяет ``cancel_requested``/статус перед каждым шагом
    и не инициирует новые вызовы LLM/инструментов. Записывает ``run.finished``.
    """
    with transaction.atomic():
        run = (
            AgentRun.objects.select_for_update(of=('self',))
            .select_related('graph_version')
            .filter(pk=run_id).first()
        )
        if run is None:
            raise RunNotFoundError('Запуск не найден.')
        if run.status not in ACTIVE_STATUSES:
            raise InvalidRunStateError(
                f'Нельзя отменить запуск в терминальном статусе {run.status!r}.',
                code='run_terminal', current=run.status, target='cancelled',
            )
        finalize_run(
            run, target='cancelled', now=timezone.now(), mark_cancel=True,
            extra_payload={'reason': 'cancelled', 'actor': _actor_name(actor)},
        )
        return run


def resume_run(run_id, decision, actor=None):
    """Применить решение человека (approve/reject/edit) к ``paused_human`` запуску.

    * не ``paused_human`` → :class:`InvalidRunStateError` (``run_not_paused``, 409);
    * истёк ``approval_timeout_ms`` → запуск ``failed``/``human_timeout``
      (+ ``run.finished``) и :class:`HumanTimeoutError`;
    * ``approve``/``edit`` → состояние ``running``, чекпоинт сохранён, новая
      задача ``execute_run`` ставится через ``transaction.on_commit``;
    * ``reject`` → ``failed``/``human_rejected``, ``run.finished``, задача не
      ставится; решение сохранено в ``state.human_decisions`` и ``output``;
    * некорректное решение (неизвестное/``edit`` без ``data``) →
      ``InvalidRunStateError`` (``invalid_human_decision``, 422) без изменений.
    """
    expired = False
    with transaction.atomic():
        run = (
            AgentRun.objects.select_for_update(of=('self',))
            .select_related('graph_version')
            .filter(pk=run_id).first()
        )
        if run is None:
            raise RunNotFoundError('Запуск не найден.')
        if run.status != 'paused_human':
            raise InvalidRunStateError(
                f'Возобновить можно только запуск в paused_human (сейчас {run.status!r}).',
                code='run_not_paused', current=run.status, target='running',
            )
        now = timezone.now()
        if human_timeout_expired(run, now):
            finalize_run(
                run, target='failed', error_code='human_timeout',
                error_message=HUMAN_TIMEOUT_MESSAGE, now=now,
                extra_payload={'reason': 'human_timeout', 'actor': _actor_name(actor)},
            )
            expired = True
        else:
            _apply_resume(run, decision, actor, now)
    if expired:
        raise HumanTimeoutError(
            HUMAN_TIMEOUT_MESSAGE, current='paused_human', target='failed',
        )
    return run


def _apply_resume(run, decision, actor, now):
    """Применить решение к состоянию под блокировкой и сохранить переход."""
    try:
        state = state_from_json(json.dumps(run.state or {}, default=str))
    except Exception as exc:  # StateError — битый чекпоинт
        raise InvalidRunStateError(
            f'Чекпоинт запуска повреждён: {exc}', code='invalid_state',
            current=run.status, target='running',
        ) from exc
    payload = dict(decision) if isinstance(decision, dict) else {'decision': decision}
    payload['actor'] = payload.get('actor') or _actor_name(actor)
    try:
        new_state = apply_human_decision(state, payload)
    except InvalidTransition as exc:
        raise InvalidRunStateError(
            f'Состояние не допускает решение человека: {exc}',
            code='invalid_state', current=run.status, target='running',
        ) from exc
    except ValueError as exc:
        raise InvalidRunStateError(
            f'Некорректное решение человека: {exc}',
            code='invalid_human_decision', http_status=422,
            current=run.status, target='running',
        ) from exc
    safe_state = json.loads(state_to_json(new_state))
    # Возобновлённый запуск ещё не захвачен новым воркером: снимаем токен
    # прошлого исполнения, чтобы _claim выдал свой (fencing) и пустил задачу.
    safe_state.pop(EXECUTION_TOKEN_KEY, None)
    pending = state.get('pending_human') or {}
    node_id = pending.get('node_id') if isinstance(pending, dict) else None
    decisions = new_state.get('human_decisions') or []
    record = decisions[-1] if decisions and isinstance(decisions[-1], dict) else {}
    decision_name = str(record.get('decision') or payload.get('decision') or '')
    append_events(run.pk, [{
        'type': 'human.decision',
        'node_id': node_id,
        'payload': {
            'node_id': node_id,
            'decision': decision_name,
            'actor': payload.get('actor') or '',
            'comment': mask_secrets(
                str(record.get('comment') or ''), max_length=COMMENT_TEXT_LIMIT,
            ),
        },
    }])
    actor_user = actor if isinstance(actor, get_user_model()) else None
    record_human_decision_audit(
        run, decision=decision_name, node_id=node_id or '',
        actor=actor_user, actor_name=payload.get('actor') or '',
    )
    budgets = new_state.get('budgets') or {}
    output = new_state.get('output')
    run.state = safe_state
    run.output = output if isinstance(output, dict) else {}
    run.error_code = str(new_state.get('error_code') or '')[:64]
    run.error_message = str(new_state.get('error_message') or '')
    run.tokens_in = max(int(budgets.get('tokens_in') or 0), 0)
    run.tokens_out = max(int(budgets.get('tokens_out') or 0), 0)
    run.cost_estimate = decimal_or_none(budgets.get('cost'))
    run.heartbeat_at = now
    fields = [
        'state', 'output', 'error_code', 'error_message', 'tokens_in',
        'tokens_out', 'cost_estimate', 'heartbeat_at', 'status', 'finished_at',
    ]
    if new_state.get('status') == 'failed':
        run.status = transition('paused_human', 'failed')
        if run.finished_at is None:
            run.finished_at = now
        append_events(run.pk, [{
            'type': 'run.finished',
            'node_id': None,
            'payload': finished_payload(
                safe_state, status=run.status, error_code=run.error_code,
                extra={
                    'reason': 'human_rejected',
                    'actor': payload.get('actor') or '',
                },
            ),
        }])
        run.save(update_fields=fields)
        return run
    run.status = transition('paused_human', 'running')
    run.save(update_fields=fields)
    run_id = run.pk
    transaction.on_commit(lambda: _enqueue_execute(run_id))
    return run
