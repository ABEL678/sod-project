"""Зафиксированные одобрения HITL для пишущих инструментов GIP (волна 2.3).

Источник истины — журнал аудита ``AgentAuditLog``: запись ``human.decision``
с ``details['decision'] == 'approve'`` (её пишет ``resume_run`` в одной
транзакции с сохранением чекпоинта; содержит автора ``details['actor']``
и время ``created_at``). Решение ``reject``/``edit`` одобрением записи в
GIP НЕ считается; ``edit`` может использоваться графом как исправленные
данные, но права на запись не даёт.

``approval_id`` — детерминированная строка
``sod-hitl-run-<run_id>-audit-<audit_id>`` (≤ 200 символов, контракт GIP
§4.2): одно и то же зафиксированное решение всегда даёт один и тот же
идентификатор, а повторная доставка шага — тот же ``Idempotency-Key``.
"""

from __future__ import annotations

from typing import Any

from agent_builder.models import AgentAuditLog

from .audit import AUDIT_HUMAN_DECISION

__all__ = [
    'APPROVAL_ID_PREFIX',
    'approval_id_for',
    'resolve_run_approval',
]

APPROVAL_ID_PREFIX = 'sod-hitl'


def approval_id_for(run_id: int, audit_id: int) -> str:
    """Детерминированный ``approval_id`` по запуску и записи аудита решения."""
    return f'{APPROVAL_ID_PREFIX}-run-{int(run_id)}-audit-{int(audit_id)}'


def resolve_run_approval(run_id: int) -> dict[str, Any] | None:
    """Последнее зафиксированное ``approve`` запуска или ``None``.

    Возвращает ``{'approval_id', 'audit_id', 'actor', 'decided_at'}``.
    Нет записи об одобрении (или журнал недоступен) — ``None``: пишущий
    инструмент откажет кодом ``approval_required`` без сетевого вызова.
    """
    rows = (
        AgentAuditLog.objects.filter(
            run_id=run_id, action=AUDIT_HUMAN_DECISION,
        )
        .order_by('-id')
        .values_list('pk', 'details', 'created_at')
    )
    for audit_id, details, created_at in rows:
        if not isinstance(details, dict):
            continue
        if details.get('decision') != 'approve':
            continue
        return {
            'approval_id': approval_id_for(run_id, audit_id),
            'audit_id': audit_id,
            'actor': str(details.get('actor') or ''),
            'decided_at': created_at.isoformat() if created_at else '',
        }
    return None
