"""S-36 (FR-23): сервисы бригад (``Brigade``) — объединение звеньев под задачу.

Бригада собирает действующие звенья одной компании (и одного проекта, если
проект задан) под конкретную задачу; координатор — человек-член компании.
Мутации (создание/изменение/архивация/восстановление/удаление, состав) —
только admin/gip/superuser (``access.ensure_manage_links``) и только в
пределах своей компании; чужая компания/проект/звено — отказ.

Удаление — только для архивной бригады (сначала архивация), журнал аудита
сохраняется. ``Issue``/``Document`` не изменяются (И1).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from institute.domain import access
from institute.domain.link_models import (
    AuditAction,
    Brigade,
    BrigadeMember,
    BrigadeStatus,
    Link,
    LinkAuditEvent,
)
from institute.domain.services.links import record_audit

BRIGADE_EDITABLE_FIELDS = frozenset({
    'name', 'task', 'project', 'coordinator', 'coordinator_role',
})


def _brigade_snapshot(brigade: Brigade) -> dict:
    return {
        'brigade_id': brigade.pk,
        'company_id': brigade.company_id,
        'name': brigade.name,
        'task': brigade.task,
        'project_id': brigade.project_id,
        'status': str(brigade.status),
        'coordinator_id': brigade.coordinator_id,
        'coordinator_role': brigade.coordinator_role,
        'member_link_ids': sorted(
            BrigadeMember.objects.filter(brigade_id=brigade.pk)
            .values_list('link_id', flat=True)
        ),
    }


def _locked_brigade(brigade) -> Brigade:
    current = Brigade.objects.select_for_update().filter(pk=brigade.pk).first()
    if current is None:
        raise ValidationError('Бригада не найдена.')
    return current


def _guard(actor, company_id) -> None:
    access.ensure_manage_links(actor)
    access.ensure_company_registry_access(actor, company_id)


@transaction.atomic
def create_brigade(
    *,
    actor,
    company,
    name: str,
    task: str,
    coordinator,
    project=None,
    coordinator_role: str = '',
) -> Brigade:
    """Создать бригаду под задачу с координатором-человеком."""
    _guard(actor, getattr(company, 'pk', None))
    brigade = Brigade(
        company=company,
        name=(name or '').strip(),
        task=(task or '').strip(),
        project=project,
        coordinator=coordinator,
        coordinator_role=(coordinator_role or '').strip(),
        created_by=actor,
        status=BrigadeStatus.ACTIVE,
    )
    brigade.full_clean()
    brigade.save()
    record_audit(
        action=AuditAction.BRIGADE_CREATED, brigade=brigade, actor=actor,
        payload=_brigade_snapshot(brigade),
    )
    return brigade


@transaction.atomic
def update_brigade(brigade: Brigade, *, actor, **changes) -> Brigade:
    """Изменить название/задачу/проект/координатора бригады."""
    _guard(actor, brigade.company_id)
    unknown = set(changes) - BRIGADE_EDITABLE_FIELDS
    if unknown:
        raise ValueError(f'Поля бригады не редактируются сервисом: {sorted(unknown)}')
    current = _locked_brigade(brigade)
    before = _brigade_snapshot(current)
    for name, value in changes.items():
        if name in ('name', 'task', 'coordinator_role'):
            value = (value or '').strip()
        setattr(current, name, value)
    current.full_clean()
    current.save()
    record_audit(
        action=AuditAction.BRIGADE_UPDATED, brigade=current, actor=actor,
        payload={'before': before, 'after': _brigade_snapshot(current)},
    )
    return current


@transaction.atomic
def add_brigade_link(
    brigade: Brigade, link: Link, *, actor, role_in_brigade: str = '',
) -> BrigadeMember:
    """Включить действующее звено той же компании/проекта в действующую бригаду."""
    _guard(actor, brigade.company_id)
    current = _locked_brigade(brigade)
    if current.status != BrigadeStatus.ACTIVE:
        raise ValidationError('Состав архивной бригады изменять нельзя.')
    if BrigadeMember.objects.filter(brigade=current, link=link).exists():
        raise ValidationError('Звено уже входит в бригаду.')
    member = BrigadeMember(
        brigade=current,
        link=link,
        role_in_brigade=(role_in_brigade or '').strip(),
        added_by=actor,
    )
    member.full_clean()
    member.save()
    record_audit(
        action=AuditAction.MEMBER_ADDED, brigade=current, link=link, actor=actor,
        payload={
            'brigade_id': current.pk, 'link_id': link.pk,
            'role_in_brigade': member.role_in_brigade,
        },
    )
    return member


@transaction.atomic
def remove_brigade_link(brigade: Brigade, link: Link, *, actor) -> None:
    """Исключить звено из бригады (состав архивной бригады неизменяем)."""
    _guard(actor, brigade.company_id)
    current = _locked_brigade(brigade)
    if current.status != BrigadeStatus.ACTIVE:
        raise ValidationError('Состав архивной бригады изменять нельзя.')
    member = BrigadeMember.objects.filter(brigade=current, link_id=link.pk).first()
    if member is None:
        raise ValidationError('Звено не входит в бригаду.')
    payload = {
        'brigade_id': current.pk, 'link_id': link.pk,
        'role_in_brigade': member.role_in_brigade,
    }
    member.delete()
    record_audit(
        action=AuditAction.MEMBER_REMOVED, brigade=current, link=link, actor=actor,
        payload=payload,
    )


@transaction.atomic
def archive_brigade(brigade: Brigade, *, actor, reason: str = '') -> Brigade:
    """Архивировать бригаду (admin/gip/superuser); маршрут архива не строится."""
    _guard(actor, brigade.company_id)
    current = _locked_brigade(brigade)
    if current.status == BrigadeStatus.ARCHIVED:
        raise ValidationError('Бригада уже в архиве.')
    current.status = BrigadeStatus.ARCHIVED
    current.archived_at = timezone.now()
    current.archived_by = actor
    current.archive_reason = (reason or '').strip()
    current.save(update_fields=[
        'status', 'archived_at', 'archived_by', 'archive_reason', 'updated_at',
    ])
    record_audit(
        action=AuditAction.BRIGADE_ARCHIVED, brigade=current, actor=actor,
        payload={'reason': current.archive_reason, 'brigade': _brigade_snapshot(current)},
    )
    return current


@transaction.atomic
def restore_brigade(brigade: Brigade, *, actor) -> Brigade:
    """Восстановить архивную бригаду в active (полная перевалидация)."""
    _guard(actor, brigade.company_id)
    current = _locked_brigade(brigade)
    if current.status != BrigadeStatus.ARCHIVED:
        raise ValidationError('Восстановить можно только архивную бригаду.')
    current.status = BrigadeStatus.ACTIVE
    current.archived_at = None
    current.archived_by = None
    current.archive_reason = ''
    current.full_clean()
    current.save()
    record_audit(
        action=AuditAction.BRIGADE_RESTORED, brigade=current, actor=actor,
        payload=_brigade_snapshot(current),
    )
    return current


@transaction.atomic
def delete_brigade(brigade: Brigade, *, actor) -> None:
    """Удалить архивную бригаду (admin/gip/superuser); журнал сохраняется."""
    _guard(actor, brigade.company_id)
    current = _locked_brigade(brigade)
    if current.status != BrigadeStatus.ARCHIVED:
        raise ValidationError('Удалить можно только архивную бригаду (сначала архивация).')
    snapshot = _brigade_snapshot(current)
    current.delete()
    record_audit(
        action=AuditAction.BRIGADE_DELETED, brigade=None, actor=actor,
        payload=snapshot,
    )


def brigade_history(brigade: Brigade, *, actor=None):
    """История бригады (события аудита), новые сверху."""
    if actor is not None:
        access.ensure_company_registry_access(actor, brigade.company_id)
    return LinkAuditEvent.objects.filter(brigade_id=brigade.pk).order_by('-created_at', '-pk')


def list_brigade_links(brigade: Brigade):
    """Звенья бригады (детерминированный порядок приоритета/точности)."""
    return (
        Link.objects.filter(brigade_memberships__brigade_id=brigade.pk)
        .select_related('human_user', 'agent_position', 'project', 'section')
        .order_by('priority', 'pk')
    )
