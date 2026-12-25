"""Аудит внешних действий К7 (волна 2.1B, §7 контракта).

Каждое действие внешнего API пишется в ``AgentAuditLog``: компания — из
токена, ``actor=None`` (внешний инициатор не пользователь Django),
``action`` — ``agent.*``, ``details`` — только безопасные метаданные
(числовой ``token_id`` и ``token_prefix`` вместо токена/``token_hash``,
объект, внешний инициатор). Значения маскируются ``mask_secrets``;
сырой ``Idempotency-Key`` не пишется — только его хеш.
"""

from __future__ import annotations

from agent_builder.domain.masking import mask_secrets
from agent_builder.models import AgentAuditLog

__all__ = [
    'AUDIT_GRAPH_CREATE',
    'AUDIT_GRAPH_UPDATE',
    'AUDIT_VALIDATE',
    'AUDIT_RUN_CREATE',
    'AUDIT_RUN_CANCEL',
    'AUDIT_RUN_RESUME',
    'AUDIT_DETAILS_LIMIT',
    'record_external_audit',
]

AUDIT_GRAPH_CREATE = 'agent.graph.create'
AUDIT_GRAPH_UPDATE = 'agent.graph.update'
AUDIT_VALIDATE = 'agent.validate'
AUDIT_RUN_CREATE = 'agent.run.create'
AUDIT_RUN_CANCEL = 'agent.run.cancel'
AUDIT_RUN_RESUME = 'agent.run.resume'
AUDIT_DETAILS_LIMIT = 500


def record_external_audit(
    *, token, action, object_type, object_id, run=None, version=None,
    decision=None, source=None, actor_external_id=None, on_behalf_of=None,
    extra=None,
):
    """Записать аудит внешнего действия К7; вернуть строку ``AgentAuditLog``."""
    obj = {'type': object_type, 'id': object_id}
    if version is not None:
        obj['version'] = version
    details = {
        'company_id': token.company_id,
        'source': source or 'external_api',
        'actor_external_id': actor_external_id,
        'on_behalf_of': on_behalf_of,
        'object': obj,
    }
    if decision is not None:
        details['decision'] = decision
    if extra:
        details.update(extra)
    details = mask_secrets(details, max_length=AUDIT_DETAILS_LIMIT)
    # Идентификатор и префикс токена — безопасные метаданные (§7): имена
    # ключей содержат слово «token», поэтому добавляются после маскирования.
    # Сам токен и token_hash в аудит не попадают.
    details['token_id'] = token.pk
    details['token_prefix'] = token.token_prefix
    return AgentAuditLog.objects.create(
        company=token.company, run=run, actor=None, action=action, details=details,
    )
