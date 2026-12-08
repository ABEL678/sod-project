"""Перемещение документов и записи журнала изменений (ChangeSet).

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from storage.domain.models import (
    ChangeSetEntry,
    Document,
    Folder,
    Section,
    User,
)
from issues.services import ACTIVE_ISSUE_STATUSES, approval_outcome

from storage.domain.services.common import (
    _effective_zone,
    _is_canonical_zone_folder,
    logger,
)
from storage.domain.services.permissions import (
    check_write_permission,
    check_zone_permission,
)
from storage.domain.services.folders import get_folder_mark_id


def move_document(
    user: User,
    document: Document,
    folder: Folder | None,
    allow_section_change: bool = False,
) -> Document:
    """Перемещает документ в папку проекта.

    Меняет только размещение (``folder``/``section``); этап жизненного
    цикла (``Document.state``) не меняется. Переходы между этапами
    выполняются только явными workflow-действиями
    (``transition_document_zone``), решение владельца 27.11.2026.
    """
    if not check_write_permission(user, document.section):
        raise PermissionDenied("Нет прав на перемещение документа")
    if document.is_deleted:
        raise ValueError("Нельзя перемещать документ из корзины")

    # Права на изменение размещения определяются текущим этапом.
    # Это не переход этапа: состояние документа остаётся неизменным.
    if not check_zone_permission(
        user, document.folder, document.section,
        zone=_effective_zone(document),
    ):
        raise PermissionDenied(
            "Нет прав на перемещение документа с текущего этапа "
            "жизненного цикла"
        )

    if folder is not None:
        # Системные папки этапов принадлежат workflow: DnD не должен
        # подменять явный переход этапа перемещением.
        if _is_canonical_zone_folder(folder):
            raise PermissionDenied(
                "Системная папка этапа жизненного цикла — смена этапа "
                "выполняется только workflow-действием"
            )
        if folder.project_id != document.project_id:
            raise ValueError("Папка относится к другому проекту")
        if folder.is_deleted:
            raise ValueError("Нельзя переместить документ в удалённую папку")
        if folder.section_id is None:
            raise ValueError("Папка относится к другому разделу")

        section_change = folder.section_id != document.section_id

        current_mark_id = get_folder_mark_id(document.folder)
        target_mark_id = get_folder_mark_id(folder)
        mark_change = bool(
            current_mark_id
            and target_mark_id
            and current_mark_id != target_mark_id
        )

        if (section_change or mark_change) and not allow_section_change:
            raise ValueError(
                "Смена раздела через обычное перемещение запрещена"
            )

        if section_change and not check_write_permission(user, folder.section):
            profile = getattr(user, 'userprofile', None)
            if profile is not None and profile.role in (
                'developer',
                'contractor',
            ):
                raise PermissionDenied(
                    "У вас нет прав на перемещение в этот раздел"
                )
            raise PermissionDenied(
                "Недостаточно прав для перемещения между разделами"
            )

        target_section = folder.section or document.section
        # Проверка прав на запись в целевую папку
        if not check_zone_permission(user, folder, target_section):
            zone_name = folder.get_zone_display()
            raise PermissionDenied(
                f"Нет прав на запись в этап жизненного цикла «{zone_name}»"
            )

    document.folder = folder
    update_fields = ['folder', 'updated_at']
    if (
        folder is not None
        and folder.section_id is not None
        and folder.section_id != document.section_id
    ):
        document.section = folder.section
        update_fields.append('section')

    document._from_service = True
    document.save(update_fields=update_fields)
    return document


def move_documents(user: User, documents, folder: Folder | None) -> list[Document]:
    """Перемещает несколько документов, проверяя права для каждого."""
    with transaction.atomic():
        return [move_document(user, document, folder) for document in documents]


def move_document_to_section(user: User, document: Document, section: Section) -> Document:
    """Перемещает документ в корень другого раздела проекта.

    Меняет только размещение (``section``/``folder``); этап жизненного
    цикла не меняется (решение владельца 27.11.2026).
    """
    if document.is_deleted:
        raise ValueError("Нельзя перемещать документ из корзины")
    if section.project_id != document.project_id:
        raise ValueError("Раздел относится к другому проекту")
    if not check_write_permission(user, document.section):
        raise PermissionDenied("Нет прав на перемещение документа")
    if not check_write_permission(user, section):
        raise PermissionDenied("Нет прав на запись в целевой раздел")
    if not check_zone_permission(
        user, document.folder, document.section,
        zone=_effective_zone(document),
    ):
        raise PermissionDenied(
            "Нет прав на перемещение документа с текущего этапа "
            "жизненного цикла"
        )

    document.section = section
    document.folder = None
    document._from_service = True
    document.save(update_fields=['section', 'folder', 'updated_at'])
    return document


def _create_changeset_release(version, user, affected_sheets=''):
    """Создаёт запись журнала «выпуск версии» (SPEC 2.0, волна 0, п. 8).

    Единая точка контракта: состав изменений и причина читаются с самой
    версии, в запись не дублируются. ``affected_sheets`` — свободный
    текст, необязателен.
    """
    return ChangeSetEntry.objects.create(
        version=version,
        entry_type='version_release',
        affected_sheets=(affected_sheets or '').strip(),
        created_by=user,
    )


def _create_changeset_approval(document: Document, user: User):
    """Создаёт запись об одобрении (SPEC 2.0, волна 0, п. 7).

    «Замечаний нет, принято» — полноправная запись журнала: кто одобрил,
    итог A/B, при B — перечень открытых неблокирующих замечаний.
    Вызывается в фактической точке перехода в
    approved (``_apply_state``) и при «рождении» документа сразу в
    утверждённом состоянии (``upload_document``).
    """
    version = document.current_version
    if version is None:
        logger.warning(
            'Одобрение документа %s без текущей версии: запись журнала '
            'не создана', document.pk,
        )
        return None

    outcome = approval_outcome(document)
    lines = [
        'Одобрил: {}'.format(
            (user.get_full_name() or user.username) if user else '—'
        ),
        f'Итог: {outcome}',
    ]
    if document.outcome_override:
        lines.append(
            'Переопределение ГИПа: {}'.format(document.outcome_override_text)
        )
    if outcome == 'B':
        open_issues = list(
            document.issues.filter(status__in=ACTIVE_ISSUE_STATUSES)
            .order_by('pk')
        )
        if open_issues:
            lines.append('Открытые неблокирующие замечания:')
            for issue in open_issues:
                marker = ''
                if (
                    issue.is_blocking
                    and issue.status in ACTIVE_ISSUE_STATUSES
                ):
                    marker = ' [блокирующее, переопределено]'
                lines.append(
                    '- #{} {}: {} ({}){}'.format(
                        issue.pk,
                        issue.document.code,
                        (issue.description or '').strip()[:160],
                        issue.status,
                        marker,
                    )
                )

    return ChangeSetEntry.objects.create(
        version=version,
        entry_type='approval',
        text='\n'.join(lines),
        created_by=user,
    )
