"""Корзина, удаление/восстановление и публичные ссылки.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from datetime import timedelta
from django.conf import settings
import uuid
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.db import transaction
from django.utils import timezone
from storage.domain.models import (
    Document,
    DocumentVersion,
    Folder,
    Project,
    User,
)
from issues.models import Issue

from storage.domain.services.access import (
    _check_company_access,
    _ensure_content_manager,
    _ensure_project_access,
    _is_project_gip,
    get_accessible_documents,
)
from storage.domain.services.permissions import (
    check_read_permission,
    check_write_permission,
)
from storage.domain.services.folders import _folder_subtree_ids


def delete_document(user: User, document: Document) -> Document:
    """Мягко удаляет документ."""
    if not check_write_permission(user, document.section):
        raise PermissionDenied("Нет прав на удаление документа")
    if not document.is_deleted:
        document.is_deleted = True
        document.deleted_at = timezone.now()
        document.deleted_with_parent = False
        document.save(update_fields=['is_deleted', 'deleted_at', 'deleted_with_parent'])
    return document


def delete_documents(user: User, documents) -> int:
    """Мягко удаляет несколько документов."""
    count = 0
    with transaction.atomic():
        for document in documents:
            delete_document(user, document)
            count += 1
    return count


def restore_document(user: User, document: Document) -> Document:
    """Восстанавливает документ из корзины."""
    if not check_write_permission(user, document.section):
        raise PermissionDenied("Нет прав на восстановление документа")
    if document.folder_id and document.folder.is_deleted:
        document.folder = None
    document.is_deleted = False
    document.deleted_at = None
    document.deleted_with_parent = False
    document.save(update_fields=[
        'is_deleted',
        'deleted_at',
        'deleted_with_parent',
        'folder',
        'updated_at',
    ])
    return document


def delete_folder(user: User, folder: Folder) -> None:
    """Мягко удаляет папку, вложенные папки и документы."""
    _ensure_content_manager(user, folder.project)
    folder_ids = _folder_subtree_ids(folder)
    now = timezone.now()
    with transaction.atomic():
        Folder.objects.filter(
            pk__in=folder_ids,
            is_deleted=False,
        ).update(
            is_deleted=True,
            deleted_at=now,
            deleted_with_parent=True,
        )
        Document.objects.filter(
            folder_id__in=folder_ids,
            is_deleted=False,
        ).update(
            is_deleted=True,
            deleted_at=now,
            deleted_with_parent=True,
        )


def restore_folder(user: User, folder: Folder) -> None:
    """Восстанавливает папку, вложенные папки и документы."""
    _ensure_content_manager(user, folder.project)
    folder_ids = _folder_subtree_ids(folder)
    with transaction.atomic():
        Folder.objects.filter(pk=folder.pk).update(
            is_deleted=False,
            deleted_at=None,
            deleted_with_parent=False,
        )
        Folder.objects.filter(
            pk__in=folder_ids,
            deleted_with_parent=True,
        ).update(
            is_deleted=False,
            deleted_at=None,
            deleted_with_parent=False,
        )
        Document.objects.filter(
            folder_id__in=folder_ids,
            deleted_with_parent=True,
        ).update(
            is_deleted=False,
            deleted_at=None,
            deleted_with_parent=False,
        )


def generate_share_link(user: User, document: Document) -> str:
    """Генерирует/продлевает публичный токен документа на настроенный TTL."""
    if not _can_manage_share_link(user, document):
        raise PermissionDenied("Нет прав на создание ссылки")
    if document.is_deleted:
        raise ValueError("Нельзя создать ссылку на удалённый документ")

    now = timezone.now()
    update_fields = []
    if not document.public_link_token:
        document.public_link_token = uuid.uuid4()
        update_fields.append('public_link_token')
    if (
        document.public_link_expires_at is None
        or document.public_link_expires_at <= now
    ):
        document.public_link_expires_at = now + timedelta(
            days=settings.SHARE_LINK_TTL_DAYS
        )
        update_fields.append('public_link_expires_at')
    if update_fields:
        document.save(update_fields=update_fields)
    return str(document.public_link_token)


def _can_manage_share_link(user: User, document: Document) -> bool:
    """Владелец документа, ГИП проекта или админ компании."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if not check_read_permission(user, document):
        return False
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        return True
    if document.created_by_id == user.pk:
        return True
    return _is_project_gip(user, document.project)


def revoke_share_link(user: User, document: Document) -> Document:
    """Отзывает публичную ссылку документа."""
    if not _can_manage_share_link(user, document):
        raise PermissionDenied("Нет прав на отзыв ссылки")
    if document.is_deleted:
        raise ValueError("Нельзя отозвать ссылку у удалённого документа")

    document.public_link_token = None
    document.public_link_expires_at = None
    document.save(update_fields=[
        'public_link_token',
        'public_link_expires_at',
    ])
    return document


def get_trash(user: User, project: Project) -> dict:
    """Удалённые документы и папки проекта для корзины."""
    _ensure_content_manager(user, project)
    return {
        'documents': Document.objects.filter(
            project=project,
            is_deleted=True,
        ).select_related('section', 'current_version').order_by('-deleted_at'),
        'folders': Folder.objects.filter(
            project=project,
            is_deleted=True,
        ).select_related('section', 'parent').order_by('-deleted_at'),
    }


def can_purge_trash(user: User, project: Project) -> bool:
    """Очищать корзину может только администратор компании (или superuser)."""
    if user.is_superuser:
        return True

    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.role != 'admin':
        return False

    return _check_company_access(user, project.company_id)


def empty_trash(user: User, project: Project, file_storage) -> dict:
    """Безвозвратно удаляет корзину проекта.

    Физические файлы удаляются через порт ``FileStorage``, затем записи
    версий, документов и папок удаляются из базы данных.
    """
    _ensure_project_access(user, project)
    if not can_purge_trash(user, project):
        raise PermissionDenied("Очистить корзину может только администратор")

    documents = Document.objects.filter(project=project, is_deleted=True)
    document_count = documents.count()
    folder_count = Folder.objects.filter(project=project, is_deleted=True).count()

    versions = list(
        DocumentVersion.objects.filter(document__in=documents).only('file')
    )
    # Спринт 5: маркапы замечаний удаляемых документов тоже подлежат очистке,
    # иначе в issues/crops/ накапливается мусор, на который нет ссылок.
    crop_paths = list(
        Issue.objects.filter(document__in=documents)
        .exclude(crop_image='')
        .values_list('crop_image', flat=True)
    )
    stale_paths = [
        version.file.name for version in versions if version.file
    ] + list(crop_paths)

    with transaction.atomic():
        Document.objects.filter(project=project, is_deleted=True).delete()
        Folder.objects.filter(project=project, is_deleted=True).delete()

    # Спринт 5: файлы удаляем только после фиксации транзакции (on_commit).
    # Раньше физическое удаление шло до БД: падение БД оставляло записи
    # без файлов. Теперь наоборот — при откате файлы остаются на месте.
    def _cleanup_files() -> None:
        for path in stale_paths:
            try:
                file_storage.delete(path)
            except OSError:
                continue

    transaction.on_commit(_cleanup_files)

    return {'documents': document_count, 'folders': folder_count}


def get_documents_for_archive(user: User, document_ids) -> QuerySet:
    """Документы для ZIP-архива с проверкой доступа."""
    ids = [value for value in document_ids if str(value).isdigit()]
    return (
        get_accessible_documents(user)
        .filter(pk__in=ids, is_deleted=False)
        .select_related('current_version', 'section')
        .order_by('section__order', 'code')
    )


def get_folder_documents(user: User, folder: Folder) -> QuerySet:
    """Документы папки и вложенных папок для ZIP-архива."""
    _ensure_project_access(user, folder.project)
    if folder.is_deleted:
        raise ValueError("Папка находится в корзине")
    folder_ids = _folder_subtree_ids(folder)
    return (
        get_accessible_documents(user)
        .filter(
            project=folder.project,
            folder_id__in=folder_ids,
            is_deleted=False,
        )
        .select_related('current_version', 'section')
        .order_by('section__order', 'code')
    )
