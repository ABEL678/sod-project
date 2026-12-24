"""Сервисы команд запуска: создание (5.1), отмена (5.7), возобновление (5.8)."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from agent_builder.domain.runtime import ACTIVE_STATUSES
from agent_builder.domain.validation import validate_graph
from agent_builder.models import AgentGraphVersion, AgentRun

from .errors import (
    InvalidGraphError,
    InvalidRunStateError,
    RunNotFoundError,
    RunServiceError,
)
from .finalize import finalize_run

__all__ = ['create_run', 'cancel_run']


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
               project=None, created_by=None):
    """Создать запуск ``queued`` и поставить ``execute_run`` после коммита.

    * повторная валидация графа версии (``validate_graph``): ошибки →
      :class:`InvalidGraphError`, запись запуска не создаётся;
    * компания — из ``company`` или профиля ``user`` (должна совпадать с
      компанией графа версии, иначе ``graph_forbidden``);
    * ``project`` — аргумент, иначе проект графа (должен принадлежать компании);
    * ``input`` сохраняется как есть (``None`` → ``{}``);
    * ``execute_run.delay(run.pk)`` ставится через ``transaction.on_commit``:
      при откате транзакции задача не ставится, при коммите — ровно один раз.
    """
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
    with transaction.atomic():
        run = AgentRun.objects.create(
            graph_version=version, company=owner, project=target_project,
            status=AgentRun.Status.QUEUED, input=run_input, state={},
            created_by=author,
        )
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
