"""Журнал аудита запусков (волна 8, шаг 8.6).

Пишутся два вида событий:

* ``guardrail.triggered`` — срабатывание ограждения при исполнении шага
  (``record_guardrail_audit``): правило, стадия, код и узел запуска;
  решение системное, поэтому ``actor`` — ``None``;
* ``human.decision`` — решение человека approve/reject/edit
  (``record_human_decision_audit``): решение, узел, актор. Актор-пользователь
  сохраняется ссылкой ``actor``; если решение пришло без пользователя
  (сервисный/системный вызов) — ``actor=None``, имя актора остаётся в
  ``details['actor']``. Текст комментария в аудит не входит (только без
  секретов и текстов), ``details`` дополнительно маскируются ``mask_secrets``.

Вызывать внутри транзакции шага/решения под блокировкой строки запуска.
"""

from __future__ import annotations

from agent_builder.domain.masking import mask_secrets
from agent_builder.models import AgentAuditLog

__all__ = [
    'AUDIT_GUARDRAIL',
    'AUDIT_HUMAN_DECISION',
    'record_guardrail_audit',
    'record_human_decision_audit',
]

AUDIT_GUARDRAIL = 'guardrail.triggered'
AUDIT_HUMAN_DECISION = 'human.decision'
DETAIL_TEXT_LIMIT = 500


def record_guardrail_audit(run, events):
    """Записать аудит по событиям ``guardrail.triggered`` шага; вернуть число строк."""
    rows = []
    for event in events or ():
        if not isinstance(event, dict) or event.get('type') != 'guardrail.triggered':
            continue
        payload = event.get('payload')
        payload = payload if isinstance(payload, dict) else {}
        node_id = event.get('node_id') or payload.get('node_id') or ''
        details = mask_secrets({
            'rule': payload.get('rule') or '',
            'stage': payload.get('stage') or '',
            'code': payload.get('code') or '',
            'guardrail_node_id': payload.get('guardrail_node_id') or '',
            'node_id': str(node_id or ''),
        }, max_length=DETAIL_TEXT_LIMIT)
        rows.append(AgentAuditLog(
            company_id=run.company_id,
            run_id=run.pk,
            actor=None,
            action=AUDIT_GUARDRAIL,
            details=details,
        ))
    if rows:
        AgentAuditLog.objects.bulk_create(rows)
    return len(rows)


def record_human_decision_audit(run, *, decision, node_id='', actor=None,
                               actor_name=''):
    """Записать аудит решения человека; ``actor`` — пользователь или ``None``."""
    details = mask_secrets({
        'decision': str(decision or '')[:32],
        'node_id': str(node_id or ''),
        'actor': str(actor_name or '')[:150],
    }, max_length=DETAIL_TEXT_LIMIT)
    return AgentAuditLog.objects.create(
        company_id=run.company_id,
        run_id=run.pk,
        actor=actor,
        action=AUDIT_HUMAN_DECISION,
        details=details,
    )
