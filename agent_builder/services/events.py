"""Запись событий запуска с монотонным ``seq`` (шаги 5.7–5.11).

Все изменения потока событий идут под блокировкой строки ``AgentRun``
(``select_for_update``) в одной транзакции с чекпоинтом: ``next_seq`` читает
``MAX(seq)`` под той же блокировкой, поэтому пропусков и дублей нет (плюс
ограничение БД ``uniq_agent_run_event_seq``). Вызывать только внутри
``transaction.atomic()`` после блокировки запуска.
"""

from __future__ import annotations

import json

from django.db.models import Max

from agent_builder.models import AgentRun, AgentRunEvent

__all__ = ['next_seq', 'append_events']

EVENT_TYPE_MAX = 40


def next_seq(run_id):
    """Следующий свободный ``seq`` запуска (``MAX+1``; 1 для пустого потока)."""
    last = (
        AgentRunEvent.objects.filter(run_id=run_id)
        .aggregate(last=Max('seq'))['last']
    )
    return int(last or 0) + 1


def append_events(run_id, events):
    """Записать события шага по порядку; вернуть последний выданный ``seq`` (0 — пусто).

    ``events`` — список dict ``{"type", "node_id", "payload"}`` от рантайма
    или сервисов. ``node_id`` переносится в ``payload["node_id"]``, если событие
    относится к узлу. Payload приводится к JSON-совместимому виду.
    """
    seq = next_seq(run_id) - 1
    objects = []
    for event in events or ():
        if not isinstance(event, dict):
            continue
        event_type = str(event.get('type') or '')[:EVENT_TYPE_MAX]
        if not event_type:
            continue
        payload = event.get('payload')
        payload = dict(payload) if isinstance(payload, dict) else {}
        node_id = event.get('node_id')
        if node_id is not None:
            payload.setdefault('node_id', node_id)
        payload = json.loads(json.dumps(payload, ensure_ascii=False, default=str))
        seq += 1
        objects.append(AgentRunEvent(
            run_id=run_id, seq=seq, type=event_type, payload=payload,
        ))
    if objects:
        AgentRunEvent.objects.bulk_create(objects)
        # Новая трасса после очистки: пометка «трасса удалена» устарела.
        AgentRun.objects.filter(pk=run_id, trace_purged_at__isnull=False).update(
            trace_purged_at=None,
        )
    return seq
