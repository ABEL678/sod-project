"""Сигналы инвалидации кэша сверки (S-32, FR-12).

Подключаются в ``InstituteConfig.ready()``. Каждый хук обёрнут в
``_safe``: сбой инвалидации логируется и НИКОГДА не ломает существующие
сервисы/сохранение сущностей. Инвалидация двойная: явное удаление записей
+ новый generation-токен (старые ключи становятся недостижимы даже при гонке).

События:
- права/членство/роль: ``UserProfile`` (save/delete, M2M ``allowed_sections``),
  ``ProjectMembership`` (save/delete) → ``invalidate_for_access``;
- редакция документа/корпус: ``DocumentVersion``, ``ProjectDocumentChunk``,
  ``Document`` (save/delete) → ``invalidate_for_document``/``project``;
  ``InternalChunk`` → ``invalidate_for_internal_corpus``;
- скилл/шаг/выдача: ``Skill``, ``SkillStep``, ``SkillGrant``;
- должность (модель/статус): ``Position``;
- замечание: ``Issue``;
- проект (архивация/удаление): ``Project``.

Архитектурный барьер И1: модуль института не импортирует ORM ядра
(``storage``/``issues``) и не пишет в Issue/Document. Чужие модели
подключаются строковыми ``sender`` (ленивая привязка Django), а нужные
идентификаторы читаются из связей экземпляра только на чтение.
"""

from __future__ import annotations

import logging

from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from institute.domain.models import Position, Skill, SkillGrant, SkillStep
from institute.domain.services import cache

logger = logging.getLogger(__name__)


def _safe(label: str, fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 — хук инвалидации не ломает сервисы
        logger.warning('S-32: инвалидация кэша (%s) не удалась', label, exc_info=True)


def _project_id_of_version(instance):
    """project_id документа версии/чанка только чтением связи; None при удалении."""
    try:
        document = instance.document
        return document.project_id
    except Exception:  # noqa: BLE001 — документ уже удалён (каскад) → None
        return None


# --- Должность: модель/primary/fallback/статус ---------------------------------

@receiver(post_save, sender=Position, dispatch_uid='institute_cache_position_save')
def _position_saved(sender, instance, **kwargs):
    _safe('position_save', cache.invalidate_for_position, instance.pk)


@receiver(post_delete, sender=Position, dispatch_uid='institute_cache_position_delete')
def _position_deleted(sender, instance, **kwargs):
    _safe('position_delete', cache.invalidate_for_position, instance.pk)


# --- Скилл/шаг/выдача -----------------------------------------------------------

@receiver(post_save, sender=Skill, dispatch_uid='institute_cache_skill_save')
def _skill_saved(sender, instance, **kwargs):
    _safe('skill_save', cache.invalidate_for_skill, instance.pk)


@receiver(post_delete, sender=Skill, dispatch_uid='institute_cache_skill_delete')
def _skill_deleted(sender, instance, **kwargs):
    _safe('skill_delete', cache.invalidate_for_skill, instance.pk)


@receiver(post_save, sender=SkillStep, dispatch_uid='institute_cache_step_save')
def _step_saved(sender, instance, **kwargs):
    _safe('skillstep_save', cache.invalidate_for_skill, instance.skill_id)


@receiver(post_delete, sender=SkillStep, dispatch_uid='institute_cache_step_delete')
def _step_deleted(sender, instance, **kwargs):
    _safe('skillstep_delete', cache.invalidate_for_skill, instance.skill_id)


@receiver(post_save, sender=SkillGrant, dispatch_uid='institute_cache_grant_save')
def _grant_saved(sender, instance, **kwargs):
    _safe(
        'grant_save', cache.invalidate_for_grant,
        instance.position_id, instance.skill_id,
    )


@receiver(post_delete, sender=SkillGrant, dispatch_uid='institute_cache_grant_delete')
def _grant_deleted(sender, instance, **kwargs):
    _safe(
        'grant_delete', cache.invalidate_for_grant,
        instance.position_id, instance.skill_id,
    )


# --- Проект/документ/версия/чанки ----------------------------------------------

@receiver(post_save, sender='storage.Project', dispatch_uid='institute_cache_project_save')
def _project_saved(sender, instance, **kwargs):
    _safe('project_save', cache.invalidate_for_project, instance.pk)


@receiver(post_delete, sender='storage.Project', dispatch_uid='institute_cache_project_delete')
def _project_deleted(sender, instance, **kwargs):
    _safe('project_delete', cache.invalidate_for_project, instance.pk)


@receiver(post_save, sender='storage.Document', dispatch_uid='institute_cache_document_save')
def _document_saved(sender, instance, **kwargs):
    _safe(
        'document_save', cache.invalidate_for_document,
        instance.pk, project_id=instance.project_id,
    )


@receiver(post_delete, sender='storage.Document', dispatch_uid='institute_cache_document_delete')
def _document_deleted(sender, instance, **kwargs):
    _safe(
        'document_delete', cache.invalidate_for_document,
        instance.pk, project_id=instance.project_id,
    )


@receiver(post_save, sender='storage.DocumentVersion', dispatch_uid='institute_cache_version_save')
def _version_saved(sender, instance, **kwargs):
    _safe(
        'version_save', cache.invalidate_for_document,
        instance.document_id, project_id=_project_id_of_version(instance),
    )


@receiver(post_delete, sender='storage.DocumentVersion', dispatch_uid='institute_cache_version_delete')
def _version_deleted(sender, instance, **kwargs):
    _safe(
        'version_delete', cache.invalidate_for_document,
        instance.document_id, project_id=_project_id_of_version(instance),
    )


@receiver(post_save, sender='ai_checks.ProjectDocumentChunk', dispatch_uid='institute_cache_chunk_save')
def _chunk_saved(sender, instance, **kwargs):
    _safe(
        'chunk_save', cache.invalidate_for_document,
        instance.document_id, project_id=_project_id_of_version(instance),
    )


@receiver(post_delete, sender='ai_checks.ProjectDocumentChunk', dispatch_uid='institute_cache_chunk_delete')
def _chunk_deleted(sender, instance, **kwargs):
    _safe(
        'chunk_delete', cache.invalidate_for_document,
        instance.document_id, project_id=_project_id_of_version(instance),
    )


@receiver(post_save, sender='ai_checks.InternalChunk', dispatch_uid='institute_cache_internal_chunk_save')
def _internal_chunk_saved(sender, instance, **kwargs):
    _safe('internal_chunk_save', cache.invalidate_for_internal_corpus)


@receiver(post_delete, sender='ai_checks.InternalChunk', dispatch_uid='institute_cache_internal_chunk_delete')
def _internal_chunk_deleted(sender, instance, **kwargs):
    _safe('internal_chunk_delete', cache.invalidate_for_internal_corpus)


# --- Замечание -----------------------------------------------------------------

@receiver(post_save, sender='issues.Issue', dispatch_uid='institute_cache_issue_save')
def _issue_saved(sender, instance, **kwargs):
    _safe('issue_save', cache.invalidate_for_issue, instance.pk)


@receiver(post_delete, sender='issues.Issue', dispatch_uid='institute_cache_issue_delete')
def _issue_deleted(sender, instance, **kwargs):
    _safe('issue_delete', cache.invalidate_for_issue, instance.pk)


# --- Права/членство/роль -------------------------------------------------------

@receiver(post_save, sender='storage.UserProfile', dispatch_uid='institute_cache_profile_save')
def _profile_saved(sender, instance, **kwargs):
    _safe('profile_save', cache.invalidate_for_access, instance.company_id)


@receiver(post_delete, sender='storage.UserProfile', dispatch_uid='institute_cache_profile_delete')
def _profile_deleted(sender, instance, **kwargs):
    _safe('profile_delete', cache.invalidate_for_access, instance.company_id)


@receiver(
    m2m_changed, sender='storage.UserProfile_allowed_sections',
    dispatch_uid='institute_cache_profile_sections',
)
def _profile_sections_changed(sender, instance, action, **kwargs):
    if action in ('post_add', 'post_remove', 'post_clear'):
        _safe('profile_sections', cache.invalidate_for_access, getattr(instance, 'company_id', None))


def _company_of_membership(instance):
    try:
        return instance.project.company_id
    except Exception:  # noqa: BLE001 — проект уже удалён → широкий сброс
        return None


@receiver(post_save, sender='storage.ProjectMembership', dispatch_uid='institute_cache_membership_save')
def _membership_saved(sender, instance, **kwargs):
    _safe('membership_save', cache.invalidate_for_access, _company_of_membership(instance))


@receiver(post_delete, sender='storage.ProjectMembership', dispatch_uid='institute_cache_membership_delete')
def _membership_deleted(sender, instance, **kwargs):
    _safe('membership_delete', cache.invalidate_for_access, _company_of_membership(instance))
