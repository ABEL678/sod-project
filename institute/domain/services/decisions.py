"""Сервис человеческих решений по находкам (S-17, FR-7, И5).

Единственная точка записи ``FindingHumanDecision``. Решение:

- разрешено только уполномоченной роли (``institute.domain.access``,
  предикаты ролей/Company — из ядра, не копия);
- всегда новая строка журнала (``append-only``), история не переписывается;
- **не** меняет ``Finding.candidate_status``, ``Issue.status`` и ``Document``:
  «Принято» — вердикт человека по находке, а не «исправлено»/«закрыто».
  Закрытие замечания — только человек через существующий
  ``update_issue_status()`` и матрицу ролей замечаний.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from institute.domain import access
from institute.domain.decision_models import (
    FindingDecision,
    FindingHumanDecision,
)

COMMENT_MAX_LENGTH = 4000


def user_display_name(user) -> str:
    """Имя человека для подписи-атрибута журнала (как IssueClosureLog)."""
    return (user.get_full_name() or user.username or '').strip()[:150]


def get_finding_decisions(finding):
    """История решений по находке: новые сверху (для панели и шаблонов)."""
    return (
        FindingHumanDecision.objects.filter(finding=finding)
        .select_related('author')
        .order_by('-decided_at', '-pk')
    )


def record_finding_decision(*, user, finding, decision: str, comment: str = ''):
    """Записать человеческое решение по находке (новая строка журнала).

    Исключения: ``ValidationError`` — недопустимое решение/пустой обязательный
    комментарий; ``PermissionDenied`` — нет права принимать решение по
    находке (наблюдатель, чужая компания/документ и т.п.).
    """
    decision = (decision or '').strip()
    comment = (comment or '').strip()

    if decision not in dict(FindingDecision.choices):
        raise ValidationError(
            {'decision': 'Недопустимое решение: ожидается «принято», '
                         '«отклонено» или «на доработку».'},
        )
    if (
        decision in (FindingDecision.REJECTED, FindingDecision.NEEDS_REWORK)
        and not comment
    ):
        raise ValidationError(
            {'comment': 'Для решения «Отклонено» или «На доработку» '
                        'нужен комментарий.'},
        )
    if len(comment) > COMMENT_MAX_LENGTH:
        raise ValidationError(
            {'comment': f'Комментарий слишком длинный (максимум '
                        f'{COMMENT_MAX_LENGTH} символов).'},
        )

    if not access.can_decide_finding(user, finding):
        raise PermissionDenied(
            'Нет прав принимать решение по этой находке.',
        )

    profile = getattr(user, 'userprofile', None)
    role = profile.role if profile is not None else ''

    with transaction.atomic():
        return FindingHumanDecision.objects.create(
            finding=finding,
            decision=decision,
            comment=comment,
            author=user,
            author_name=user_display_name(user),
            author_role=(role or '')[:32],
        )
