"""Проверки прав записи и чтения, читаемые документы.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from storage.domain.models import Document, Folder, Project, Section, User

from storage.domain.services.access import (
    _allowed_section_ids,
    _check_company_access,
    _is_project_gip,
    get_accessible_documents,
)


def _assigned_section_ids(user: User, project: Project) -> frozenset[int]:
    """Разделы проекта, на которые пользователь назначен руководителем группы.

    Назначение живёт в ``waves.SectionAssignment`` (проект × раздел) и
    даёт права только в рамках этого раздела. Импорт приложения waves —
    локальный: storage не должен грузить контур циклов при импорте
    домена (порядок загрузки приложений). Набор кэшируется на инстансе
    пользователя на время запроса; сервисы назначения сбрасывают кэш.
    """
    cache = getattr(user, '_sod_assigned_sections_cache', None)
    if cache is None:
        cache = {}
        user._sod_assigned_sections_cache = cache
    key = project.pk
    if key not in cache:
        from storage.domain.models import SectionAssignment

        cache[key] = frozenset(
            SectionAssignment.objects.filter(
                project=project, user=user,
            ).values_list('section_id', flat=True)
        )
    return cache[key]


def check_write_permission(user: User, section: Section) -> bool:
    """Проверка права на запись в раздел.

    - admin — всегда может писать в своей компании.
    - gip — может писать только в свои проекты (через Project.gip или ProjectMembership).
    - group_leader — только разделы, на которые назначен руководителем
      группы (SectionAssignment проекта); назначение даёт права лишь в
      рамках пары (проект × раздел).
    - developer — может писать только в разрешенные разделы (allowed_sections).
    - contractor — может писать только в выданные разделы (allowed_sections).
    - checker, normocontrol, customer, viewer — только чтение.

    Любая запись ограничена компанией пользователя.
    """
    if user.is_superuser:
        return True

    profile = getattr(user, 'userprofile', None)
    if profile is None:
        # Профиля нет — отказ
        return False

    if not _check_company_access(user, section.project.company_id):
        return False

    role = profile.role

    if role == 'admin':
        return True

    if role == 'gip':
        return _is_project_gip(user, section.project)

    if role == 'group_leader':
        return section.pk in _assigned_section_ids(user, section.project)

    if role in ('developer', 'contractor'):
        return section.pk in _allowed_section_ids(user, profile)

    # checker, normocontrol, customer, viewer и прочие — не могут писать
    return False


def check_zone_permission(
    user: User,
    folder: Folder | None,
    section: Section | None = None,
    zone: str | None = None,
) -> bool:
    """Проверка прав записи с учётом зоны папки или виртуальной зоны.

    Правила зон:
    - WIP: разработчики, смежники, ГИП, админ (через check_write_permission).
    - SHARED: только ГИП и админ.
    - PUBLISHED: только админ.
    - ARCHIVE: никто не может писать (только чтение).
    - folder=None и zone=None: стандартные правила check_write_permission.
    """
    project = (
        folder.project
        if folder is not None
        else (section.project if section is not None else None)
    )
    actual_zone = zone or (folder.zone if folder is not None else None)
    if actual_zone is None:
        # Нет зоны — стандартная проверка по секции
        if section is not None:
            return check_write_permission(user, section)
        return True

    if user.is_superuser:
        return True

    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return False

    # ARCHIVE — админ может перемещать документы (архивировать)
    # Но загрузка новых версий в документ из ARCHIVE блокируется отдельно в upload_document
    if actual_zone == 'ARCHIVE':
        return profile.role == 'admin'

    # PUBLISHED — только админ компании
    if actual_zone == 'PUBLISHED':
        return profile.role == 'admin'

    # SHARED — только ГИП проекта и админ
    if actual_zone == 'SHARED':
        if profile.role == 'admin':
            return True
        if profile.role == 'gip' and project is not None:
            return _is_project_gip(user, project)
        return False

    # WIP — стандартные правила записи
    if profile.role in ('viewer', 'checker', 'normocontrol', 'customer'):
        return False
    if profile.role == 'admin':
        return True
    if profile.role == 'gip':
        if project is None:
            return False
        return _is_project_gip(user, project)
    if profile.role == 'group_leader':
        # Руководитель группы пишет в WIP только назначенных ему разделов.
        if project is None or section is None:
            return False
        return section.pk in _assigned_section_ids(user, project)
    if profile.role in ('developer', 'contractor'):
        # Разработчик и смежник пишут в WIP только в выданные разделы
        if section is not None:
            return section.pk in _allowed_section_ids(user, profile)
        return True

    return False


def check_read_permission(user: User, document: Document) -> bool:
    """Проверка права на чтение документа.

    - admin и gip (в своих проектах) читают всё.
    - developer читает всё в своих проектах.
    - checker, normocontrol, customer, viewer читают всё в своей компании.
    - contractor читает только если раздел документа в allowed_sections.
    - pdo (ПДО) читает карточки документов, созданных из писем ЕГО
      компании (В6, аудит/открытый вопрос P-3): связь EmailDocumentLink →
      IncomingEmail → account.company. Редактирование pdo по-прежнему
      запрещено (check_write_permission роль pdo не разрешает).
    """
    if user.is_superuser:
        return True

    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return False

    if not _check_company_access(user, document.project.company_id):
        return False

    role = profile.role
    project = document.project

    if role == 'admin':
        return True

    if role == 'gip':
        return _is_project_gip(user, project)

    if role == 'developer':
        return project.memberships.filter(
            user=user, role_in_project__in=('gip', 'developer')
        ).exists()

    if role == 'group_leader':
        # Руководитель группы читает в проектах, где он участник; границы
        # записи задаёт назначение на раздел (check_write_permission).
        return project.memberships.filter(user=user).exists()

    if role in ('checker', 'normocontrol', 'customer', 'viewer', 'manager'):
        return True

    if role == 'pdo':
        # В6: только карточки документов, созданных из писем его компании.
        # Локальный импорт — приложение mail не должно грузиться при
        # импорте storage.domain.services (порядок загрузки приложений).
        from mail.domain.models import EmailDocumentLink

        if profile.company_id is None:
            return False
        return EmailDocumentLink.objects.filter(
            document=document,
            incoming_email__company_id=profile.company_id,
        ).exists()

    if role == 'contractor':
        # contractor читает только разрешенные разделы
        return document.section.pk in _allowed_section_ids(user, profile)

    return False


def get_readable_documents(user: User, project: Project | None = None):
    """Документы, прошедшие реальную проверку чтения (с учётом членства).

    Спринт 3 (P2): раньше каждый документ прогонялся через
    check_read_permission — по запросу к базе на каждый чек (N+1 на
    реестре, Excel-экспорте и палитре). Правила те же, но переведены
    на ролевые SQL-фильтры: одна компания уже отсечена
    get_accessible_documents, дальше — не более одного запроса на роль:

    - admin / checker / normocontrol / customer / viewer — читают всё
      в своей компании (get_accessible_documents уже ограничил);
    - gip — свой проект или членство role_in_project='gip';
    - developer — членство role_in_project in (gip, developer);
    - contractor — get_accessible_documents уже ограничил разделами
      allowed_sections, что и есть правило чтения contractor'а;
    - pdo — только документы, созданные из писем его компании (В6):
      тот же предикат, что в check_read_permission (SQL-фильтр по
      EmailDocumentLink, без запроса на документ).

    Расхождение с check_read_permission покрывает тест сервиса
    (issues/tests::RightsServiceTests) — при изменении правил проверять
    обе функции синхронно.
    """
    qs = get_accessible_documents(user)
    if project is not None:
        qs = qs.filter(project=project)
    qs = qs.select_related('project', 'section')

    if user.is_superuser:
        return qs

    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return Document.objects.none()

    role = profile.role
    if role == 'admin':
        return qs
    if role in ('checker', 'normocontrol', 'customer', 'viewer', 'manager'):
        return qs
    if role == 'gip':
        return qs.filter(
            project__memberships__user=user,
            project__memberships__role_in_project='gip',
        ).distinct()
    if role == 'developer':
        return qs.filter(
            project__memberships__user=user,
            project__memberships__role_in_project__in=('gip', 'developer'),
        ).distinct()
    if role == 'group_leader':
        # Чтение — проекты, где пользователь участник (границы записи —
        # назначение на раздел, check_write_permission).
        return qs.filter(project__memberships__user=user).distinct()
    if role == 'contractor':
        return qs
    if role == 'pdo':
        # В6: документы, созданные из писем компании пользователя.
        from mail.domain.models import EmailDocumentLink

        return qs.filter(
            pk__in=EmailDocumentLink.objects.filter(
                incoming_email__company_id=profile.company_id,
            ).values('document_id'),
        )
    return Document.objects.none()
