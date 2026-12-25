"""Идемпотентное создание внешнего запуска К7 (волна 2.1B, §6 контракта).

Ключ ``Idempotency-Key`` живёт в ``AgentRunIdempotency`` (``external_api``):
уникальность ``(company, call_key)``, хеш канонического тела и ссылка на
созданный ``AgentRun``. Окно воспроизведения — 24 часа (§6, §7.3); по его
истечении тот же ключ снова создаёт новый запуск (запись ключа заменяется).
Запуск создаётся сервисом ``create_run`` (повторная валидация графа,
постановка ``execute_run`` через ``on_commit``); запись ключа и аудит — в той
же транзакции, что и запуск.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from agent_builder.services import create_run
from external_api.models import AgentRunIdempotency

__all__ = ['IdempotencyConflictError', 'REPLAY_WINDOW', 'is_expired', 'create_run_idempotent']

REPLAY_WINDOW = timedelta(hours=24)


class IdempotencyConflictError(Exception):
    """Тот же ``Idempotency-Key`` с другим хешем тела (→ 409 idempotency_conflict)."""


def is_expired(record, now=None):
    """Истекло ли окно воспроизведения (24 ч) для записи ключа."""
    now = now or timezone.now()
    return record.created_at <= now - REPLAY_WINDOW


def _resolve(existing, payload_hash):
    if existing is None:
        return None
    if existing.payload_hash != payload_hash:
        raise IdempotencyConflictError(
            'Idempotency-Key уже использован с другим телом запроса.',
        )
    return existing.run


def create_run_idempotent(
    *, company, call_key, payload_hash, version, input=None, context=None,
    project=None, token=None, on_created=None,
):
    """Создать запуск ровно один раз на ключ в окне 24 ч; вернуть ``(run, created)``.

    * новый (или просроченный) ключ → ``create_run`` + запись ключа
      (+ ``on_created(run)`` внутри транзакции) → ``(run, True)``;
    * тот же ключ и хеш в окне 24 ч → существующий запуск без создания и
      постановки задачи;
    * тот же ключ и другой хеш → :class:`IdempotencyConflictError`.
    """
    try:
        with transaction.atomic():
            existing = (
                AgentRunIdempotency.objects.select_for_update(of=('self',))
                .filter(company=company, call_key=call_key).first()
            )
            if existing is not None and not is_expired(existing):
                found = _resolve(existing, payload_hash)
                if found is not None:
                    return found, False
            if existing is not None:
                existing.delete()
            run = create_run(
                version, input=input, company=company, project=project,
                context=context,
            )
            AgentRunIdempotency.objects.create(
                company=company, token=token, run=run, call_key=call_key,
                payload_hash=payload_hash,
            )
            if on_created is not None:
                on_created(run)
        return run, True
    except IntegrityError:
        existing = (
            AgentRunIdempotency.objects.select_related('run')
            .filter(company=company, call_key=call_key).first()
        )
        found = _resolve(existing, payload_hash)
        if found is None:
            raise
        return found, False
