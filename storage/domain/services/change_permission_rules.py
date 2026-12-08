"""Требования РВИ, видимость и аннулирование документа.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from storage.domain.models import (
    ChangePermission,
    ChangePermissionDocument,
    Document,
    Project,
    User,
)
from issues.services import approval_outcome

from storage.domain.services.access import (
    _check_company_access,
    _is_project_admin,
    _is_project_gip,
    get_user_company,
)


# ---------------------------------------------------------------------
# W4-2: точки срабатывания РВИ
# ---------------------------------------------------------------------

# Состояния, в которых изменение документа требует утверждённого РВИ.
# WIP-состояния правятся свободно (SPEC 2.0, волна 4).
CHANGE_PERMISSION_REQUIRED_STATES = frozenset({
    Document.STATE_SHARED,
    Document.STATE_APPROVED,
    Document.STATE_ARCHIVED,
})

WIP_DOCUMENT_STATES = frozenset({
    Document.STATE_WIP_DRAFT,
    Document.STATE_WIP_INTERNAL_REVIEW,
    Document.STATE_WIP_REWORK,
    Document.STATE_WIP_READY,
})


def change_permission_required(document: Document) -> bool:
    """Требуется ли РВИ для новой версии существующего документа.

    Охват (задача 1.1 W4-2): «На согласовании» (итог A/B), «Опубликован»,
    «Архив». Документы WIP правятся свободно. «И» (прилагаемый) — повторная
    загрузка версии БЕЗ РВИ в любой зоне (Спека 3.7).

    W7 (решение владельца 01.12.2026): охват = согласованные документы
    на этапе «На согласовании» и дальше; из ИСХОДНОЙ загрузки (первая
    версия) РВИ выводится в ``upload_document`` — там видно наличие
    версий, эта функция про состояние карточки.
    """
    if getattr(document, 'is_attached', False):
        return False
    if document.state not in CHANGE_PERMISSION_REQUIRED_STATES:
        return False
    if document.state == Document.STATE_SHARED:
        # Итог C и так блокирует действия; для A/B изменение уже
        # переданного документа требует разрешения.
        return approval_outcome(document) in ('A', 'B')
    return True


def _expected_change_permission_message(document: Document) -> str:
    """Понятное пользователю сообщение: какое РВИ ожидается."""
    available = (
        ChangePermissionDocument.objects
        .filter(
            document=document,
            permission__status=ChangePermission.STATUS_APPROVED,
            applied_at__isnull=True,
        )
        .select_related('permission')
        .order_by('permission__code', 'pk')
    )
    labels = [
        f'{link.permission.code or "РВИ без обозначения"} '
        f'(изм. {link.change_number})'
        for link in available
    ]
    if labels:
        return (
            "Для изменения документа требуется основание — утверждённое "
            "РВИ с нерасходованным изменением. Доступны: "
            + ', '.join(labels)
        )
    return (
        "Для изменения документа требуется утверждённое РВИ с "
        "нерасходованным изменением. Подходящих РВИ нет — оформите "
        "черновик, добавьте документ и утвердите разрешение."
    )


def _get_locked_change_permission_link(
    document: Document,
    permission: ChangePermission | int | None,
    *,
    allow_unarchive_reuse: bool = False,
) -> tuple[ChangePermissionDocument, bool]:
    """Проверяет и блокирует связь РВИ↔документ.

    Возвращает ``(link, consume)``: ``consume=True`` — изменение ещё не
    израсходовано и должно быть отмечено этим действием; ``False`` —
    изменение уже израсходовано выводом из архива, и та же связь
    переиспользуется для загрузки версии без повторного расхода.
    """
    if permission is None:
        raise PermissionDenied(_expected_change_permission_message(document))
    if isinstance(permission, int):
        permission = ChangePermission.objects.filter(pk=permission).first()
    if permission is None:
        raise PermissionDenied("Основание изменения (РВИ) не найдено")

    link = (
        ChangePermissionDocument.objects
        .select_for_update()
        .select_related('permission')
        .filter(document=document, permission=permission)
        .first()
    )
    if link is None:
        raise PermissionDenied(
            f'РВИ {permission.code or "без обозначения"} не связано с '
            f'документом {document.code}'
        )
    if permission.status != ChangePermission.STATUS_APPROVED:
        raise PermissionDenied(
            f'РВИ {permission.code or "без обозначения"} не утверждено — '
            "ожидается утверждённое РВИ с нерасходованным изменением"
        )
    if link.applied_at is not None:
        if (
            allow_unarchive_reuse
            and link.applied_action
            == ChangePermissionDocument.APPLIED_BY_UNARCHIVE
            and document.state in WIP_DOCUMENT_STATES
        ):
            return link, False
        raise PermissionDenied(
            f'Изменение по РВИ {permission.code or "без обозначения"} '
            "уже израсходовано"
        )
    return link, True


def get_visible_change_permissions(user: User):
    """РВИ, видимые пользователю (W4-2, доступ по образцу документов).

    - Руководитель и администратор — все РВИ организации;
    - ГИП — РВИ проектов, где он ГИП;
    - остальные участники проекта — РВИ проектов своего членства;
    - viewer и не-участники — ничего.
    """
    queryset = ChangePermission.objects.select_related(
        'project', 'organization', 'author', 'approved_by',
    )
    if user is None or not user.is_authenticated:
        return queryset.none()
    if user.is_superuser:
        return queryset
    profile = getattr(user, 'userprofile', None)
    company = get_user_company(user)
    if profile is None or company is None:
        return queryset.none()
    if profile.role in ('manager', 'admin'):
        return queryset.filter(organization=company)
    if profile.role == 'viewer':
        return queryset.none()
    if profile.role == 'gip':
        return queryset.filter(
            project__memberships__user=user,
            project__memberships__role_in_project='gip',
        ).distinct()
    return queryset.filter(
        project__memberships__user=user,
    ).distinct()


def can_view_change_permission(user: User, permission: ChangePermission) -> bool:
    """Может ли пользователь открыть карточку РВИ."""
    return get_visible_change_permissions(user).filter(pk=permission.pk).exists()


def can_create_change_permission(user: User, project: Project) -> bool:
    """Создавать черновик РВИ может ГИП проекта (и superuser)."""
    return _is_project_gip(user, project)


def annul_document(
    user: User,
    document: Document,
    permission: ChangePermission,
) -> Document:
    """Аннулирует документ по утверждённому РВИ (W4-2, задача 1.3).

    Доступно для документов в охвате РВИ (SHARED/Опубликован/Архив) и
    только ГИП проекта (или администратор). РВИ обязано быть утверждено,
    связано с документом и иметь нерасходованное изменение; изменение
    расходуется этим действием (``applied_action='annulment'``).
    Содержание РВИ должно содержать запись «аннулировать» — это
    смысловое требование ГОСТ; жёсткая проверка текста не выполняется.
    """
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Требуется авторизация")
    if not (
        _is_project_gip(user, document.project)
        or (
            _is_project_admin(user, document.project)
            and _check_company_access(
                user, document.project.company_id,
            )
        )
    ):
        raise PermissionDenied(
            "Аннулировать документ может ГИП проекта или администратор"
        )
    if document.is_deleted:
        raise ValueError("Документ находится в корзине")
    if document.is_annulled:
        raise ValidationError("Документ уже аннулирован")
    if not change_permission_required(document):
        raise ValueError(
            "Аннулирование доступно только для документа на этапе "
            "«На согласовании», «Опубликован» или «Архив»"
        )

    with transaction.atomic():
        locked_document = Document.objects.select_for_update().get(
            pk=document.pk,
        )
        link, consume = _get_locked_change_permission_link(
            locked_document, permission,
        )
        if not consume:
            raise PermissionDenied(
                "Изменение по этому РВИ уже израсходовано"
            )
        link.applied_at = timezone.now()
        link.applied_action = ChangePermissionDocument.APPLIED_BY_ANNULMENT
        link.save(update_fields=['applied_at', 'applied_action'])
        locked_document.annulled_at = timezone.now()
        locked_document.annulled_by = user
        locked_document.annulment_permission = permission
        locked_document.updated_at = timezone.now()
        locked_document.save(update_fields=[
            'annulled_at', 'annulled_by', 'annulment_permission',
            'updated_at',
        ])
    document.refresh_from_db()
    return document
