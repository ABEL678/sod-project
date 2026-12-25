"""Периодический сторож запусков (шаг 5.9): ``human_timeout`` и ``worker_lost``.

``sweep_runs()`` вызывается Celery-beat задачей ``agent_builder.sweep_runs``
раз в минуту (``CELERY_BEAT_SCHEDULE['agent-builder-sweep-runs']``). Подметает:

* ``paused_human`` с истёкшим ``approval_timeout_ms`` (узел → граф → настройка
  ``AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS``) → ``failed``/``human_timeout``;
* ``running`` с устаревшим ``heartbeat_at`` (старше
  ``AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS``) → ``failed``/``worker_lost``.

``paused_human`` сторож ``worker_lost`` не трогает, свежий ``running`` не
трогается. Каждый запуск обрабатывается под ``select_for_update`` в отдельной
транзакции; повторный вызов идемпотентен (терминальные не выбираются).
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from agent_builder.models import AgentRun

from .finalize import finalize_run
from .timeouts import HUMAN_TIMEOUT_MESSAGE, human_timeout_expired

__all__ = [
    'DEFAULT_HEARTBEAT_TIMEOUT_SECONDS',
    'WORKER_LOST_MESSAGE',
    'heartbeat_timeout_seconds',
    'sweep_runs',
]

DEFAULT_HEARTBEAT_TIMEOUT_SECONDS = 300
WORKER_LOST_MESSAGE = 'Воркер потерял связь с запуском (heartbeat устарел).'


def heartbeat_timeout_seconds():
    """Порог устаревания heartbeat, сек (общий для сторожа и fencing-захвата)."""
    raw = getattr(
        settings, 'AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS',
        DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
    )
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_HEARTBEAT_TIMEOUT_SECONDS
    return value if value > 0 else DEFAULT_HEARTBEAT_TIMEOUT_SECONDS


_heartbeat_timeout_seconds = heartbeat_timeout_seconds


def sweep_runs(now=None):
    """Подмести просроченные HITL и зависшие ``running``; вернуть счётчики."""
    now = now or timezone.now()
    return {
        'human_timeout': _sweep_human_timeouts(now),
        'worker_lost': _sweep_lost_workers(now),
    }


def _sweep_human_timeouts(now):
    count = 0
    ids = list(
        AgentRun.objects.filter(status=AgentRun.Status.PAUSED_HUMAN)
        .order_by('pk').values_list('pk', flat=True)
    )
    for run_id in ids:
        with transaction.atomic():
            run = (
                AgentRun.objects.select_for_update(of=('self',))
                .select_related('graph_version')
                .filter(pk=run_id, status=AgentRun.Status.PAUSED_HUMAN).first()
            )
            if run is None:
                continue
            if human_timeout_expired(run, now):
                finalize_run(
                    run, target=AgentRun.Status.FAILED,
                    error_code='human_timeout',
                    error_message=HUMAN_TIMEOUT_MESSAGE, now=now,
                    extra_payload={'reason': 'human_timeout'},
                )
                count += 1
    return count


def _sweep_lost_workers(now):
    threshold = now - timedelta(seconds=heartbeat_timeout_seconds())
    count = 0
    ids = list(
        AgentRun.objects.filter(status=AgentRun.Status.RUNNING)
        .order_by('pk').values_list('pk', flat=True)
    )
    for run_id in ids:
        with transaction.atomic():
            run = (
                AgentRun.objects.select_for_update(of=('self',))
                .select_related('graph_version')
                .filter(pk=run_id, status=AgentRun.Status.RUNNING).first()
            )
            if run is None:
                continue
            reference = run.heartbeat_at or run.started_at or run.created_at
            if reference is None or reference >= threshold:
                continue
            finalize_run(
                run, target=AgentRun.Status.FAILED,
                error_code='worker_lost',
                error_message=WORKER_LOST_MESSAGE, now=now,
                extra_payload={'reason': 'worker_lost'},
            )
            count += 1
    return count
