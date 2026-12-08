"""Организация: сотрудники и реквизиты.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from storage.domain.models import Company, Section, User, UserProfile

from storage.domain.services.access import (
    _clear_profile_cache,
    _is_company_admin,
)


def get_company_members(company: Company):
    """Все профили пользователей компании."""
    return UserProfile.objects.filter(company=company).select_related('user')


def add_company_member(
    actor: User,
    company: Company,
    user: User,
    role: str,
    allowed_sections=None,
) -> UserProfile:
    """Добавляет пользователя в компанию или меняет его роль."""
    valid_roles = {code for code, _ in UserProfile.ROLE_CHOICES}
    if role not in valid_roles:
        raise ValueError('Неверная роль пользователя')

    # Сброс кэша user.userprofile у актёра: роль могла быть обновлена
    # через queryset, который закэшировал устаревший профиль.
    _clear_profile_cache(actor)

    # Хардендинг: админ ЭТОЙ компании, а не любой (superuser — вне
    # ограничений). Вьюхи это проверяют, сервис — защищает от прямых вызовов.
    if not actor.is_superuser:
        actor_profile = getattr(actor, 'userprofile', None)
        if (
            actor_profile is None
            or actor_profile.company_id != company.pk
        ):
            raise PermissionDenied(
                'Управлять участниками можно только своей компании'
            )

    if role == 'admin' and not _is_company_admin(actor):
        raise PermissionDenied(
            'Только администратор или суперюзер может назначать администраторов'
        )

    # «Руководитель» — системная роль организации, назначается её
    # владельцем (администратором компании), см. SPEC 2.0, этап РВИ.
    if role == 'manager' and not _is_company_admin(actor):
        raise PermissionDenied(
            'Только администратор или суперюзер организации может '
            'назначать руководителя'
        )

    profile = UserProfile.objects.filter(user=user).first()
    if (
        profile is not None
        and profile.company_id is not None
        and profile.company_id != company.pk
    ):
        raise PermissionDenied(
            'Пользователь уже принадлежит другой компании'
        )

    if (
        profile is not None
        and profile.role == 'admin'
        and not _is_company_admin(actor)
    ):
        raise PermissionDenied(
            'Только администратор или суперюзер может изменять администраторов'
        )

    if allowed_sections is not None:
        section_ids = [
            getattr(section, 'pk', section)
            for section in allowed_sections
        ]
        unique_ids = set(section_ids)
        sections = Section.objects.filter(pk__in=unique_ids)
        if sections.count() != len(unique_ids):
            raise ValueError('Один или несколько разделов не найдены')
        if sections.exclude(project__company=company).exists():
            raise ValueError(
                'Разделы должны принадлежать компании пользователя'
            )
    else:
        section_ids = None

    with transaction.atomic():
        if profile is None:
            profile = UserProfile(user=user)

        profile.company = company
        profile.role = role
        profile.save()

        if section_ids is not None:
            if role in ('developer', 'contractor'):
                profile.allowed_sections.set(section_ids)
            else:
                profile.allowed_sections.clear()

    _clear_profile_cache(user)
    return profile


def remove_company_member(actor: User, company: Company, user: User) -> None:
    """Убирает пользователя из компании, сохраняя его профиль."""
    _clear_profile_cache(actor)
    if not actor.is_superuser:
        actor_profile = getattr(actor, 'userprofile', None)
        if (
            actor_profile is None
            or actor_profile.company_id != company.pk
        ):
            raise PermissionDenied(
                'Управлять участниками можно только своей компании'
            )

    target_profile = UserProfile.objects.filter(
        company=company, user=user
    ).first()
    if target_profile is None:
        return

    if target_profile.role == 'admin' and not _is_company_admin(actor):
        raise PermissionDenied(
            'Только администратор или суперюзер может удалять администраторов'
        )

    target_profile.company = None
    target_profile.save(update_fields=['company'])
    _clear_profile_cache(user)


def update_company_info(
    company: Company,
    name: str | None = None,
    logo=None,
    is_private: bool | None = None,
) -> Company:
    """Обновляет название, логотип и приватность компании."""
    if name is not None:
        company.name = name.strip()
    if logo is not None:
        company.logo = logo
    if is_private is not None:
        company.is_private = is_private
    company.save()
    return company
