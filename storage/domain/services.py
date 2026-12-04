import base64
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import io
import logging
import re

from django.conf import settings
import uuid

from django.contrib.contenttypes.models import ContentType
from PIL import Image, UnidentifiedImageError

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.validators import validate_email
from django.db.models import (
    Count,
    Exists,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
)
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

from storage.adapters.rvi_print import build_change_permission_pdf
from storage.domain.models import (
    CHANGE_PERMISSION_REASON_CHOICES,
    ChangePermission,
    ChangePermissionDocument,
    ChangePermissionOriginal,
    ChangePermissionOriginalRegistry,
    ChangePermissionRegistry,
    ChangePermissionStatusLog,
    ChangeSetEntry,
    Company,
    DesignTask,
    DesignTaskAttachment,
    DesignTaskChecklistItem,
    Customer,
    DesignTaskStatusLog,
    Document,
    DocumentCopyIssue,
    DocumentVersion,
    DocumentView,
    Feedback,
    Folder,
    MailRule,
    Project,
    ProjectMembership,
    RfiTask,
    RfiStatusLog,
    Section,
    Specification,
    TaskTemplate,
    User,
    UserProfile,
    VERSION_REASON_CHOICES_UI,
    VERSION_REASON_INITIAL,
    VorItem,
)
from issues.models import Issue, IssueComment, Notification
from issues.notify import (
    create_notification,
    notify_issue_assigned,
    notify_issue_commented,
    notify_issue_discussion_opened,
    notify_issue_status_changed,
)
from issues.services import (
    ACTIVE_ISSUE_STATUSES,
    APPROVAL_BLOCKED_MESSAGE,
    approval_outcome,
    blocking_issues_for_document,
)
from storage.domain.design_colors import ISSUE_STATUS_RGB as PDF_ISSUE_COLORS
from storage.domain.project_templates import (
    PRESETS,
    IRD_FOLDERS,
    PD_SECTIONS,
    PROJECT_TEMPLATES,
    RD_SECTIONS,
    ROOT_SUPERFOLDERS,
    ROOT_SUPERFOLDER_NAMES,
)
from storage.domain.tasks_matrix import (
    CELL_CANCELLED_STATUSES,
    CELL_DONE_STATUSES,
    CELL_IN_PROGRESS_STATUSES,
    CELL_OVERDUE_STATUSES,
    CELL_REVIEW_STATUSES,
    CELL_REWORK_STATUSES,
    CELL_WAITING_INFO_STATUSES,
    COUNTER_KEYS,
    compute_cell_status,
)


DOCUMENT_VIEW_COLUMNS = (
    'code', 'section', 'folder', 'name', 'doc_type', 'zone', 'suitability',
    'internal_status', 'issues', 'version', 'date', 'author',
)
# Колонка «Результат проверки» удалена вместе с полем review_result (Спека 2.3).
# Сохранённые виды с этим ключом продолжают открываться — ключ ведёт на
# живую колонку «Статус документа».
LEGACY_VIEW_COLUMN_ALIASES = {'review_result': 'suitability'}
DOCUMENT_VIEW_FILTERS = (
    'section', 'doc_type', 'status', 'suitability_code', 'internal_status',
    'code', 'name',
)
DOCUMENT_VIEW_SORT_FIELDS = ('code', 'name', 'date', 'version')
DOCUMENT_VIEW_MIN_WIDTH = 50
DOCUMENT_VIEW_MAX_WIDTH = 800

ZONE_STATUS_MAP = {
    'WIP': 'draft',
    'SHARED': 'in_review',
    'PUBLISHED': 'approved',
    'ARCHIVE': 'archived',
}

ZONE_STATUS_MAP = {
    'WIP': 'draft',
    'SHARED': 'in_review',
    'PUBLISHED': 'approved',
    'ARCHIVE': 'archived',
}

# Спека 3.4: живое вычисление suitability_code(document) заменило карту зон.
# Оставлено только ARCHIVE→'A' (потребители :3390–3395, :3490–3495 живы).
ZONE_SUITABILITY_MAP = {
    'ARCHIVE': 'A',
}

# Спринт 5: валидация загружаемых файлов — белый список расширений и лимит размера.
# Подобран для СЭД: чертежи/CAD, документы Office, изображения, архивы, письма.
ALLOWED_UPLOAD_EXTENSIONS = frozenset({
    'pdf', 'dwg', 'dxf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
    'png', 'jpg', 'jpeg', 'tif', 'tiff', 'zip', 'rar', '7z',
    'rvt', 'rfa', 'ifc', 'nwd', 'nwc', 'txt', 'csv', 'msg', 'eml',
})
MAX_UPLOAD_SIZE = 100 * 1024 * 1024  # 100 МБ — согласовано с nginx client_max_body_size


def _suitability_for_zone(folder: Folder | None) -> str | None:
    if not _is_canonical_zone_folder(folder):
        return None
    return ZONE_SUITABILITY_MAP.get(folder.zone)


def _states_matching(
    status: str | None = None,
    suitability: str | None = None,
    internal_status: str | None = None,
) -> list[str]:
    """Состояния, у которых совпадают заданные прежние признаки."""
    result = []
    for state, (st, suit, internal, _zone) in Document.STATE_PROJECTION.items():
        if status is not None and st != status:
            continue
        if suitability is not None and suit != suitability:
            continue
        if internal_status is not None and (
            state.startswith('wip_') and internal != internal_status
        ):
            continue
        if internal_status is not None and not state.startswith('wip_'):
            continue
        result.append(state)
    return result


def _initial_state_for_folder(folder: Folder | None) -> str:
    """Состояние нового документа по зоне его папки (канонической)."""
    zone = folder.zone if folder is not None else 'WIP'
    return {
        'WIP': Document.STATE_WIP_DRAFT,
        'SHARED': Document.STATE_SHARED,
        'PUBLISHED': Document.STATE_APPROVED,
        'ARCHIVE': Document.STATE_ARCHIVED,
    }.get(zone, Document.STATE_WIP_DRAFT)


def _is_canonical_zone_folder(folder: Folder | None) -> bool:
    """Проверяет, является ли папка системной папкой зоны проекта."""
    if folder is None:
        return False
    return bool(
        folder.is_system_zone
        and folder.parent_id is None
        and folder.section_id is None
        and folder.zone in dict(Folder.ZONE_CHOICES)
    )


def _document_row(document: Document) -> dict:
    """Единый формат строки документа для ведомости и видов таблицы."""
    version = document.current_version
    author = ''
    if version is not None:
        author = version.uploaded_by.get_full_name() or version.uploaded_by.username

    zone_code = ''
    zone_name = ''
    if document.folder:
        zone_code = document.folder.zone
        zone_name = document.folder.get_zone_display()

    return {
        'id': document.pk,
        'code': document.code,
        'name': document.name,
        'doc_type': document.get_doc_type_display(),
        'doc_type_code': document.doc_type,
        'status': document.get_status_display(),
        'status_code': document.status,
        'zone_code': zone_code,
        'zone_name': zone_name,
        'version': version.version_number if version else '-',
        'version_id': document.current_version_id,
        'date': version.uploaded_at if version else '',
        'author': author,
        'section_id': document.section_id,
    }


def get_user_company(user: User) -> Company | None:
    """Возвращает компанию пользователя из профиля."""
    profile = getattr(user, 'userprofile', None)
    return profile.company if profile is not None else None


def get_my_company(user: User) -> Company | None:
    """Компания текущего пользователя для UI (хедер, Панель управления).

    Алиас get_user_company: пользователь может быть без профиля или без
    компании — вернётся None, UI покажет блок «Моя компания».
    """
    return get_user_company(user)


def attach_user_to_company(
    user: User,
    company: Company,
    role: str = 'admin',
    actor: User | None = None,
) -> UserProfile:
    """Создаёт/обновляет UserProfile и привязывает пользователя к компании.

    Права (actor): только superuser или администратор ЭТОЙ компании.
    По умолчанию actor = user — самопривязка в Панели управления.
    Роль должна быть из UserProfile.ROLE_CHOICES.
    """
    if company is None:
        raise ValueError('Компания не указана')
    if role not in dict(UserProfile.ROLE_CHOICES):
        raise ValueError('Неизвестная роль пользователя')

    actor = actor if actor is not None else user
    _clear_profile_cache(actor)
    actor_profile = getattr(actor, 'userprofile', None)
    allowed = actor.is_superuser or (
        actor_profile is not None
        and actor_profile.role == 'admin'
        and actor_profile.company_id == company.pk
    )
    if not allowed:
        raise PermissionDenied(
            'Привязывать к компании может только администратор компании '
            'или superuser'
        )

    with transaction.atomic():
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.company = company
        profile.role = role
        profile.save()
    _clear_profile_cache(user)
    return profile


def _clear_profile_cache(user: User) -> None:
    """Сбрасывает кэш обратной связи user.userprofile.

    Любой запрос ``UserProfile.objects.filter(user=...)`` через механизм
    known_related_objects кэширует профиль на инстансе пользователя.
    После update_or_create/save кэш устаревает, и проверки ролей
    (_is_company_admin, get_user_company, can_transition) начинают видеть
    прежние значения роли/компании — например, обновлённый в Панели
    управления админ ещё воспринимался как viewer до конца запроса.

    Вместе с профилем сбрасываются производные кэши доступа на инстансе
    пользователя: компания (_sod_company_cache), проверенные проекты
    (_sod_project_access_cache) и набор разрешённых разделов
    (_sod_allowed_sections_cache). Все они живут не дольше запроса, но при
    смене компании/роли в пределах одного запроса обязаны быть свежими.
    """
    cache = getattr(getattr(user, '_state', None), 'fields_cache', None)
    if cache is not None:
        cache.pop('userprofile', None)
    for attribute in (
        '_sod_company_cache',
        '_sod_project_access_cache',
        '_sod_allowed_sections_cache',
    ):
        if hasattr(user, attribute):
            delattr(user, attribute)


def _allowed_section_ids(user: User, profile) -> frozenset[int]:
    """Набор ID разделов из ``allowed_sections`` на время запроса.

    Developer/contractor проверяются по членству в наборе на каждое
    перемещение и каждую строку реестра; повторные ``.all()`` возвращают
    тот же набор, поэтому он вычисляется один раз на инстансе
    пользователя. Кэш сбрасывается в ``_clear_profile_cache`` при смене
    роли/компании, поэтому устаревший набор не переиспользуется.
    """
    cached = getattr(user, '_sod_allowed_sections_cache', None)
    if cached is None or cached[0] != profile.pk:
        cached = (
            profile.pk,
            frozenset(
                profile.allowed_sections.values_list('pk', flat=True)
            ),
        )
        user._sod_allowed_sections_cache = cached
    return cached[1]


def _check_company_access(user: User, company_id: int) -> bool:
    """Проверяет, что пользователь принадлежит компании (superuser — вне ограничений)."""
    if user.is_superuser:
        return True
    # Спринт 8: кэш на время жизни инстанса пользователя (один запрос).
    # Без него каждая строка реестра × каждое действие дёргало БД
    # (get_user_company = 2 запроса) — на 25 строках ~140 запросов.
    if not hasattr(user, '_sod_company_cache'):
        user._sod_company_cache = get_user_company(user)
    company = user._sod_company_cache
    return company is not None and company.pk == company_id


def get_accessible_projects(user: User):
    """Проекты компании пользователя (superuser видит всё, кроме удалённых)."""
    queryset = Project.objects.filter(is_deleted=False)
    if user.is_superuser:
        return queryset
    company = get_user_company(user)
    if company is None:
        return queryset.none()
    return queryset.filter(company=company)


def get_deleted_projects(user: User):
    """Проекты компании в корзине (только для просмотра/восстановления)."""
    queryset = Project.objects.filter(is_deleted=True)
    if user.is_superuser:
        return queryset
    company = get_user_company(user)
    if company is None:
        return queryset.none()
    return queryset.filter(company=company)


def get_accessible_documents(user: User):
    """Документы, доступные пользователю с учётом компании и роли.

    Contractor видит только разделы из allowed_sections. Остальные роли
    ограничены компанией; superuser видит всё.
    """
    queryset = Document.objects.filter(is_deleted=False)
    if user.is_superuser:
        return queryset
    company = get_user_company(user)
    if company is None:
        return queryset.none()
    queryset = queryset.filter(project__company=company)

    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'contractor':
        queryset = queryset.filter(section__in=profile.allowed_sections.all())

    return queryset


def get_accessible_sections(user: User, project: Project):
    """Разделы проекта, доступные пользователю с учётом компании и роли."""
    queryset = Section.objects.filter(
        project=project,
        project__in=get_accessible_projects(user),
    )

    if not user.is_superuser:
        profile = getattr(user, 'userprofile', None)
        if profile is not None and profile.role == 'contractor':
            queryset = queryset.filter(pk__in=profile.allowed_sections.values('pk'))

    return queryset.order_by('order', 'code')


def normalize_document_view_config(config: dict) -> dict:
    """Проверяет и нормализует настройки вида таблицы документов."""
    if not isinstance(config, dict):
        raise ValueError("Настройки вида должны быть словарём")

    unknown_keys = set(config) - {'columns', 'filters', 'sort', 'widths'}
    if unknown_keys:
        raise ValueError(f"Неизвестные ключи настроек: {', '.join(sorted(unknown_keys))}")

    raw_columns = config.get('columns')
    if raw_columns is None:
        columns = list(DOCUMENT_VIEW_COLUMNS)
    else:
        if isinstance(raw_columns, str):
            raw_columns = [raw_columns]
        if not isinstance(raw_columns, (list, tuple)):
            raise ValueError("Столбцы должны быть списком")

        columns = []
        for column in raw_columns:
            key = str(column).strip()
            key = LEGACY_VIEW_COLUMN_ALIASES.get(key, key)
            if key not in DOCUMENT_VIEW_COLUMNS:
                raise ValueError(f"Неизвестный столбец: {key}")
            if key not in columns:
                columns.append(key)

        if not columns:
            raise ValueError("Нужно выбрать хотя бы один столбец")

    raw_filters = config.get('filters') or {}
    if not isinstance(raw_filters, dict):
        raise ValueError("Фильтры должны быть словарём")

    filters = {}
    for key, value in raw_filters.items():
        if key not in DOCUMENT_VIEW_FILTERS:
            raise ValueError(f"Неизвестный фильтр: {key}")
        if value in (None, '', []):
            continue

        if key == 'section':
            try:
                filters['section'] = int(value)
            except (TypeError, ValueError):
                raise ValueError("Неверный идентификатор раздела")
        elif key == 'doc_type':
            if not isinstance(value, str) or value not in dict(Document.DOC_TYPE_CHOICES):
                raise ValueError("Неверный тип документа")
            filters[key] = value
        elif key == 'status':
            if not isinstance(value, str) or value not in dict(Document.STATUS_CHOICES):
                raise ValueError("Неверный статус документа")
            filters[key] = value
        else:
            if not isinstance(value, str):
                raise ValueError(f"Неверное значение фильтра: {key}")
            value = value.strip()
            if value:
                filters[key] = value

    raw_sort = config.get('sort')
    if raw_sort in (None, ''):
        sort = []
    elif isinstance(raw_sort, str):
        sort = [raw_sort]
    elif isinstance(raw_sort, (list, tuple)):
        sort = list(raw_sort)
    else:
        raise ValueError("Сортировка должна быть списком")

    normalized_sort = []
    for item in sort:
        field = str(item).strip()
        if not field:
            continue
        if field.lstrip('-') not in DOCUMENT_VIEW_SORT_FIELDS:
            raise ValueError(f"Неизвестное поле сортировки: {field}")
        if field not in normalized_sort:
            normalized_sort.append(field)

    raw_widths = config.get('widths')
    if raw_widths is None:
        raw_widths = {}
    if not isinstance(raw_widths, dict):
        raise ValueError("Ширины столбцов должны быть словарём")

    widths = {}
    for key, value in raw_widths.items():
        key = LEGACY_VIEW_COLUMN_ALIASES.get(key, key)
        if key not in DOCUMENT_VIEW_COLUMNS:
            raise ValueError(f"Неизвестный столбец ширины: {key}")
        if isinstance(value, bool):
            raise ValueError("Ширина столбца должна быть целым числом")
        try:
            width = int(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Ширина столбца должна быть целым числом")
        if isinstance(value, float) and value != width:
            raise ValueError("Ширина столбца должна быть целым числом")
        if width < DOCUMENT_VIEW_MIN_WIDTH or width > DOCUMENT_VIEW_MAX_WIDTH:
            raise ValueError(
                "Ширина столбца должна быть от "
                f"{DOCUMENT_VIEW_MIN_WIDTH} до {DOCUMENT_VIEW_MAX_WIDTH} px"
            )
        widths[key] = width

    return {
        'columns': columns,
        'filters': filters,
        'sort': normalized_sort,
        'widths': widths,
    }


def _ensure_project_access(user: User, project: Project) -> None:
    """Проверяет доступ к проекту без повторных EXISTS в одном запросе.

    Реестр вызывает сервисы дерева, документов и зон по отдельности;
    каждый сервис исторически проверял доступ самостоятельно — на одну
    страницу уходило до восьми одинаковых ``SELECT 1 FROM project``.
    Результат кэшируется на инстансе пользователя (как уже сделанный
    кэш компании в ``_check_company_access``). Ключ включает компанию:
    при смене компании в том же запросе ``_clear_profile_cache``
    сбрасывает кэш, поэтому устаревшее разрешение не переиспользуется.
    """
    if user.is_superuser:
        company_key = None
    else:
        profile = getattr(user, 'userprofile', None)
        company_key = profile.company_id if profile is not None else None
    key = (project.pk, company_key)
    cache = getattr(user, '_sod_project_access_cache', None)
    if cache is None:
        cache = {}
        user._sod_project_access_cache = cache
    if key not in cache:
        cache[key] = get_accessible_projects(user).filter(
            pk=project.pk,
        ).exists()
    if not cache[key]:
        raise PermissionDenied("Нет доступа к проекту")


def can_manage_project_participants(user: User, project: Project) -> bool:
    """Может ли пользователь просматривать и менять участников проекта."""
    if user.is_superuser:
        return True

    profile = getattr(user, 'userprofile', None)
    if profile is None or not _check_company_access(user, project.company_id):
        return False

    # Contractor — только чтение, даже если он ошибочно назначен ГИПом.
    if profile.role == 'contractor':
        return False

    if profile.role == 'admin':
        return True

    return _is_project_gip(user, project)


def list_project_participants(actor: User, project: Project):
    """Участники проекта для карточки. Доступно только ГИПу или админу."""
    if not can_manage_project_participants(actor, project):
        raise PermissionDenied("Нет прав на просмотр участников проекта")

    return project.memberships.select_related('user').order_by(
        'role_in_project',
        'user__username',
    )


def get_project_membership(actor: User, project: Project, membership_id):
    """Участник проекта по идентификатору с проверкой прав."""
    if not can_manage_project_participants(actor, project):
        raise PermissionDenied("Нет прав на изменение участников проекта")

    try:
        return project.memberships.select_related('user').get(pk=membership_id)
    except (ProjectMembership.DoesNotExist, TypeError, ValueError):
        return None


def save_document_view(
    user: User,
    project: Project,
    name: str,
    config: dict,
    is_shared: bool = False,
) -> DocumentView:
    """Сохраняет личный или общий вид таблицы документов.

    Повторное сохранение вида с тем же именем обновляет его настройки.
    Общие виды может создавать только ГИП проекта или администратор.
    """
    _ensure_project_access(user, project)

    name = (name or '').strip()
    if not name:
        raise ValueError("Укажите название вида")
    if len(name) > 100:
        raise ValueError("Название вида не должно превышать 100 символов")

    if is_shared and not can_manage_project_participants(user, project):
        raise PermissionDenied("Только ГИП или администратор может создавать общие виды")

    normalized_config = normalize_document_view_config(config)
    owner = None if is_shared else user

    with transaction.atomic():
        view, created = DocumentView.objects.get_or_create(
            project=project,
            user=owner,
            name=name,
            defaults={
                'config': normalized_config,
                'is_shared': bool(is_shared),
            },
        )
        if not created:
            view.config = normalized_config
            view.is_shared = bool(is_shared)
            view.save(update_fields=['config', 'is_shared'])

    return view


def list_document_views(user: User, project: Project) -> list[DocumentView]:
    """Личные виды пользователя и общие виды проекта."""
    _ensure_project_access(user, project)

    return list(
        DocumentView.objects.filter(project=project)
        .filter(Q(user=user) | Q(is_shared=True))
        .order_by('-is_shared', 'name')
    )


def get_document_view(user: User, project: Project, view_id) -> DocumentView | None:
    """Возвращает доступный пользователю вид по идентификатору."""
    _ensure_project_access(user, project)

    try:
        view_id = int(view_id)
    except (TypeError, ValueError):
        return None

    return (
        DocumentView.objects.filter(project=project, pk=view_id)
        .filter(Q(user=user) | Q(is_shared=True))
        .first()
    )


def get_sections_with_counts(user: User, project: Project):
    """Разделы проекта с количеством документов в каждом."""
    return get_accessible_sections(user, project).exclude(
        code='COMMON'
    ).annotate(
        document_count=Count(
            'documents',
            filter=Q(documents__is_deleted=False),
            distinct=True,
        ),
    )


def get_project_documents_queryset(
    user: User,
    project: Project,
    config: dict | None = None,
    folder: Folder | None = None,
    zone: str | None = None,
) -> QuerySet:
    """Возвращает queryset документов проекта с учётом сохранённого вида.

    ``folder`` ограничивает выборку документами конкретной папки: навигация
    по дереву папок не должна подмешивать документы соседних папок.
    ``zone`` — сегмент-контрол зон ISO 19650 (Волна 3).
    """
    _ensure_project_access(user, project)

    normalized_config = normalize_document_view_config(config or {})
    queryset = get_accessible_documents(user).filter(project=project)

    if zone in dict(Folder.ZONE_CHOICES):
        queryset = queryset.filter(_zone_filter_q(zone))

    if folder is not None:
        if folder.project_id != project.pk:
            raise ValueError("Папка относится к другому проекту")
        if folder.is_deleted:
            raise ValueError("Папка находится в корзине")
        queryset = queryset.filter(folder=folder)

    filters = normalized_config['filters']
    if 'section' in filters:
        queryset = queryset.filter(section_id=filters['section'])
    if 'doc_type' in filters:
        queryset = queryset.filter(doc_type=filters['doc_type'])
    if 'status' in filters:
        queryset = queryset.filter(state__in=_states_matching(status=filters['status']))
    if 'suitability_code' in filters:
        queryset = queryset.filter(
            state__in=_states_matching(
                suitability=filters['suitability_code']
            )
        )
    if 'internal_status' in filters:
        queryset = queryset.filter(
            state__in=_states_matching(internal_status=filters['internal_status'])
        )
    if 'code' in filters:
        queryset = queryset.filter(code__icontains=filters['code'])
    if 'name' in filters:
        queryset = queryset.filter(name__icontains=filters['name'])

    sort_mapping = {
        'code': 'code',
        'name': 'name',
        'date': 'current_version__uploaded_at',
        'version': 'current_version__version_number',
    }
    ordering = []
    for field in normalized_config['sort']:
        prefix = '-' if field.startswith('-') else ''
        ordering.append(f"{prefix}{sort_mapping[field.lstrip('-')]}")
    if not ordering:
        ordering = ['section__order', 'code']

    queryset = queryset.annotate(
        # «Открытые» для реестра/бейджа включают DISCUSSION; блокирующими
        # для итога C считаются активные замечания с флагом — DISCUSSION
        # наравне с NEW/IN_PROGRESS/REJECTED (SPEC 2.0 ред. 3).
        open_issues_count=Count(
            'issues',
            filter=Q(issues__status__in=ACTIVE_ISSUE_STATUSES),
            distinct=True,
        ),
        blocking_issues_count=Count(
            'issues',
            filter=Q(
                issues__status__in=ACTIVE_ISSUE_STATUSES,
                issues__is_blocking=True,
            ),
            distinct=True,
        ),
        issues_total=Count('issues', distinct=True),
        issues_closed=Count(
            'issues',
            filter=Q(issues__status__in=('CLOSED', 'CANCELLED')),
            distinct=True,
        ),
        # W7 (вердиктная система): сигнал «рассматривался ли» для расчёта
        # suitability_code(). Без аннотаций каждая строка реестра даёт
        # два EXISTS (журнал одобрения + замечания) — N+1 на число
        # документов; см. outcomes._was_considered.
        has_approval_entry=Exists(
            ChangeSetEntry.objects.filter(
                version__document=OuterRef('pk'),
                entry_type__in=('approval', 'result_override'),
            )
        ),
        has_active_issue=Exists(
            Issue.objects.filter(
                document=OuterRef('pk'),
            ).exclude(status='CANCELLED')
        ),
    )

    return queryset.select_related(
        'section',
        'section__project',
        'project',
        'folder',
        'folder__parent',
        'folder__parent__parent',
        'folder__parent__parent__parent',
        'folder__parent__parent__parent__parent',
        'folder__parent__parent__parent__parent__parent',
        'folder__section',
        'folder__section__project',
        'current_version',
        'current_version__uploaded_by',
        'created_by',
    ).prefetch_related(
        # Права строки реестра (ГИП) проверяются по составу проекта:
        # _is_project_gip читает project.memberships. Без префетча это
        # запрос на каждую строку и на каждое действие документа.
        'project__memberships',
    ).order_by(*ordering)


def get_project_documents_for_view(
    user: User,
    project: Project,
    config: dict | None = None,
    folder: Folder | None = None,
    zone: str | None = None,
) -> list[dict]:
    """Документы проекта для таблицы с учётом сохранённого вида и папки."""
    documents = get_project_documents_queryset(
        user, project, config, folder=folder, zone=zone
    )
    return [_document_row(document) for document in documents]


def update_project_member_role(
    actor: User,
    membership: ProjectMembership,
    role: str,
) -> ProjectMembership:
    """Меняет роль участника проекта. Доступно только ГИПу или админу."""
    if not can_manage_project_participants(actor, membership.project):
        raise PermissionDenied("Нет прав на изменение участников проекта")

    if role not in dict(ProjectMembership.ROLE_IN_PROJECT_CHOICES):
        raise ValueError("Неверная роль участника")

    if role == 'gip':
        _validate_gip_role(membership.user)

    with transaction.atomic():
        if membership.role_in_project == 'gip' and role != 'gip':
            # Снять роль ГИП можно только если останется другой ГИП в составе.
            other_gips = membership.project.memberships.filter(
                role_in_project='gip',
            ).exclude(pk=membership.pk)
            if not other_gips.exists():
                raise ValueError("Нельзя снять роль последнего ГИП проекта")

        if role == 'gip' and membership.role_in_project != 'gip':
            # Один ГИП на проект: прямое назначение поверх действующего — отказ.
            # Замена ГИП — отдельная операция update_project(gip=...).
            if membership.project.memberships.filter(role_in_project='gip').exclude(pk=membership.pk).exists():
                raise ValueError(
                    "На проекте уже назначен ГИП. Для смены используйте замену ГИП в карточке проекта"
                )

        membership.role_in_project = role
        membership.save(update_fields=['role_in_project'])
    return membership


def _validate_gip_role(user: User | None) -> None:
    """ГИПом проекта может быть только ГИП, админ или superuser."""
    if user is None or user.is_superuser:
        return
    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.role not in ('gip', 'admin'):
        raise ValueError("Назначаемый ГИП должен иметь роль ГИП или администратора")


def _ensure_root_superfolders(project: Project, actor: User) -> dict[str, Folder]:
    """Создаёт базовые корневые папки: ИРД, ПД, РД."""
    superfolders = {}
    for index, data in enumerate(ROOT_SUPERFOLDERS, start=1):
        folder, _ = Folder.objects.get_or_create(
            project=project,
            parent=None,
            section=None,
            name=data['name'],
            defaults={
                'code': data['code'],
                'full_code': generate_gost_code(
                    project.base_code,
                    data['code'],
                ),
                'order': index,
                'zone': 'WIP',
                'created_by': actor,
            },
        )
        superfolders[data['key']] = folder
    return superfolders


def _code_prefix(project: Project) -> str:
    base_code = (project.base_code or '').strip()
    return f'{base_code}-' if base_code else ''


def _ensure_project_sections(
    project: Project, actor: User, template: dict,
) -> dict[str, Section]:
    """Создаёт разделы-марки для проекта по шаблону (идемпотентно).

    Возвращает словарь {mark_code: Section}. COMMON не создаётся.
    Повторный вызов — no-op (разделы уже существуют).
    """
    result: dict[str, Section] = {}
    seen_codes: set[str] = set()

    # Собираем марки из ПД (по номерам ПП №87)
    if template.get('pd'):
        for section_data in PD_SECTIONS:
            mark = section_data['mark']
            if mark in seen_codes:
                continue
            seen_codes.add(mark)
            section_obj, created = Section.objects.get_or_create(
                project=project,
                code=mark,
                defaults={
                    'name': section_data['name'].replace('Раздел ', ''),
                    'order': len(result) + 1,
                },
            )
            if created:
                result[mark] = section_obj

    # Собираем марки из РД (по ГОСТ Р 21.101-2020)
    if template.get('rd'):
        for section_data in RD_SECTIONS:
            mark = section_data['mark']
            if mark in seen_codes:
                continue
            seen_codes.add(mark)
            section_obj, created = Section.objects.get_or_create(
                project=project,
                code=mark,
                defaults={
                    'name': section_data['name'],
                    'order': len(result) + 1,
                },
            )
            if created:
                result[mark] = section_obj

    # Обновляем full_code для всех разделов проекта
    for section in project.sections.all():
        section.full_code = generate_gost_code(project.base_code, section.code)
        section.save(update_fields=['full_code'])

    return result


def _get_or_create_common_section(project: Project) -> Section:
    """Единый скрытый раздел для документов ПД/РД/ИРД."""
    section, _ = Section.objects.get_or_create(
        project=project,
        code='COMMON',
        defaults={
            'name': 'Общие документы',
            'order': 0,
        },
    )
    return section


def _create_ird_structure(
    project: Project,
    actor: User,
    superfolders: dict[str, Folder],
) -> None:
    """Создаёт группу изысканий и прочие исходные данные (идемпотентно).

    Каждая папка ищется по (project, parent, name) и создаётся только если
    отсутствует — повторный вызов (из шаблона и из пресета) не дублирует ИРД.
    """
    root = superfolders['IRD']
    common = _get_or_create_common_section(project)

    def _ensure(name: str, parent: Folder) -> Folder:
        existing = Folder.objects.filter(
            project=project, parent=parent, name=name, is_deleted=False,
        ).first()
        if existing is not None:
            return existing
        return create_folder(
            actor,
            project,
            name=name,
            section=common,
            parent=parent,
            code='',
            force=True,
        )

    for item in IRD_FOLDERS:
        group = _ensure(item['name'], root)
        for child in item.get('children', ()):
            _ensure(child['name'], group)


def _create_mark_folder(
    project: Project,
    actor: User,
    parent: Folder,
    section_obj: Section,
    name: str,
    child_name: str,
    child_mark_code: str,
) -> Folder:
    """Общая сборка марочной папки: папка марки + вложенная папка с шифром.

    Единая реализация для шаблонного и пресетного путей. Формула шифра
    вложенной папки — ``{prefix}{mark}1`` (передаётся готовым child_mark_code).
    """
    mark_folder = create_folder(
        actor,
        project,
        name=name,
        section=section_obj,
        parent=parent,
        code='',
        force=True,
    )
    create_folder(
        actor,
        project,
        name=child_name,
        section=section_obj,
        parent=mark_folder,
        code=child_mark_code,
        force=True,
    )
    return mark_folder


def _create_pd_structure(
    project: Project,
    actor: User,
    superfolders: dict[str, Folder],
    sections: dict[str, Section] | None = None,
) -> None:
    """Создаёт разделы ПД и папки «Часть 1» по ПП №87.

    LEGACY: шаблонный путь. Не вызывать извне модуля — для существующих проектов
    использовать deploy_preset_to_project(). Внутренние вызовы путей создания
    проекта из шаблона и _populate_project_template сохранены без изменений.
    """
    root = superfolders['PD']
    prefix = _code_prefix(project)
    common = _get_or_create_common_section(project)
    sections = sections or {}

    for section_data in PD_SECTIONS:
        mark = section_data['mark']
        section_obj = sections.get(mark, common)
        section_folder = create_folder(
            actor,
            project,
            name=section_data['name'],
            section=section_obj,
            parent=root,
            code='',
            force=True,
        )

        subsections = section_data.get('subsections', ())
        if subsections:
            for subsection in subsections:
                sub_folder = create_folder(
                    actor,
                    project,
                    name=subsection['name'],
                    section=section_obj,
                    parent=section_folder,
                    code='',
                    force=True,
                )
                part_code = (
                    f'{prefix}ИОС1.'
                    f"{subsection['number'].split('.')[-1]}"
                )
                create_folder(
                    actor,
                    project,
                    name=subsection['part'],
                    section=section_obj,
                    parent=sub_folder,
                    code=part_code,
                    force=True,
                )
        else:
            part_code = f"{prefix}{mark}1"
            create_folder(
                actor,
                project,
                name=section_data['part'],
                section=section_obj,
                parent=section_folder,
                code=part_code,
                force=True,
            )


def _create_rd_structure(
    project: Project,
    actor: User,
    superfolders: dict[str, Folder],
    sections: dict[str, Section] | None = None,
) -> None:
    """Создаёт марки РД и папки «Комплект 1» по ГОСТ Р 21.101-2020.

    LEGACY: шаблонный путь. Не вызывать извне модуля — для существующих проектов
    использовать deploy_preset_to_project(). Внутренние вызовы путей создания
    проекта из шаблона и _populate_project_template сохранены без изменений.
    """
    root = superfolders['RD']
    prefix = _code_prefix(project)
    common = _get_or_create_common_section(project)
    sections = sections or {}

    for section_data in RD_SECTIONS:
        mark = section_data['mark']
        section_obj = sections.get(mark, common)
        _create_mark_folder(
            project,
            actor,
            parent=root,
            section_obj=section_obj,
            name=section_data['name'],
            child_name=section_data['name'],
            child_mark_code=f'{prefix}{mark}1',
        )


def _populate_project_template(
    project: Project,
    template: dict,
    actor: User,
) -> None:
    """Создаёт только базовый верхний каркас выбранного шаблона."""
    superfolders = _ensure_root_superfolders(project, actor)
    _create_ird_structure(project, actor, superfolders)
    sections = _ensure_project_sections(project, actor, template)
    if template.get('pd'):
        _create_pd_structure(project, actor, superfolders, sections)
    if template.get('rd'):
        _create_rd_structure(project, actor, superfolders, sections)


@transaction.atomic
def reset_project_structure(actor: User, project: Project) -> dict:
    """Удаляет папки проекта и заново разворачивает базовый шаблон."""
    if not can_edit_project(actor, project):
        raise PermissionDenied("Нет прав на пересоздание структуры проекта")
    if project.is_deleted:
        raise ValueError("Проект находится в корзине")

    if Document.objects.filter(project=project, is_deleted=False).exists():
        raise ValidationError(
            "Нельзя пересоздать структуру, пока в проекте есть загруженные "
            "документы. Удалите их сначала."
        )

    template_key = project.template_key or 'FULL'
    template = PROJECT_TEMPLATES.get(template_key)
    if template is None or template_key == 'residential':
        # Легаси-проекты без сохранённого ключа получают полный каркас.
        template_key = 'FULL'
        template = PROJECT_TEMPLATES['FULL']

    roots = Folder.objects.filter(
        project=project,
        parent=None,
        section=None,
    ).exclude(is_system_zone=True)
    removed_folders = roots.delete()[0]
    # Удаляем и старые технические Section: активных документов уже нет.
    removed_sections = Section.objects.filter(project=project).delete()[0]

    _ensure_project_zones(project, actor)
    before_folders = Folder.objects.filter(project=project).count()
    before_sections = Section.objects.filter(project=project).count()

    _populate_project_template(project, template, actor)
    if project.template_key != template_key:
        project.template_key = template_key
        project.save(update_fields=['template_key'])

    return {
        'removed_folders': removed_folders,
        'removed_sections': removed_sections,
        'created_folders': (
            Folder.objects.filter(project=project).count() - before_folders
        ),
        'created_sections': (
            Section.objects.filter(project=project).count() - before_sections
        ),
        'template_key': template_key,
    }


def _ensure_project_zones(project: Project, user: User | None = None) -> bool:
    """Создаёт зоны для проекта, если не все 4 канонические зоны существуют.

    Проверяет наличие всех 4 канонических зон (WIP, SHARED, PUBLISHED, ARCHIVE).
    Создаёт только отсутствующие. Идемпотентно — не создаёт дубликаты.

    Возвращает True, если зоны были созданы (проект был без зон).
    """
    existing_zones = set(
        Folder.objects.filter(
            project=project,
            zone__in=dict(Folder.ZONE_CHOICES),
            is_system_zone=True,
            code='',
            parent__isnull=True,
            section__isnull=True,
        ).values_list('zone', flat=True)
    )
    required_zones = {code for code, _ in Folder.ZONE_CHOICES}
    missing_zones = required_zones - existing_zones
    if not missing_zones:
        return False

    zone_name_map = {
        'WIP': '01. В работе',
        'SHARED': '02. На согласовании',
        'PUBLISHED': '03. Опубликовано',
        'ARCHIVE': '04. Архив',
    }
    zone_order_map = {
        'WIP': 1,
        'SHARED': 2,
        'PUBLISHED': 3,
        'ARCHIVE': 4,
    }
    actor = user or project.created_by
    for zone in missing_zones:
        # Переименованная зона до миграции: ищем корневую папку с тем же
        # zone, но не структурный корень ИРД/ПД/РД.
        existing = Folder.objects.filter(
            project=project,
            parent__isnull=True,
            section__isnull=True,
            zone=zone,
            is_deleted=False,
        ).exclude(name__in=ROOT_SUPERFOLDER_NAMES).first()
        if existing is not None:
            if not existing.is_system_zone:
                existing.is_system_zone = True
                existing.save(update_fields=['is_system_zone'])
            continue
        Folder.objects.create(
            project=project,
            section=None,
            parent=None,
            name=zone_name_map[zone],
            order=zone_order_map[zone],
            zone=zone,
            is_system_zone=True,
            created_by=actor,
        )
    return True


def generate_gost_code(
    base_code: str,
    section_code: str,
    *folder_codes: str | None,
) -> str:
    """Собирает ГОСТ-шифр из непустых частей через дефис.

    Папки передаются в порядке вложенности: ``parent_code, child_code``.
    """
    parts = [
        (value or '').strip()
        for value in (base_code, section_code, *folder_codes)
        if (value or '').strip()
    ]
    return '-'.join(parts)


def resolve_customer_name(company: Company, name: str | None) -> Customer | None:
    """Маршрутизация внешнего API: имя заказчика -> карточка компании.

    Используется только входом API (строка не хранится в проекте). Карточка
    создаётся при первом упоминании; пустое имя -> None.
    """
    name = (name or '').strip()
    if not name:
        return None
    customer, _ = Customer.objects.get_or_create(company=company, name=name)
    return customer


def create_customer(user: User, company: Company, name: str) -> Customer:
    """Создаёт карточку организации-заказчика. Точный дубль имени в компании — отказ."""
    if not _check_company_access(user, company.pk):
        raise PermissionDenied("Нет прав на создание заказчика в этой компании")
    name = (name or '').strip()
    if not name:
        raise ValueError("Наименование организации обязательно")
    if Customer.objects.filter(company=company, name=name).exists():
        raise ValueError("Организация с таким наименованием уже есть")
    return Customer.objects.create(company=company, name=name)


def list_customers(company: Company):
    """Карточки организаций-заказчиков компании."""
    return Customer.objects.filter(company=company).order_by('name')


def _customer_in_company(company: Company, customer_id: int | None) -> Customer | None:
    """Карточка заказчика по id; она обязана принадлежать компании проекта."""
    if customer_id in (None, ''):
        return None
    customer = Customer.objects.filter(pk=customer_id, company=company).first()
    if customer is None:
        raise ValueError("Заказчик не найден в компании проекта")
    return customer


def create_project(
    company: Company,
    code: str,
    name: str,
    customer_id: int | None = None,
    gip: User | None = None,
    created_by: User | None = None,
    base_code: str = '',
    stage: str | None = None,
    object_type: str | None = None,
) -> Project:
    """Создает проект в указанной компании.

    Создатель по умолчанию — ГИП. Создатель и ГИП должны принадлежать компании,
    если они не superuser.
    """
    actor = created_by or gip
    if actor is None:
        raise ValueError("Не указан создатель проекта")
    if not can_create_project(actor):
        raise PermissionDenied("Нет прав на создание проекта")

    _validate_gip_role(gip)

    code = (code or '').strip()
    name = (name or '').strip()
    if not code or not name:
        raise ValueError("Шифр и название проекта обязательны")

    if not _check_company_access(actor, company.pk):
        raise PermissionDenied("Нет прав на создание проекта в этой компании")
    if gip is not None and not _check_company_access(gip, company.pk):
        raise PermissionDenied("ГИП должен принадлежать компании проекта")

    existing = Project.objects.filter(code=code).first()
    restored = False
    if existing is not None:
        if not existing.is_deleted:
            raise ValueError("Проект с таким шифром уже существует")
        if existing.company_id != company.pk:
            raise ValueError(
                "Проект с таким шифром находится в корзине другой компании"
            )
        # Мягко удалённый проект восстанавливаем и перезаписываем карточку.
        project = existing
        old_base_code = project.base_code
        project.company = company
        project.base_code = (base_code or '').strip()
        project.name = name
        project.customer_org = _customer_in_company(company, customer_id)
        project.created_by = actor
        project.status = 'active'
        project.is_deleted = False
        project.deleted_at = None
        if stage:
            project.stage = stage
        if object_type:
            project.object_type = object_type
        project.save(
            update_fields=[
                'company',
                'base_code',
                'name',
                'customer_org',
                'created_by',
                'status',
                'is_deleted',
                'deleted_at',
                'stage',
                'object_type',
            ]
        )
        # Состав команды: старый ГИП снимается, новый (если задан) назначается.
        project.memberships.filter(role_in_project='gip').update(
            role_in_project='developer'
        )
        if gip is not None:
            ProjectMembership.objects.update_or_create(
                project=project,
                user=gip,
                defaults={'role_in_project': 'gip'},
            )
        if old_base_code != project.base_code:
            _refresh_project_full_codes(project, old_base_code)
        restored = True
    else:
        project = Project.objects.create(
            company=company,
            code=code,
            base_code=(base_code or '').strip(),
            name=name,
            customer_org=_customer_in_company(company, customer_id),
            status='active',
            created_by=actor,
            stage=stage or None,
            object_type=object_type or None,
        )
        if gip is not None:
            ProjectMembership.objects.create(
                project=project,
                user=gip,
                role_in_project='gip',
            )

    _ensure_project_zones(project, actor)
    project._restored_from_trash = restored
    return project


def can_create_project(user: User) -> bool:
    """Может ли пользователь создавать проекты через интерфейс."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.role in ('admin', 'gip')


def can_edit_project(user: User, project: Project) -> bool:
    """Редактирование: суперюзер, админ компании или ГИП своего проекта."""
    return can_manage_project_participants(user, project)


def can_archive_project(user: User, project: Project) -> bool:
    """Архивирование: только суперюзер или админ компании."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return (
        profile is not None
        and profile.role == 'admin'
        and _check_company_access(user, project.company_id)
    )


def can_delete_project(user: User, project: Project) -> bool:
    """Мягкое удаление: только суперюзер или админ компании."""
    return can_archive_project(user, project)


def can_restore_project(user: User, project: Project) -> bool:
    """Восстановление: только суперюзер или админ компании."""
    return can_archive_project(user, project)


_UNSET = object()


def _refresh_project_full_codes(
    project: Project,
    old_base_code: str | None = None,
) -> None:
    """Пересчитывает ГОСТ-шифры разделов и папок после смены base_code."""
    for section in project.sections.all():
        section.full_code = generate_gost_code(project.base_code, section.code)
        section.save(update_fields=['full_code'])

    def refresh(folder: Folder) -> None:
        old_code = (folder.code or '').strip()
        if old_base_code and old_code.startswith(f'{old_base_code}-'):
            # Абсолютный пользовательский шифр: меняем только префикс базы.
            folder.code = f'{project.base_code}{old_code[len(old_base_code):]}'
            folder.full_code = folder.code
            folder.save(update_fields=['code', 'full_code'])
        else:
            folder.full_code = _folder_full_code(
                project,
                folder.section,
                folder.parent,
                folder.code,
            )
            folder.save(update_fields=['full_code'])
        for child in Folder.objects.filter(parent=folder, is_deleted=False):
            refresh(child)

    for root in Folder.objects.filter(
        project=project,
        parent__isnull=True,
        is_deleted=False,
    ):
        if _is_canonical_zone_folder(root):
            continue
        refresh(root)


def update_project(
    user: User,
    project: Project,
    *,
    code: str | None = None,
    name: str | None = None,
    customer_id: int | None | object = _UNSET,
    base_code: str | None = None,
    status: str | None = None,
    stage: str | None | object = _UNSET,
    gip: User | None | object = _UNSET,
) -> Project:
    """Обновляет карточку проекта с проверкой прав.

    customer_id: id карточки заказчика; None — снять заказчика; _UNSET — не менять.
    """
    if not can_edit_project(user, project):
        raise PermissionDenied("Нет прав на редактирование проекта")

    update_fields = []

    if code is not None:
        code = code.strip()
        if not code:
            raise ValueError("Шифр проекта обязателен")
        if Project.objects.filter(code=code).exclude(pk=project.pk).exists():
            raise ValueError("Проект с таким шифром уже существует")
        project.code = code
        update_fields.append('code')

    if name is not None:
        name = name.strip()
        if not name:
            raise ValueError("Название проекта обязательно")
        project.name = name
        update_fields.append('name')

    if customer_id is not _UNSET:
        project.customer_org = _customer_in_company(project.company, customer_id)
        update_fields.append('customer_org')

    base_changed = False
    if base_code is not None:
        base_code = base_code.strip()
        if base_code != project.base_code:
            project.base_code = base_code
            update_fields.append('base_code')
            base_changed = True

    if status is not None and status != project.status:
        if not can_archive_project(user, project):
            raise PermissionDenied("Менять статус проекта может только администратор")
        if status not in dict(Project.STATUS_CHOICES):
            raise ValueError("Неверный статус проекта")
        project.status = status
        update_fields.append('status')

    if stage is not _UNSET:
        stage = stage or None
        if stage is not None and stage not in dict(Project.STAGE_CHOICES):
            raise ValueError("Неверная стадия проекта")
        if stage != project.stage:
            project.stage = stage
            update_fields.append('stage')

    if gip is not _UNSET:
        current = project.gip
        gip_changed = (gip.pk if gip is not None else None) != (
            current.pk if current is not None else None
        )
        if gip is not None and gip_changed:
            if not _check_company_access(gip, project.company_id):
                raise PermissionDenied("ГИП должен принадлежать компании проекта")
            _validate_gip_role(gip)
        if gip_changed:
            # Явная замена ГИП: в одной транзакции прежний понижается, новый назначается.
            # Инвариант «у проекта один ГИП» сохраняется; протокол — в логе.
            with transaction.atomic():
                previous = list(
                    project.memberships.filter(role_in_project='gip').select_related('user')
                )
                project.memberships.filter(role_in_project='gip').update(
                    role_in_project='developer'
                )
                if gip is not None:
                    ProjectMembership.objects.update_or_create(
                        project=project,
                        user=gip,
                        defaults={'role_in_project': 'gip'},
                    )
            logger.info(
                "Смена ГИП проекта %s: %s -> %s, кто=%s",
                project.code,
                ', '.join(m.user.username for m in previous) or '—',
                gip.username if gip is not None else '—',
                user.username,
            )

    if update_fields:
        project.save(update_fields=update_fields)
    if base_changed:
        _refresh_project_full_codes(project)
    return project


def archive_project(user: User, project: Project) -> Project:
    """Переводит проект в архив."""
    if not can_archive_project(user, project):
        raise PermissionDenied("Нет прав на архивирование проекта")
    if project.status != 'archived':
        project.status = 'archived'
        project.save(update_fields=['status'])
    return project


@transaction.atomic
def delete_project(user: User, project: Project) -> Project:
    """Мягко удаляет проект и его активное содержимое."""
    if not can_delete_project(user, project):
        raise PermissionDenied("Нет прав на удаление проекта")
    now = timezone.now()
    project.is_deleted = True
    project.deleted_at = now
    project.status = 'archived'
    project.save(update_fields=['is_deleted', 'deleted_at', 'status'])

    Folder.objects.filter(
        project=project,
        is_deleted=False,
    ).update(
        is_deleted=True,
        deleted_at=now,
        deleted_with_project=True,
    )
    Document.objects.filter(
        project=project,
        is_deleted=False,
    ).update(
        is_deleted=True,
        deleted_at=now,
        deleted_with_project=True,
    )
    return project


@transaction.atomic
def restore_project(user: User, project: Project) -> Project:
    """Восстанавливает проект и его содержимое, удалённое вместе с ним."""
    if not can_restore_project(user, project):
        raise PermissionDenied("Нет прав на восстановление проекта")
    if not project.is_deleted:
        raise ValueError("Проект не находится в корзине")

    project.is_deleted = False
    project.deleted_at = None
    project.status = 'active'
    project.save(update_fields=['is_deleted', 'deleted_at', 'status'])

    Folder.objects.filter(
        project=project,
        is_deleted=True,
        deleted_with_project=True,
    ).update(
        is_deleted=False,
        deleted_at=None,
        deleted_with_project=False,
    )
    Document.objects.filter(
        project=project,
        is_deleted=True,
        deleted_with_project=True,
    ).update(
        is_deleted=False,
        deleted_at=None,
        deleted_with_project=False,
    )
    return project


def create_section(
    project: Project,
    code: str,
    name: str,
    order: int,
    user: User | None = None,
    full_code: str = '',
    force: bool = False,
) -> Section:
    """Создаёт раздел проекта."""
    if user is not None and not force:
        _ensure_content_manager(user, project)
    code = (code or '').strip()
    name = (name or '').strip()
    if not code or not name:
        raise ValueError("Код и название раздела обязательны")
    if Section.objects.filter(project=project, code=code).exists():
        raise ValueError("Раздел с таким кодом уже существует")
    section_full_code = (full_code or '').strip() or generate_gost_code(
        project.base_code,
        code,
    )
    return Section.objects.create(
        project=project,
        code=code,
        full_code=section_full_code,
        name=name,
        order=int(order or 0),
    )


def _ensure_content_manager(user: User, project: Project) -> None:
    _ensure_project_access(user, project)
    if not can_manage_project_participants(user, project):
        raise PermissionDenied("Нет прав на управление структурой проекта")


def _folder_code_chain(folder: Folder | None) -> list[str]:
    """Коды папки и всех её родителей в порядке от корня к потомку."""
    codes = []
    current = folder
    while current is not None:
        code = (current.code or '').strip()
        if code:
            codes.append(code)
        current = current.parent
    codes.reverse()
    return codes


def _folder_full_code(
    project: Project,
    section: Section | None,
    parent: Folder | None,
    code: str,
) -> str:
    """Полный ГОСТ-шифр папки.

    Для корневой папки раздела: ``base_code-section.code-code``.
    Для подпапки: ``parent.full_code-code``.
    """
    code = (code or '').strip()
    if (
        code
        and project.base_code
        and code.startswith(f'{project.base_code}-')
    ):
        # Пользователь ввёл полный шифр (например, 20138-ПЗ1) — сохраняем его.
        return code
    if parent is not None and parent.full_code:
        return f'{parent.full_code}-{code}' if code else parent.full_code
    # Fallback для старых папок без full_code: собираем цепочку кодов.
    codes = _folder_code_chain(parent)
    if code:
        codes.append(code)
    return generate_gost_code(
        project.base_code,
        section.code if section is not None else '',
        *codes,
    )


def _folder_subtree_ids(folder: Folder) -> set[int]:
    ids = {folder.pk}
    frontier = [folder.pk]
    while frontier:
        children = list(
            Folder.objects.filter(parent_id__in=frontier).values_list('pk', flat=True)
        )
        frontier = [pk for pk in children if pk not in ids]
        ids.update(frontier)
    return ids


def _folder_code_exists(
    project: Project,
    section: Section | None,
    code: str,
    parent: Folder | None = None,
    exclude: Folder | None = None,
) -> bool:
    if not code:
        return False
    qs = Folder.objects.filter(
        project=project,
        section=section,
        parent=parent,
        code=code,
        is_deleted=False,
    )
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return qs.exists()


def get_folder_mark_id(folder: Folder | None) -> str | None:
    """Стабильный идентификатор марки/раздела папки.

    Для старой структуры марка определяется по Section (АР, КР и т.п.).
    Для новой структуры все папки сидят в COMMON, поэтому марка — это
    верхнеуровневая папка внутри суперпапки ПД/РД/ИРД.
    """
    if folder is None:
        return None

    section = folder.section
    if section is not None and section.code != 'COMMON':
        return f'section:{section.code or section.pk}'

    current = folder
    while current is not None:
        parent = current.parent
        if (
            parent is not None
            and parent.parent_id is None
            and parent.name in ROOT_SUPERFOLDER_NAMES
        ):
            return f'folder:{current.pk}'
        current = parent
    return None


def _is_absolute_folder_code(project: Project, code: str) -> bool:
    base_code = (project.base_code or '').strip()
    code = (code or '').strip()
    return bool(base_code and code.startswith(f'{base_code}-'))


def _next_folder_code(
    project: Project,
    section: Section | None,
    parent: Folder | None = None,
) -> str:
    codes = set(
        Folder.objects.filter(
            project=project,
            section=section,
            parent=parent,
            code__gt='',
            is_deleted=False,
        ).values_list('code', flat=True)
    )
    index = 1
    while str(index).zfill(2) in codes:
        index += 1
    return str(index).zfill(2)


def create_folder(
    user: User,
    project: Project,
    name: str,
    section: Section | None = None,
    parent: Folder | None = None,
    code: str = '',
    full_code: str = '',
    force: bool = False,
) -> Folder:
    """Создаёт папку проекта или вложенную папку."""
    if not force:
        _ensure_content_manager(user, project)
    name = (name or '').strip()
    if not name:
        raise ValueError("Название папки обязательно")

    if section is not None and section.project_id != project.pk:
        raise ValueError("Раздел относится к другому проекту")

    if parent is not None:
        if parent.project_id != project.pk:
            raise ValueError("Родительская папка относится к другому проекту")
        if parent.is_deleted:
            raise ValueError("Нельзя создать папку внутри удалённой папки")
        if _is_canonical_zone_folder(parent) or parent.zone != 'WIP':
            raise ValueError(
                "Нельзя создавать папки внутри системной папки этапа — "
                "используйте разделы проекта"
            )
        if parent.section_id is not None:
            if section is not None and section.pk != parent.section_id:
                raise ValueError("Раздел папки не совпадает с разделом родителя")
            section = parent.section

    max_order = Folder.objects.filter(project=project, parent=parent).aggregate(
        Max('order')
    )['order__max']
    folder_zone = 'WIP'
    if parent is not None:
        folder_zone = parent.zone or 'WIP'
    code = (code or '').strip()
    absolute_code = _is_absolute_folder_code(project, code)
    if not code:
        # Автонумерация — только для корневых папок раздела/проекта.
        # Подпапка без кода сохраняется без номера; её шифр = шифр родителя.
        if parent is None:
            code = _next_folder_code(project, section, parent)
    elif _folder_code_exists(project, section, code, parent=parent):
        raise ValueError('Папка с таким кодом уже существует в этой папке')
    folder_full_code = (full_code or '').strip() or (
        code if absolute_code else _folder_full_code(
            project,
            section,
            parent,
            code,
        )
    )
    return Folder.objects.create(
        project=project,
        section=section,
        parent=parent,
        name=name,
        code=code,
        full_code=folder_full_code,
        order=(max_order or 0) + 1,
        zone=folder_zone,
        created_by=user,
    )


def rename_folder(
    user: User,
    folder: Folder,
    name: str,
    code: str | None = None,
) -> Folder:
    """Переименовывает папку и, при необходимости, меняет ГОСТ-код."""
    _ensure_content_manager(user, folder.project)
    name = (name or '').strip()
    if not name:
        raise ValueError("Название папки обязательно")
    update_fields = ['name']
    folder.name = name
    if code is not None:
        code = (code or '').strip()
        if not code and folder.parent is None:
            raise ValueError('Код папки обязателен')
        if code and _folder_code_exists(
            folder.project,
            folder.section,
            code,
            parent=folder.parent,
            exclude=folder,
        ):
            raise ValueError('Папка с таким кодом уже существует в этой папке')
        folder.code = code
        update_fields.append('code')
    folder.save(update_fields=update_fields)
    if code is not None:
        # Меняется собственный шифр и шифры всех вложенных папок.
        _refresh_folder_subtree(folder, folder.section)
    return folder


def rename_section(
    user: User,
    section: Section,
    name: str,
    code: str | None = None,
) -> Section:
    """Переименовывает раздел и пересчитывает шифры его папок."""
    _ensure_content_manager(user, section.project)
    name = (name or '').strip()
    if not name:
        raise ValueError("Название раздела обязательно")
    section.name = name
    update_fields = ['name']
    if code is not None:
        code = (code or '').strip()
        if not code:
            raise ValueError("Код раздела обязателен")
        section.code = code
        section.full_code = generate_gost_code(section.project.base_code, code)
        update_fields.extend(['code', 'full_code'])
    section.save(update_fields=update_fields)
    for folder in Folder.objects.filter(
        section=section, parent__isnull=True, is_deleted=False
    ):
        _refresh_folder_subtree(folder, section)
    return section


def get_folder_tree(user: User, project: Project) -> list[Folder]:
    """Возвращает корневые папки проекта с вложенными children_tree."""
    _ensure_project_access(user, project)
    accessible_sections = get_accessible_sections(user, project)
    folders = list(
        Folder.objects.filter(
            project=project,
            is_deleted=False,
        )
        .filter(Q(section__in=accessible_sections) | Q(section__isnull=True))
        # Спринт 8: шаблон дерева обращается к folder.parent — без
        # select_related это запрос на каждый узел.
        .select_related(
            'section',
            'parent',
            'parent__parent',
            'parent__parent__parent',
        )
        .annotate(
            document_count=Count(
                'documents',
                filter=Q(documents__is_deleted=False),
                distinct=True,
            )
        )
        .order_by('order', 'name')
    )
    by_parent = defaultdict(list)
    for folder in folders:
        folder.children_tree = []
        by_parent[folder.parent_id].append(folder)
    for folder in folders:
        folder.children_tree = by_parent[folder.pk]

    def _fill_subtree_counts(node: Folder) -> int:
        total = node.document_count
        for child in node.children_tree:
            total += _fill_subtree_counts(child)
        node.subtree_document_count = total
        return total

    for folder in by_parent[None]:
        _fill_subtree_counts(folder)

    return by_parent[None]


def ru_plural(number, one: str, few: str, many: str) -> str:
    """Русская плюрализация с исключением 11–14 (1 замечание, 2 замечания,
    5 замечаний). Django-фильтр pluralize трёх форм не поддерживает
    (возвращает '' при двух запятых в аргументе)."""
    number = abs(int(number)) % 100
    if 11 <= number <= 14:
        return many
    last = number % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many


def get_flat_folders(user: User, project: Project):
    """Плоский список активных папок для выбора при перемещении."""
    _ensure_project_access(user, project)
    accessible_sections = get_accessible_sections(user, project)
    return (
        Folder.objects.filter(
            project=project,
            is_deleted=False,
        )
        .filter(Q(section__in=accessible_sections) | Q(section__isnull=True))
        .select_related('section')
        .order_by('section__order', 'order', 'name')
    )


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


def _refresh_folder_subtree(folder: Folder, section: Section | None) -> None:
    folder.section = section
    folder.full_code = _folder_full_code(
        folder.project,
        section,
        folder.parent,
        folder.code,
    )
    folder.save(update_fields=['section', 'full_code'])
    for child in Folder.objects.filter(parent=folder, is_deleted=False):
        _refresh_folder_subtree(child, section)


def move_folder(
    user: User,
    folder: Folder,
    parent: Folder | None = None,
    section: Section | None = None,
    to_project_root: bool = False,
    allow_section_change: bool = False,
) -> Folder:
    """Перемещает папку в другую папку, раздел или в корень проекта."""
    _ensure_content_manager(user, folder.project)
    if folder.is_deleted:
        raise ValueError("Нельзя перемещать папку из корзины")

    if parent is not None:
        if parent.project_id != folder.project_id:
            raise ValueError("Папка относится к другому проекту")
        if parent.is_deleted:
            raise ValueError("Нельзя переместить папку в удалённую папку")
        if parent.pk == folder.pk:
            raise ValueError("Нельзя переместить папку в саму себя")
        if parent.pk in _folder_subtree_ids(folder):
            raise ValueError("Нельзя переместить папку в собственный потомок")
        if _is_canonical_zone_folder(parent) or parent.zone != 'WIP':
            raise ValueError(
                "Нельзя перемещать папки внутрь системной папки этапа"
            )
        new_section = parent.section
    elif section is not None:
        if section.project_id != folder.project_id:
            raise ValueError("Раздел относится к другому проекту")
        new_section = section
    elif to_project_root:
        new_section = None
    else:
        new_section = folder.section

    # Обычный DnD папок не должен менять раздел/марку: иначе папка
    # с документами может уехать в чужую марку.
    section_changed = (
        (new_section.pk if new_section is not None else None)
        != folder.section_id
    )
    if parent is not None:
        target_mark_id = get_folder_mark_id(parent)
    elif section is not None and section.code != 'COMMON':
        target_mark_id = f'section:{section.code or section.pk}'
    else:
        target_mark_id = None
    current_mark_id = get_folder_mark_id(folder)
    mark_changed = bool(
        current_mark_id
        and target_mark_id
        and current_mark_id != target_mark_id
    )
    if (section_changed or mark_changed) and not allow_section_change:
        raise ValueError(
            'Для смены марки используйте кнопку "Сменить раздел"'
        )

    subtree_ids = _folder_subtree_ids(folder)
    subtree_documents = Document.objects.filter(
        folder_id__in=subtree_ids,
        is_deleted=False,
    )
    if section_changed and new_section is None and subtree_documents.exists():
        raise ValueError(
            "Нельзя переместить папку с документами в корень без раздела"
        )

    if _folder_code_exists(
        folder.project,
        new_section,
        folder.code,
        parent=parent,
        exclude=folder,
    ):
        raise ValueError('Папка с таким кодом уже существует в этой папке')

    folder.parent = parent
    folder.save(update_fields=['parent'])
    _refresh_folder_subtree(folder, new_section)
    if section_changed and new_section is not None:
        subtree_documents.update(section=new_section)
    return folder


def reorder_folders(user: User, project: Project, folder_ids: list[int]) -> int:
    """Сохраняет порядок папок (порядок id в списке)."""
    _ensure_content_manager(user, project)
    valid_ids = []
    for raw in folder_ids:
        try:
            valid_ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    existing = set(
        Folder.objects.filter(
            project=project,
            pk__in=valid_ids,
            is_deleted=False,
        ).values_list('pk', flat=True)
    )
    updated = 0
    for index, folder_id in enumerate(valid_ids):
        if folder_id not in existing:
            continue
        Folder.objects.filter(pk=folder_id).update(order=index)
        updated += 1
    return updated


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


def check_write_permission(user: User, section: Section) -> bool:
    """Проверка права на запись в раздел.

    - admin — всегда может писать в своей компании.
    - gip — может писать только в свои проекты (через Project.gip или ProjectMembership).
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


# ============================================================================
# Волна 3: workflow зон ISO 19650 — «Подать на согласование» / «Опубликовать»
# ============================================================================

# Контролируемые переходы между зонами. В отличие от свободного DnD
# (move_document), здесь матрица ролей соответствует потоку ISO 19650:
# разработчик подаёт, проверяющий возвращает, ГИП публикует и архивирует.
ZONE_WORKFLOW_ACTIONS = {
    'submit_review': {
        'label': 'Подать на согласование',
        'icon': 'bi-arrow-right-circle',
        'from': 'WIP',
        'to': 'SHARED',
        'roles': ('admin', 'gip', 'developer', 'contractor'),
    },
    'return_wip': {
        'label': 'Вернуть в работу',
        'icon': 'bi-arrow-return-left',
        'from': 'SHARED',
        'to': 'WIP',
        'roles': ('admin', 'gip', 'checker', 'normocontrol'),
    },
    'publish': {
        'label': 'Утвердить',
        'icon': 'bi-shield-check',
        'from': 'SHARED',
        'to': 'PUBLISHED',
        'roles': ('admin', 'gip'),
    },
    'archive': {
        'label': 'В архив',
        'icon': 'bi-lock',
        'from': 'PUBLISHED',
        'to': 'ARCHIVE',
        'roles': ('admin',),
    },
    # W4-2: вывод из архива — только ГИП (и админ) по утверждённому РВИ
    # с нерасходованным изменением. Размещение (пользовательская папка)
    # сохраняется; каноническая папка этапа ARCHIVE заменяется на WIP,
    # потому что этап хранится и в ней.
    'unarchive': {
        'label': 'Вывести из архива',
        'icon': 'bi-arrow-counterclockwise',
        'from': 'ARCHIVE',
        'to': 'WIP',
        'roles': ('admin', 'gip'),
    },
}

_ZONE_BY_STATUS = {status: zone for zone, status in ZONE_STATUS_MAP.items()}


# FSM статусов документа. Ключи — текущий/целевой Document.status.
STATUS_TRANSITIONS = {
    'draft': frozenset({'in_review', 'approved', 'archived'}),
    'in_review': frozenset({'draft', 'approved'}),
    'approved': frozenset({'archived', 'draft', 'in_review'}),
    'archived': frozenset({'draft', 'in_review', 'approved'}),
}

TRANSITION_ROLES = {
    ('draft', 'in_review'): frozenset({
        'admin', 'gip', 'developer', 'contractor',
    }),
    ('draft', 'approved'): frozenset({'admin'}),
    ('draft', 'archived'): frozenset({'admin'}),
    ('in_review', 'draft'): frozenset({'admin', 'gip'}),
    ('in_review', 'approved'): frozenset({'admin', 'gip'}),
    ('approved', 'archived'): frozenset({'admin'}),
    ('approved', 'draft'): frozenset({'admin'}),
    ('approved', 'in_review'): frozenset({'admin'}),
    ('archived', 'draft'): frozenset({'admin', 'gip'}),
    ('archived', 'in_review'): frozenset({'admin'}),
    ('archived', 'approved'): frozenset({'admin'}),
}

SUITABILITY_TRANSITIONS = {
    'A': frozenset({'A', 'B', 'C'}),
    'B': frozenset({'A', 'B', 'C'}),
    'C': frozenset({'A', 'B', 'C'}),
}

_STATUS_SUITABILITY = {}


def _user_role(user: User) -> str | None:
    profile = getattr(user, 'userprofile', None) if user is not None else None
    return profile.role if profile is not None else None


def can_transition(
    document: Document,
    new_status: str,
    user: User,
    new_suitability: str | None = None,
) -> bool:
    """Проверяет допустимость перехода статуса/кода пригодности."""
    if user is None or not user.is_authenticated or document.is_deleted:
        return False
    if new_status not in dict(Document.STATUS_CHOICES):
        return False
    if (
        new_suitability is not None
        and new_suitability not in dict(Document.SUITABILITY_CHOICES)
    ):
        return False

    role = _user_role(user)
    is_admin = bool(
        user.is_superuser or role == 'admin'
    )
    if (
        is_admin
        and not user.is_superuser
        and not _check_company_access(user, document.project.company_id)
    ):
        return False

    target_suitability = (
        new_suitability
        if new_suitability is not None
        else _STATUS_SUITABILITY.get(new_status)
    )
    # T70 (SPEC 2.0 w0 п. 6): утверждение блокирует только итог C —
    # есть открытое замечание с блокирующим флагом. Открытые
    # неблокирующие замечания (итог B) переход не блокируют.
    # «И» (прилагаемый) — проверка пропускается (Спека 3.6).
    if getattr(document, 'is_attached', False):
        pass
    elif (
        new_status == 'approved'
        or (
            target_suitability in ('A', 'B', 'C')
            and new_status != 'archived'
        )
    ) and approval_outcome(document) == 'C':
        return False

    # WIP→SHARED: блокирует только итог C (Спека 3.6). В проекции
    # STATE_SHARED целевой suitability пуст, поэтому T70 выше для этой
    # пары не срабатывает — проверяем итог согласования явно.
    if (
        document.status == 'draft'
        and new_status == 'in_review'
        and not getattr(document, 'is_attached', False)
        and approval_outcome(document) == 'C'
    ):
        return False

    if new_status == document.status:
        if new_suitability is None or new_suitability == document.suitability_code:
            return True
        if is_admin:
            return True
        return new_suitability in SUITABILITY_TRANSITIONS.get(
            document.suitability_code, frozenset()
        )

    # Администратор/суперюзер может выходить из архива и выполнять
    # служебные переходы, но T70-проверка выше остаётся обязательной.
    if is_admin:
        return True

    if new_status not in STATUS_TRANSITIONS.get(document.status, frozenset()):
        return False
    allowed_roles = TRANSITION_ROLES.get(
        (document.status, new_status), frozenset()
    )
    if role not in allowed_roles:
        return False
    if role == 'gip':
        return _is_project_gip(user, document.project)
    if role in ('developer', 'contractor'):
        if document.created_by_id != user.pk:
            return False
        if not check_write_permission(user, document.section):
            return False

    if (
        new_suitability is not None
        and new_suitability != document.suitability_code
        and new_suitability not in SUITABILITY_TRANSITIONS.get(
            document.suitability_code, frozenset()
        )
    ):
        return False
    return True


def validate_transition(
    document: Document,
    new_status: str,
    user: User,
    new_suitability: str | None = None,
) -> None:
    """Выбрасывает ValidationError, если переход недопустим."""
    if new_status not in dict(Document.STATUS_CHOICES):
        raise ValidationError("Неизвестный статус документа")
    if (
        new_suitability is not None
        and new_suitability not in dict(Document.SUITABILITY_CHOICES)
    ):
        raise ValidationError("Неизвестный код пригодности документа")
    if can_transition(document, new_status, user, new_suitability):
        return

    if document.status == 'archived' and _user_role(user) != 'admin':
        raise ValidationError(
            "Нельзя выйти из архива без прав администратора"
        )
    if new_status == 'approved' and approval_outcome(document) == 'C':
        raise ValidationError(APPROVAL_BLOCKED_MESSAGE)
    current_label = dict(Document.STATUS_CHOICES).get(
        document.status, document.status
    )
    target_label = dict(Document.STATUS_CHOICES).get(new_status, new_status)
    raise ValidationError(
        f"Переход из «{current_label}» в «{target_label}» запрещён"
    )


def _apply_state(
    user: User,
    document: Document,
    new_state: str,
    folder: Folder | None = None,
) -> Document:
    """Единственная точка записи ``Document.state`` в сервисах.

    Проверяет переход FSM по признакам целевого состояния, затем
    сохраняет состояние (и папку, если передана) с пометкой сервиса.
    Прямые присваивания признаков вне этой функции не используются.
    При входе в approved/as_built ручной вердикт сначала фиксируется в
    записи одобрения, затем очищается (решение владельца 25.11.2026).
    """
    if new_state not in dict(Document.STATE_CHOICES):
        raise ValueError("Неизвестное состояние документа")
    status, suitability, _, _ = Document.STATE_PROJECTION[new_state]
    state_changed = new_state != document.state
    if state_changed:
        # Пустая пригодность в проекции — не смена кода, а его отсутствие
        # на этапе WIP/SHARED; иначе живой suitability_code ('B'/'C')
        # сравнивался бы с '' и блокировал внутренние переходы.
        validate_transition(document, status, user, suitability or None)
    update_fields = ['state', 'updated_at']
    document.state = new_state
    if folder is not None:
        document.folder = folder
        update_fields.append('folder')
    document._from_service = True
    document.save(update_fields=update_fields)
    # SPEC 2.0 w0 п. 7: фактический переход в approved — запись одобрения.
    # Решение владельца (25.11.2026): ручной вердикт действует до утверждения
    # (сопровождает документ через SHARED и попадает в запись одобрения) и
    # очищается при входе в approved/as_built. Порядок строгий: запись читает
    # вердикт ДО очистки. Очистка техническая — записи журнала не создаёт.
    if state_changed and new_state == Document.STATE_APPROVED:
        _create_changeset_approval(document, user)
    return document


def _effective_zone(document: Document) -> str:
    """Зона документа: каноническая папка зоны, иначе зона его состояния."""
    folder = document.folder
    if folder is not None and _is_canonical_zone_folder(folder):
        return folder.zone
    return document.zone


def _zone_filter_q(zone: str) -> Q:
    """Условие фильтра по виртуальной зоне (системные зоны + статус)."""
    canonical = Folder.objects.filter(
        parent__isnull=True,
        section__isnull=True,
        is_system_zone=True,
    )
    zone_states = [
        state for state, proj in Document.STATE_PROJECTION.items()
        if proj[3] == zone
    ]
    return (
        Q(folder_id__in=canonical.filter(zone=zone).values('pk'))
        | (
            Q(state__in=zone_states)
            & (
                Q(folder__isnull=True)
                | ~Q(folder_id__in=canonical.values('pk'))
            )
        )
    )


def _workflow_role_allowed(user: User, document: Document, action_code: str) -> bool:
    """Матрица ролей для контролируемого перехода зон."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return False
    if not _check_company_access(user, document.project.company_id):
        return False
    action = ZONE_WORKFLOW_ACTIONS.get(action_code)
    if action is None or profile.role not in action['roles']:
        return False
    if profile.role == 'gip':
        return _is_project_gip(user, document.project)
    if profile.role in ('developer', 'contractor'):
        # подать может только автор работы в своём разделе
        if action_code in ('submit_review',):
            if document.created_by_id != user.id:
                return False
        return check_write_permission(user, document.section)
    if profile.role in ('checker', 'normocontrol'):
        # проверяющий действует только в проектах, где состоит
        # с осмысленной ролью (Спринт 5: наблюдатель не считается).
        # W2-6: в реестре project.memberships загружен префетчем; проверка
        # по нему идёт без ORM-запроса. Раньше .filter().exists() обходил
        # префетч и давал запрос на каждую строку (M1).
        return any(
            membership.user_id == user.pk
            and membership.role_in_project != 'viewer'
            for membership in document.project.memberships.all()
        )
    return True


def apply_outcome_override(user: User, document: Document, justification: str) -> Document:
    """Переопределяет итог C на B (SPEC 2.0, волна 0, п. 6).

    Только ГИП проекта, только при итоге C, с непустым обоснованием.
    Каждое переопределение — запись ChangeSetEntry('result_override')
    в журнал текущей версии документа.
    """
    justification = (justification or '').strip()
    if not justification:
        raise ValueError("Обоснование переопределения обязательно")
    if not _is_project_gip(user, document.project):
        raise PermissionDenied(
            "Переопределить итог согласования может только ГИП проекта"
        )
    if approval_outcome(document) != 'C':
        raise ValueError(
            "Переопределение доступно только при итоге C "
            "(есть блокирующие замечания)"
        )
    version = document.current_version
    if version is None:
        raise ValueError(
            "Нельзя переопределить итог: у документа нет текущей версии"
        )

    with transaction.atomic():
        document.outcome_override = True
        document.outcome_override_by = user
        document.outcome_override_at = timezone.now()
        document.outcome_override_text = justification
        document.save(update_fields=[
            'outcome_override',
            'outcome_override_by',
            'outcome_override_at',
            'outcome_override_text',
        ])
        ChangeSetEntry.objects.create(
            version=version,
            entry_type='result_override',
            text=justification,
            created_by=user,
        )
    return document


def _clear_outcome_override(document: Document) -> None:
    """Сбрасывает переопределение итога (новое блокирующее замечание)."""
    if not getattr(document, 'outcome_override', False):
        return
    document.outcome_override = False
    document.outcome_override_by = None
    document.outcome_override_at = None
    document.outcome_override_text = ''
    document.save(update_fields=[
        'outcome_override',
        'outcome_override_by',
        'outcome_override_at',
        'outcome_override_text',
    ])


def can_override_outcome(user: User, document: Document) -> bool:
    """Показывать ли ГИПу форму «B вопреки блокирующим»."""
    return (
        approval_outcome(document) == 'C'
        and _is_project_gip(user, document.project)
        and bool(approval_override_action(document))
    )


def approval_override_action(document: Document) -> str:
    """Действие, которое блокирует итог C и может быть переопределено."""
    zone = _effective_zone(document)
    if zone == 'WIP':
        if document.internal_status == 'internal_review':
            return 'approve_internal'
        if document.internal_status == 'ready_to_share':
            return 'submit_review'
    if zone == 'SHARED':
        return 'publish'
    return ''


def _open_issues_count(document: Document) -> int:
    """Открытые замечания: каноническое множество, как в аннотации."""
    annotated = getattr(document, 'open_issues_count', None)
    if annotated is not None:
        return annotated
    return Issue.objects.filter(
        document=document,
        status__in=ACTIVE_ISSUE_STATUSES,
    ).count()


INTERNAL_ACTION_SPECS = {
    'send_to_review': ('internal_review', ('draft', 'rework'), 'send'),
    'return_to_rework': ('rework', ('internal_review',), 'review'),
    'approve_internal': ('ready_to_share', ('internal_review',), 'review'),
}


def _internal_permissions(user: User, document: Document):
    profile = getattr(user, 'userprofile', None)
    is_admin = user.is_superuser or (
        profile is not None and profile.role == 'admin'
    )
    is_author = document.created_by_id == user.id
    is_gip = (
        profile is not None
        and profile.role == 'gip'
        and _is_project_gip(user, document.project)
    )
    return is_admin, is_author, is_gip


def update_internal_status(
    user: User,
    document: Document,
    action: str,
    override_justification: str | None = None,
) -> Document:
    """Выполняет внутреннее действие WIP-документа.

    Принимает только action-коды: send_to_review / return_to_rework /
    approve_internal / submit_review. Сырые значения internal_status
    не принимаются.
    """
    if document.is_deleted:
        raise ValueError("Документ находится в корзине")
    if _effective_zone(document) != 'WIP':
        raise ValueError("Внутренний статус доступен только на этапе «В работе»")

    action = (action or '').strip()
    if action == 'submit_review':
        return transition_document_zone(
            user, document, 'submit_review',
            override_justification=override_justification,
        )

    is_admin, is_author, is_gip = _internal_permissions(user, document)
    spec = INTERNAL_ACTION_SPECS.get(action)
    if spec is None:
        raise ValueError("Неизвестное действие внутреннего статуса")

    new_status, from_statuses, mode = spec
    if document.internal_status not in from_statuses:
        raise ValueError("Действие недоступно для текущего внутреннего статуса")
    if mode == 'send':
        if not (is_admin or is_author or is_gip):
            raise PermissionDenied("Нет прав на отправку на проверку")
    elif not (is_admin or is_gip):
        raise PermissionDenied("Нет прав на проверку документа")

    if new_status == 'ready_to_share' and override_justification is not None:
        apply_outcome_override(user, document, override_justification)
    if new_status == 'ready_to_share' and approval_outcome(document) == 'C':
        raise ValueError(APPROVAL_BLOCKED_MESSAGE)

    # Единый переход состояния (без прямой записи признаков): внутренний
    # статус работы — часть главного состояния.
    target_state = Document.state_from_projection(
        'draft', '', new_status,
    )
    _apply_state(user, document, target_state)
    return document


def document_internal_actions(user: User, document: Document) -> list[dict]:
    """Кнопки внутреннего workflow для WIP-документа."""
    if (
        user is None
        or not user.is_authenticated
        or document.is_deleted
        or _effective_zone(document) != 'WIP'
    ):
        return []
    is_admin, is_author, is_gip = _internal_permissions(user, document)
    actions = []
    if (
        document.internal_status in ('draft', 'rework')
        and (is_admin or is_author or is_gip)
    ):
        actions.append({
            'code': 'send_to_review',
            'label': 'Отправить на проверку',
            'icon': 'bi-send',
            'kind': 'internal',
        })
    if document.internal_status == 'internal_review' and (is_admin or is_gip):
        actions.append({
            'code': 'return_to_rework',
            'label': 'Вернуть на доработку',
            'icon': 'bi-arrow-counterclockwise',
            'kind': 'internal',
        })
        if approval_outcome(document) != 'C':
            actions.append({
                'code': 'approve_internal',
                'label': 'Согласовать',
                'icon': 'bi-check2',
                'kind': 'internal',
            })
    return actions


def document_actions(user: User, document: Document) -> list[dict]:
    """Все доступные действия: внутренние + зоны."""
    return (
        document_internal_actions(user, document)
        + document_workflow_actions(user, document)
    )


def document_workflow_actions(user: User, document: Document) -> list[dict]:
    """Доступные документу workflow-действия для отрисовки кнопок."""
    if user is None or not user.is_authenticated or document.is_deleted:
        return []
    current_zone = _effective_zone(document)
    actions = []
    for code, spec in ZONE_WORKFLOW_ACTIONS.items():
        if spec['from'] != current_zone:
            continue
        if code == 'submit_review' and (
            document.internal_status != 'ready_to_share'
            or approval_outcome(document) == 'C'
        ):
            continue
        if code in ('publish', 'approve') and approval_outcome(document) == 'C':
            continue
        if code == 'unarchive':
            # W4-2: действие показываем только при наличии утверждённого
            # РВИ с нерасходованным изменением; иначе оно гарантированно
            # завершится отказом.
            change_link = get_unapplied_change_permission(document)
            if change_link is None:
                continue
        target_status = ZONE_STATUS_MAP.get(spec['to'])
        target_suitability = _suitability_for_zone(document.folder)
        if target_suitability is None:
            from storage.domain.outcomes import suitability_code
            target_suitability = suitability_code(document)
        if not can_transition(
            document,
            target_status,
            user,
            target_suitability,
        ):
            continue
        if _workflow_role_allowed(user, document, code):
            action = {
                'code': code,
                'label': spec['label'],
                'icon': spec['icon'],
                'kind': 'zone',
            }
            if code == 'unarchive':
                action['change_permission_id'] = change_link.permission_id
            actions.append(action)
    return actions


def _get_or_create_zone_folder(project: Project, zone: str, user: User) -> Folder:
    """Каноническая папка-зона проекта; создаётся, если её снесли."""
    folder = Folder.objects.filter(
        project=project,
        zone=zone,
        parent=None,
        section=None,
        is_deleted=False,
    ).first()
    if folder is not None:
        return folder
    name = dict(Folder.ZONE_CHOICES)[zone]
    order = Folder.objects.filter(project=project).count() + 1
    return Folder.objects.create(
        project=project,
        name=name,
        zone=zone,
        parent=None,
        section=None,
        order=order,
        created_by=user,
    )


def transition_document_zone(
    user: User,
    document: Document,
    action_code: str,
    override_justification: str | None = None,
    change_permission: ChangePermission | int | None = None,
) -> Document:
    """Контролируемый переход документа между зонами ISO 19650.

    Проверяет матрицу ролей, переносит документ в каноническую папку
    целевой зоны, синхронизирует статус документа и рассылает
    уведомления участникам (issues.Notification).

    W4-2: действие ``unarchive`` (ARCHIVE → WIP) доступно ГИП/админу
    только по утверждённому РВИ с нерасходованным изменением. Изменение
    расходуется этим действием (``applied_action='unarchive'``); сама
    новая версия загружается отдельно и может переиспользовать ту же
    связь без повторного расхода. Размещение (пользовательская папка)
    сохраняется; каноническая папка этапа ARCHIVE заменяется на WIP,
    потому что этап хранится и в ней.
    """
    action = ZONE_WORKFLOW_ACTIONS.get(action_code)
    if action is None:
        raise ValueError("Неизвестное workflow-действие")
    if document.is_deleted:
        raise ValueError("Документ находится в корзине")
    if not _workflow_role_allowed(user, document, action_code):
        raise PermissionDenied(
            f"Нет прав на действие «{action['label']}»"
        )

    current_zone = _effective_zone(document)
    if current_zone != action['from']:
        raise ValueError(
            "Действие недоступно: документ находится на этапе «{}»".format(
                document.folder.get_zone_display()
                if (document.folder and _is_canonical_zone_folder(document.folder))
                else dict(Folder.ZONE_CHOICES).get(current_zone, current_zone)
            )
        )

    if action_code == 'submit_review' and document.internal_status != 'ready_to_share':
        raise ValueError(
            "Подать на согласование можно только после статуса "
            "«Готов к передаче»"
        )

    if override_justification is not None:
        if action_code not in ('submit_review', 'publish', 'approve'):
            raise ValueError(
                "Переопределение итога применимо только к переходу согласования"
            )
        apply_outcome_override(user, document, override_justification)

    target_status = ZONE_STATUS_MAP.get(action['to'])
    target_suitability = _suitability_for_zone(document.folder)
    if target_suitability is None:
        from storage.domain.outcomes import suitability_code
        target_suitability = suitability_code(document)

    # Итог C блокирует подачу на согласование; проверяем до общего
    # validate_transition, чтобы вернуть точное сообщение, а не общий
    # «переход запрещён».
    if action_code == 'submit_review' and approval_outcome(document) == 'C':
        raise ValueError(APPROVAL_BLOCKED_MESSAGE)

    validate_transition(
        document,
        target_status,
        user,
        target_suitability,
    )

    target_folder = document.folder
    if action_code == 'unarchive':
        # Размещение сохраняем: пользовательская папка остаётся. Но
        # каноническая папка этапа хранит зону, поэтому при выводе из
        # архива её нужно заменить на каноническую WIP.
        if target_folder is None or _is_canonical_zone_folder(target_folder):
            target_folder = _get_or_create_zone_folder(
                document.project, 'WIP', user
            )
    elif target_folder is None or _is_canonical_zone_folder(target_folder):
        target_folder = _get_or_create_zone_folder(
            document.project, action['to'], user
        )
    if action_code == 'return_wip':
        target_state = Document.STATE_WIP_REWORK
    else:
        # Состояние задаёт зона действия (action['to']), а не папка: папка
        # может остаться прежней (виртуальные зоны — без канонической папки).
        target_state = {
            'WIP': Document.STATE_WIP_DRAFT,
            'SHARED': Document.STATE_SHARED,
            'PUBLISHED': Document.STATE_APPROVED,
            'ARCHIVE': Document.STATE_ARCHIVED,
        }[action['to']]

    if action_code == 'unarchive':
        with transaction.atomic():
            locked_document = Document.objects.select_for_update().get(
                pk=document.pk,
            )
            link, consume = _get_locked_change_permission_link(
                locked_document, change_permission,
            )
            if not consume:
                raise PermissionDenied(
                    "Изменение по этому РВИ уже израсходовано"
                )
            link.applied_at = timezone.now()
            link.applied_action = (
                ChangePermissionDocument.APPLIED_BY_UNARCHIVE
            )
            link.save(update_fields=['applied_at', 'applied_action'])
            _apply_state(
                user, locked_document, target_state, folder=target_folder,
            )
        document = locked_document
    else:
        _apply_state(user, document, target_state, folder=target_folder)

    _notify_zone_transition(user, document, action_code)
    return document


def _notify_zone_transition(
    user: User,
    document: Document,
    action_code: str,
) -> None:
    """Уведомления о переходе зоны — точка интеграции с issues.notify."""
    try:
        from issues.notify import notify_document_workflow
    except Exception:  # pragma: no cover — уведомления не должны ронять workflow
        return
    notify_document_workflow(document, action_code, user)


def get_zone_counts(user: User, project: Project) -> dict:
    """Счётчики документов по зонам для сегмент-контрола."""
    _ensure_project_access(user, project)
    counts = {'WIP': 0, 'SHARED': 0, 'PUBLISHED': 0, 'ARCHIVE': 0}
    documents = (
        get_accessible_documents(user)
        .filter(project=project, is_deleted=False)
        .select_related('folder')
    )
    for document in documents:
        zone = _effective_zone(document)
        if zone in counts:
            counts[zone] += 1
    return {
        'total': sum(counts.values()),
        'WIP': counts['WIP'],
        'SHARED': counts['SHARED'],
        'PUBLISHED': counts['PUBLISHED'],
        'ARCHIVE': counts['ARCHIVE'],
    }


# Спринт «UI-аудит»: автоопределение типа документа по расширению файла
# (треб. 3.1): .dwg/.dxf/.pdf → чертёж; .doc/.docx/.xls/.xlsx → отчёт;
# .jpg/.png/.tif → другое. Расширения вне словаря → «other».
DOC_TYPE_BY_EXTENSION = {
    'dwg': 'drawing',
    'dxf': 'drawing',
    'pdf': 'drawing',
    'doc': 'report',
    'docx': 'report',
    'xls': 'report',
    'xlsx': 'report',
    'jpg': 'other',
    'jpeg': 'other',
    'png': 'other',
    'tif': 'other',
    'tiff': 'other',
}


def _detect_doc_type(filename: str) -> str:
    """Тип документа по расширению файла (треб. 3.1)."""
    extension = (
        filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    )
    return DOC_TYPE_BY_EXTENSION.get(extension, 'other')


def _generate_document_code(
    project: Project,
    section: Section,
    folder: Folder | None,
) -> str:
    """Шифр по ГОСТ Р 21.101 (треб. 2.1).

    Формат: [base_code]-[section.code]-[folder.code]-[порядковый номер].
    base_code берётся из проекта (при пустом — его шифр); составная часть
    папки добавляется только если у папки заполнен код. Порядковый номер —
    двузначный, продолжаем нумерацию внутри (проект, раздел) по префиксу,
    коллизии разрешаем перебором (уникальность в рамках project+section).
    """
    base = (project.base_code or project.code or '').strip()
    kit_code = (folder.code or '').strip() if folder is not None else ''
    if kit_code:
        # Шифр комплекта уже полный ({base}-{mark}1 / {base}-ИОС1.N) — основа префикса.
        # Базовое обозначение встречается в шифре ровно один раз (SPEC 2.0 w0 п.9):
        # если код папки начинается с base, префикс берём от него как есть; иначе
        # дописываем base один раз, а не повторяем его поверх готового шифра.
        if base and kit_code.startswith(f'{base}-'):
            prefix = f'{kit_code}-'
        elif base and kit_code.count(base) == 0:
            prefix = f'{base}-{kit_code}-'
        else:
            prefix = f'{kit_code}-'
    else:
        parts = [part for part in (base, (section.code or '').strip()) if part]
        prefix = '-'.join(parts) + '-' if parts else 'DOC-'
    existing_codes = set(
        Document.objects
        .filter(project=project, section=section, code__startswith=prefix)
        .values_list('code', flat=True)
    )
    number = len(existing_codes) + 1
    while f'{prefix}{number:02d}' in existing_codes:
        number += 1
    return f'{prefix}{number:02d}'


def _validate_version_reason(
    project: Project,
    reason_type: str,
    reason_object,
    reason_text: str,
) -> str:
    """Проверяет причину версии (SPEC 2.0, волна 0, п. 5).

    issue/task/rfi требуют объект-источник того же проекта; other —
    непустой текст. «Исходная версия» (W7, решение владельца 01.12.2026):
    источник и текст не требуются; пригодность только для первой версии
    проверяет upload_document (там видно наличие версий документа).
    Возвращает нормализованный текст причины.
    """
    if reason_type not in dict(VERSION_REASON_CHOICES_UI):
        raise ValueError("Неверный тип причины версии")

    reason_text = (reason_text or '').strip()
    if reason_type == VERSION_REASON_INITIAL:
        if reason_object is not None:
            raise ValueError(
                "Для причины «Исходная версия» ссылка на источник "
                "не заполняется"
            )
        return reason_text
    if reason_type == 'other':
        if reason_object is not None:
            raise ValueError(
                "Для причины «Другое» ссылка на источник не заполняется"
            )
        if not reason_text:
            raise ValueError(
                "Для причины «Другое» заполните текст причины версии"
            )
        return reason_text

    expected_models = {
        'issue': Issue,
        'task': DesignTask,
        'rfi': RfiTask,
    }
    expected = expected_models[reason_type]
    if reason_object is None:
        raise ValueError(
            "Для причины версии укажите источник "
            f"«{dict(VERSION_REASON_CHOICES_UI)[reason_type]}»"
        )
    if not isinstance(reason_object, expected):
        raise ValueError("Источник причины не соответствует выбранному типу")

    if reason_type == 'issue':
        source_project_id = reason_object.document.project_id
    else:
        source_project_id = reason_object.project_id
    if source_project_id != project.pk:
        raise ValueError("Источник причины относится к другому проекту")

    return reason_text


def upload_document(
    user: User,
    project: Project,
    section: Section,
    code: str = '',
    name: str = '',
    doc_type: str = '',
    file=None,
    comment: str = "",
    folder: Folder | None = None,
    skip_ai_index: bool = False,
    skip_section_write_check: bool = False,
    skip_zone_check: bool = False,
    reason_type: str = 'other',
    reason_object=None,
    reason_text: str = '',
    affected_sheets: str = '',
    change_permission: ChangePermission | int | None = None,
) -> DocumentVersion:
    """Единственная точка создания версий документа.

    - Проверка прав через check_write_permission (кроме skip_section_write_check).
    - Проверка прав по зоне через check_zone_permission.
    - Проверка соответствия section.project == project.
    - Поиск/создание документа.
    - Автоинкремент номера версии.
    - Создание DocumentVersion с file_size и uploaded_by.
    - Обновление current_version и updated_at у документа.
    - Этап 20 (треб. 4): автоиндексация PDF-версии для ИИ-поиска
      (Celery-задача ai_checks.index_project_document) — когда включён
      AI_CHECKS_ENABLED и файл PDF. skip_ai_index=True отключает
      постановку задачи (документы базы знаний индексируются отдельно
      в InternalChunk через ai_checks).
    - UI-аудит (треб. 2.1/3.1): пустой code → генерация шифра по
      ГОСТ Р 21.101; пустой doc_type → определение по расширению файла.
    - SPEC 2.0, волна 0, п. 5: причина версии обязательна. Для
      issue/task/rfi — объект-источник того же проекта, для other —
      непустой reason_text; иначе ValueError. «Исходная версия» (W7) —
      источник и текст не требуются, допускает только документ без
      единой версии.
    - SPEC 2.0, волна 0, п. 8: при выпуске версии создаётся запись
      журнала ChangeSetEntry ('version_release'); affected_sheets —
      необязательный свободный текст «затронутые листы».
    - SPEC 2.0, волна 0, п. 7: новый документ, рождённый сразу в
      утверждённом состоянии (папка PUBLISHED), получает запись
      одобрения ('approval') — итог A, создатель как одобривший.
    - W4-2: повторная загрузка версии в документ на этапе SHARED (итог
      A/B), PUBLISHED или ARCHIVE требует основание — утверждённое РВИ
      с нерасходованным изменением (``change_permission``). При успехе
      версия получает ``change_number`` и ссылку на РВИ, а связь
      расходуется атомарно. Для WIP-документов РВИ не требуется.
    - W7 (решение владельца 01.12.2026): РВИ требуется только согласованным
      документам на этапе «На согласовании» и дальше; ИСХОДНАЯ (первая)
      версия — всегда без РВИ, даже если карточка уже в охвате: версия №1
      не является изменением. Статусы А/В на этапе «В разработке» — допуск
      к подаче на согласование, а не основание изменения.
    """
    if not skip_section_write_check and not check_write_permission(user, section):
        raise PermissionDenied("Нет прав на запись в этот раздел")

    # Спринт 5: валидация загружаемых файлов — расширение и размер.
    filename = getattr(file, 'name', '') or ''
    extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if extension not in ALLOWED_UPLOAD_EXTENSIONS:
        raise ValueError(
            f"Формат «{extension or 'без расширения'}» не поддерживается. "
            "Разрешены: " + ', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
        )
    file_size = getattr(file, 'size', 0) or 0
    if file_size <= 0:
        raise ValueError("Файл пустой")
    if file_size > MAX_UPLOAD_SIZE:
        raise ValueError(
            f"Файл больше {MAX_UPLOAD_SIZE // (1024 * 1024)} МБ — "
            "разбейте его или загрузите через обмен файлами"
        )

    if section.project != project:
        raise ValueError("Раздел не относится к указанному проекту")

    reason_text = _validate_version_reason(
        project,
        reason_type,
        reason_object,
        reason_text,
    )

    # Треб. 2.1: явный шифр от пользователя имеет приоритет; пустой —
    # генерируем по ГОСТ Р 21.101.
    code = (code or '').strip()
    if not code:
        code = _generate_document_code(project, section, folder)

    # Треб. 3.1: тип не указан — определяем по расширению файла.
    doc_type = (doc_type or '').strip()
    if not doc_type:
        doc_type = _detect_doc_type(filename)

    # Проверяем текущую зону документа (если документ уже существует и имеет папку)
    existing_doc = Document.objects.filter(
        project=project,
        section=section,
        code=code,
    ).select_related('folder').first()
    if existing_doc is not None:
        if existing_doc.is_annulled:
            raise PermissionDenied(
                "Документ аннулирован — загрузка новых версий запрещена"
            )
        existing_zone = _effective_zone(existing_doc)
        # W4-2: архивация больше не является безоговорочным запретом.
        # Без утверждённого РВИ загрузка отклоняется сообщением об
        # основании; с РВИ — разрешена (админ), связь расходуется.
        # P-3: проверка уважает skip_zone_check — как и проверка целевой
        # папки ниже (системные пути: RFI, регистрация из письма К10).
        if not skip_zone_check and not check_zone_permission(
            user, existing_doc.folder, section, zone=existing_zone
        ):
            zone_name = (
                existing_doc.folder.get_zone_display()
                if existing_doc.folder is not None
                else dict(Folder.ZONE_CHOICES).get(existing_zone, existing_zone)
            )
            raise PermissionDenied(
                f"Нет прав на запись на текущем этапе «{zone_name}»"
            )

    if folder is not None:
        if folder.project_id != project.pk:
            raise ValueError("Папка относится к другому проекту")
        if folder.is_deleted:
            raise ValueError("Нельзя загрузить файл в удалённую папку")
        if folder.section_id is not None and folder.section_id != section.pk:
            raise ValueError("Папка относится к другому разделу")

        # Проверка прав по целевой зоне
        if not skip_zone_check and not check_zone_permission(user, folder, section):
            zone_name = folder.get_zone_display()
            raise PermissionDenied(
                f"Нет прав на запись на этапе «{zone_name}»"
            )

    # Валидация doc_type
    if doc_type not in dict(Document.DOC_TYPE_CHOICES):
        raise ValueError("Неверный тип документа")

    # Блокируем транзакцией, чтобы избежать гонок версий и потерянных обновлений
    with transaction.atomic():
        # Получаем или создаём документ
        doc, created = Document.objects.select_for_update().get_or_create(
            project=project,
            section=section,
            code=code,
            defaults={
                'name': name,
                'doc_type': doc_type,
                'state': _initial_state_for_folder(folder),
                'folder': folder,
                'created_by': user,
            },
        )
        if not created:
            # Обновляем поля, если документ уже существует.
            # Этап жизненного цикла при повторной загрузке не меняется:
            # переходы этапов — только transition_document_zone
            # (правило о независимости размещения и этапа).
            doc.name = name
            doc.doc_type = doc_type
            doc.save(update_fields=['name', 'doc_type', 'updated_at'])
            # Самостоятельная валидация публикуемого содержимого: даже без
            # смены этапа новая версия не должна попадать в PUBLISHED при
            # итоге C (блокирующие замечания). Это не переход этапа, а
            # запрет загрузки в опубликованную папку.
            if (
                folder is not None
                and folder.zone == 'PUBLISHED'
                and approval_outcome(doc) == 'C'
            ):
                raise ValueError(APPROVAL_BLOCKED_MESSAGE)

        # W7 (решение владельца 01.12.2026): «Исходная версия» — причина
        # первой версии. Документ уже имеет версии (код совпал с
        # существующей карточкой) — причина отклоняется: выпуск версии
        # есть изменение, и его причина — другая.
        if reason_type == VERSION_REASON_INITIAL:
            has_previous_version = (
                doc.current_version_id is not None
                or DocumentVersion.objects.filter(document=doc).exists()
            )
            if has_previous_version:
                raise ValueError(
                    "Причина «Исходная версия» подходит только первой "
                    "версии документа — у документа уже есть версии, "
                    "выберите причину изменения"
                )

        # W4-2: основание изменения для документа в охвате РВИ. Связь
        # блокируется select_for_update внутри той же транзакции, что и
        # создание версии: две параллельные загрузки не израсходуют одно
        # изменение дважды.
        change_link = None
        if not created:
            # W7 (решение владельца 01.12.2026): РВИ — основание ИЗМЕНЕНИЯ.
            # Первая версия документа изменением не является: пока у
            # документа нет ни одной версии, РВИ не требуется — даже если
            # карточка уже стоит в охвате (этап «На согласовании»/
            # «Опубликован»/«Архив», совпавший шифр, корзина). Охват по
            # этапе не меняется (Спека 3.7): на «В разработке» РВИ не
            # требуется никогда, включая итог А/В — это допуск к подаче,
            # а не основание изменения.
            has_previous_version = (
                doc.current_version_id is not None
                or DocumentVersion.objects.filter(document=doc).exists()
            )
            if has_previous_version and change_permission_required(doc):
                change_link, consume = _get_locked_change_permission_link(
                    doc,
                    change_permission,
                    allow_unarchive_reuse=True,
                )
                if consume:
                    change_link.applied_at = timezone.now()
                    change_link.applied_action = (
                        ChangePermissionDocument.APPLIED_BY_VERSION
                    )
                    change_link.save(update_fields=[
                        'applied_at', 'applied_action',
                    ])
            elif change_permission is not None:
                # W4-2: документ вне охвата РВИ правится свободно — РВИ не
                # требуется и не расходуется. Исключение — переиспользование
                # связи, уже израсходованной выводом из архива: версия
                # получает номер изменения того же РВИ без повторного расхода
                # (семантика W4-2, точка «загрузка версии»). Путь
                # переиспользования обязан жить здесь: он допустим ТОЛЬКО
                # при applied_action == APPLIED_BY_UNARCHIVE; при поданном
                # change_permission вне охвата и без такой связи — явная
                # ошибка, а не молчаливое игнорирование.
                permission_id = (
                    change_permission.pk
                    if isinstance(change_permission, ChangePermission)
                    else change_permission
                )
                candidate = (
                    ChangePermissionDocument.objects
                    .select_for_update()
                    .select_related('permission')
                    .filter(
                        document=doc,
                        permission_id=permission_id,
                        permission__status=ChangePermission.STATUS_APPROVED,
                        applied_at__isnull=False,
                        applied_action=(
                            ChangePermissionDocument.APPLIED_BY_UNARCHIVE
                        ),
                    )
                    .first()
                )
                if candidate is not None:
                    change_link = candidate
                else:
                    raise ValueError(
                        "РВИ не требуется для документа в текущем состоянии"
                    )

        # Вычисляем следующую версию
        max_number = DocumentVersion.objects.filter(document=doc).aggregate(Max('version_number'))['version_number__max']
        next_version = (max_number or 0) + 1

        # Создаем DocumentVersion
        version = DocumentVersion.objects.create(
            document=doc,
            version_number=next_version,
            file=file,
            file_size=file.size,
            uploaded_by=user,
            comment=comment,
            reason_type=reason_type,
            content_type=(
                ContentType.objects.get_for_model(reason_object)
                if reason_object is not None
                else None
            ),
            object_id=reason_object.pk if reason_object is not None else None,
            reason_text=reason_text,
            change_permission=(
                change_link.permission if change_link is not None else None
            ),
            change_number=(
                change_link.change_number if change_link is not None else None
            ),
        )
        _create_changeset_release(version, user, affected_sheets)

        # Обновляем документ: текущая версия и отметка времени
        doc.current_version = version
        doc.updated_at = timezone.now()
        doc.save(update_fields=['current_version', 'updated_at'])

        # W5-2: возврат архивного документа в Архив новой версией (статус А)
        # автоматически закрывает открытые выдачи копий по документу —
        # без ручной операции «Отметить возврат». Согласование цикла не
        # меняется: только автозакрытие выдач.
        if (
            not created
            and doc.state == Document.STATE_ARCHIVED
            and approval_outcome(doc) == 'A'
        ):
            DocumentCopyIssue.objects.filter(
                document=doc,
                returned_at__isnull=True,
            ).update(returned_at=timezone.now())

        # SPEC 2.0 w0 п. 7 (решение владельца): «рождение» документа сразу в
        # утверждённом состоянии легально (запись в PUBLISHED — только админ).
        # Одобрение фиксируется после появления текущей версии: у нового
        # документа замечаний нет — итог A.
        if created and doc.state == Document.STATE_APPROVED:
            _create_changeset_approval(doc, user)

    # Этап 20 (треб. 4): после фиксации версии — автоиндексация PDF для
    # ИИ-поиска. Ленивый импорт задачи (домен storage не зависит от
    # ai_checks на уровне модуля); в dev/тестах Celery eager, в проде —
    # воркер. Сбой постановки не должен ронять загрузку документа.
    if (
        not skip_ai_index
        and getattr(settings, 'AI_CHECKS_ENABLED', False)
        and filename.lower().endswith('.pdf')
    ):
        try:
            from ai_checks.tasks import index_project_document_task

            index_project_document_task.delay(version.pk)
        except Exception:  # noqa: BLE001 — загрузка важнее индексации
            logger.exception(
                'Не удалось поставить задачу индексации версии %s',
                version.pk,
            )

    return version


def generate_vedomost(project: Project, section=None, *, company: Company, user: User | None = None) -> list:
    """Формирует список словарей для ведомости документов.

    Проект обязан принадлежать переданной компании — это защита от
    межтенантного доступа. Если передан user, документы дополнительно
    фильтруются через get_accessible_documents() с учётом роли
    (contractor видит только allowed_sections).
    """
    if project.company_id != company.pk:
        raise PermissionDenied("Нет прав на просмотр ведомости этого проекта")

    if user is not None:
        qs = get_accessible_documents(user)
    else:
        qs = Document.objects.filter(is_deleted=False)

    qs = qs.filter(project=project).select_related(
        'current_version',
        'current_version__uploaded_by',
        'created_by',
    ).order_by('section__order', 'code')

    if section is not None:
        qs = qs.filter(section=section)

    return [_document_row(doc) for doc in qs]


def get_document_versions(user: User, document: Document | int) -> QuerySet[DocumentVersion]:
    """Список версий документа, доступных на чтение.

    Проверка доступа — через check_read_permission(). current_version
    не изменяется. Для обратной совместимости принимает и pk документа.
    """
    if not isinstance(document, Document):
        document = Document.objects.get(pk=document)
    if not check_read_permission(user, document):
        raise PermissionDenied("Нет прав на чтение документа")
    return (
        document.versions.select_related('uploaded_by')
        .order_by('-version_number')
    )


def get_document_version_for_view(
    user: User,
    document: Document,
    version_id: int | None,
) -> DocumentVersion:
    """Возвращает версию документа для просмотра с проверкой доступа.

    version_id is None → document.current_version.
    version_id задан → версия обязана принадлежать ЭТОМУ документу
    (защита от IDOR), иначе DocumentVersion.DoesNotExist.
    ValueError возникает только при version_id is None и отсутствии
    current_version; при переданном version_id отсутствующая/чужая
    версия даёт DocumentVersion.DoesNotExist.
    current_version не изменяется.
    """
    if not check_read_permission(user, document):
        raise PermissionDenied("Нет прав на чтение документа")

    if version_id is None:
        version = document.current_version
        if version is None:
            raise ValueError("У документа нет текущей версии")
        return version

    try:
        return document.versions.select_related('uploaded_by').get(pk=version_id)
    except DocumentVersion.DoesNotExist:
        raise DocumentVersion.DoesNotExist(
            "Версия не принадлежит указанному документу"
        ) from None


def search_documents(
    user: User,
    project: Project,
    query: str = "",
    section: Section | None = None,
    doc_type: str | None = None,
    status: str | None = None,
) -> list[Document]:
    """Поиск документов проекта по метаданным с учётом прав пользователя.

    Ищет по шифру, названию и комментариям версий. Пустой query не сужает
    выборку: применяются только переданные фильтры.
    """
    queryset = get_accessible_documents(user).filter(project=project)

    query = (query or "").strip()
    if query:
        queryset = queryset.filter(
            Q(code__icontains=query)
            | Q(name__icontains=query)
            | Q(versions__comment__icontains=query)
        ).distinct()

    if section is not None:
        queryset = queryset.filter(section=section)
    if doc_type:
        queryset = queryset.filter(doc_type=doc_type)
    if status:
        queryset = queryset.filter(state__in=_states_matching(status=status))

    return list(
        queryset.select_related(
            'section',
            'current_version',
            'current_version__uploaded_by',
        )
        .prefetch_related(
            Prefetch(
                'versions',
                queryset=DocumentVersion.objects.order_by('-version_number'),
            )
        )
        .order_by('section__order', 'code')
    )


ISSUE_DEVELOPER_STATUSES = ('IN_PROGRESS', 'DISCUSSION', 'DONE')
ISSUE_REVIEWER_STATUSES = ('REJECTED', 'CLOSED', 'CANCELLED')
ISSUE_CLOSED_STATUSES = ('CLOSED', 'CANCELLED')
ISSUE_CREATOR_ROLES = (
    'admin',
    'manager',
    'gip',
    'developer',
    'checker',
    'normocontrol',
    'customer',
    'contractor',
)


def check_issue_permission(user: User, document: Document) -> bool:
    """Право на создание замечания: все ГОСТ-роли, кроме viewer."""
    if user.is_superuser:
        return True
    if not check_read_permission(user, document):
        return False

    profile = getattr(user, 'userprofile', None)
    if profile is None or profile.role not in ISSUE_CREATOR_ROLES:
        return False
    if profile.role == 'contractor':
        return document.section.pk in _allowed_section_ids(user, profile)
    return True


def allowed_issue_statuses(user: User, issue: Issue) -> list[str]:
    """Статусы, которые пользователь может выставить по матрице ролей."""
    if not check_read_permission(user, issue.document):
        return []

    all_statuses = [code for code, _ in Issue.STATUS_CHOICES]
    if user.is_superuser:
        return all_statuses

    profile = getattr(user, 'userprofile', None)
    if profile is None:
        return []

    if (
        issue.status in ISSUE_CLOSED_STATUSES
        and profile.role not in ('admin', 'gip')
    ):
        return []

    if profile.role in ('admin', 'gip'):
        return all_statuses
    if profile.role == 'developer':
        return [code for code in all_statuses if code in ISSUE_DEVELOPER_STATUSES]
    if profile.role in ('checker', 'normocontrol', 'customer'):
        return [code for code in all_statuses if code in ISSUE_REVIEWER_STATUSES]
    return []


def update_issue_status(user: User, issue: Issue, new_status: str) -> Issue:
    """Меняет статус замечания по матрице ГОСТ-ролей."""
    if new_status not in dict(Issue.STATUS_CHOICES):
        raise ValueError("Неверный статус замечания")

    allowed = allowed_issue_statuses(user, issue)
    if new_status not in allowed:
        raise PermissionDenied("Нет прав на установку этого статуса")

    if new_status == issue.status:
        return issue

    profile = getattr(user, 'userprofile', None)
    role = profile.role if profile is not None else None
    current_status = issue.status

    if (
        current_status in ISSUE_CLOSED_STATUSES
        and not user.is_superuser
        and role not in ('admin', 'gip')
    ):
        raise PermissionDenied(
            "Закрытое или аннулированное замечание может изменить только ГИП или администратор"
        )

    if (
        current_status == 'DONE'
        and role == 'developer'
        and new_status not in ('DISCUSSION', 'IN_PROGRESS')
    ):
        raise PermissionDenied(
            "Из статуса «Выполнено» разработчик может перевести замечание "
            "только в «К обсуждению» или «Принято в работу»"
        )

    issue.status = new_status
    update_fields = ['status', 'updated_at']

    if new_status in ISSUE_CLOSED_STATUSES:
        issue.closed_at = timezone.now()
        issue.closed_by = user
        issue.actual_fix_date = timezone.localdate()
        update_fields.extend(
            ['closed_at', 'closed_by', 'actual_fix_date']
        )
    else:
        issue.closed_at = None
        issue.closed_by = None
        issue.actual_fix_date = None
        update_fields.extend(
            ['closed_at', 'closed_by', 'actual_fix_date']
        )

    if new_status == 'IN_PROGRESS' and issue.assignee_id is None:
        issue.assignee = user
        update_fields.append('assignee')

    issue.save(update_fields=update_fields)
    if new_status == 'DISCUSSION':
        notify_issue_discussion_opened(issue, user)
        notify_issue_status_changed(
            issue,
            user,
            current_status,
            exclude_user_ids={issue.author_id},
        )
    else:
        notify_issue_status_changed(issue, user, current_status)
    return issue


def get_issues_for_version(
    document: Document,
    version: DocumentVersion | None = None,
):
    """Замечания документа; при указании версии — только для неё."""
    queryset = document.issues.select_related('author', 'assignee', 'version')
    if version is not None:
        queryset = queryset.filter(version=version)
    return queryset.order_by('-created_at')


def get_issue_assignees(user: User, document: Document):
    """Разработчики проекта, которых можно назначить ответственным."""
    if not check_read_permission(user, document):
        return User.objects.none()
    return (
        User.objects.filter(
            projectmembership__project=document.project,
            projectmembership__role_in_project='developer',
            is_active=True,
        )
        .distinct()
        .order_by('last_name', 'username')
    )


def _decode_crop_image(crop_image_base64: str | None):
    if not crop_image_base64:
        return None
    payload = crop_image_base64
    if ',' in payload:
        payload = payload.split(',', 1)[1]
    try:
        decoded = base64.b64decode(payload)
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректное изображение маркапа") from exc
    if not decoded:
        raise ValueError("Пустое изображение маркапа")
    if len(decoded) > 5 * 1024 * 1024:
        raise ValueError("Изображение маркапа слишком большое")
    if not decoded.startswith(b'\xff\xd8'):
        raise ValueError("Маркап должен быть JPEG-изображением")
    return ContentFile(decoded, name=f'issue_crop_{uuid.uuid4().hex}.jpg')


def create_issue(
    user: User,
    document: Document,
    description: str,
    version: DocumentVersion | None = None,
    page_number: int | None = None,
    x_ratio: float | None = None,
    y_ratio: float | None = None,
    assignee: User | None = None,
    x1_ratio: float | None = None,
    y1_ratio: float | None = None,
    x2_ratio: float | None = None,
    y2_ratio: float | None = None,
    crop_image_base64: str | None = None,
    department: str = '',
    project_organization: str = '',
    answer_text: str = '',
    due_date=None,
    revision: str = '',
    is_blocking: bool = False,
) -> Issue:
    """Создаёт замечание к документу с проверкой прав и валидацией координат.

    ``is_blocking`` — блокирующий флаг (SPEC 2.0 w0 п. 6). Новое
    блокирующее замечание сбрасывает активное переопределение итога.
    """
    if not check_issue_permission(user, document):
        raise PermissionDenied("Нет прав на добавление замечания к документу")

    markup = (x1_ratio, y1_ratio, x2_ratio, y2_ratio)
    has_markup = any(value is not None for value in markup)
    if has_markup:
        if any(value is None for value in markup):
            raise ValueError("Для маркапа нужны все четыре координаты")
        for value in markup:
            if not (0.0 <= value <= 1.0):
                raise ValueError("Координаты маркапа должны быть в диапазоне 0.0 — 1.0")
        if x1_ratio >= x2_ratio or y1_ratio >= y2_ratio:
            raise ValueError("Координаты маркапа заданы некорректно")
        if page_number is None:
            raise ValueError("Для маркапа нужен номер страницы")
        if x_ratio is None:
            x_ratio = (x1_ratio + x2_ratio) / 2
        if y_ratio is None:
            y_ratio = (y1_ratio + y2_ratio) / 2

    if page_number is None and (x_ratio is not None or y_ratio is not None):
        raise ValueError("x_ratio и y_ratio требуют page_number")

    if page_number is not None:
        if page_number < 1:
            raise ValueError("Номер страницы должен быть больше 0")
        if x_ratio is None or y_ratio is None:
            raise ValueError(
                "При указании page_number необходимо указать x_ratio и y_ratio"
            )
    if x_ratio is not None and not (0.0 <= x_ratio <= 1.0):
        raise ValueError("x_ratio должен быть в диапазоне 0.0 — 1.0")
    if y_ratio is not None and not (0.0 <= y_ratio <= 1.0):
        raise ValueError("y_ratio должен быть в диапазоне 0.0 — 1.0")

    if version is not None and version.document_id != document.pk:
        raise ValueError("Указанная версия не принадлежит данному документу")

    if assignee is not None:
        if not document.project.memberships.filter(
            user=assignee, role_in_project='developer'
        ).exists():
            raise ValueError("Ответственный должен быть разработчиком проекта")

    crop_image = _decode_crop_image(crop_image_base64)

    with transaction.atomic():
        issue = Issue.objects.create(
            document=document,
            version=version,
            author=user,
            assignee=assignee,
            description=description,
            status='NEW',
            is_blocking=bool(is_blocking),
            page_number=page_number,
            x_ratio=x_ratio,
            y_ratio=y_ratio,
            x1_ratio=x1_ratio,
            y1_ratio=y1_ratio,
            x2_ratio=x2_ratio,
            y2_ratio=y2_ratio,
            crop_image=crop_image,
            department=department,
            project_organization=project_organization,
            answer_text=answer_text,
            due_date=due_date,
            revision=revision,
        )
        if issue.is_blocking:
            _clear_outcome_override(document)
    notify_issue_assigned(issue, user)
    return issue


def update_issue_answer(user: User, issue: Issue, answer_text: str) -> Issue:
    """Сохраняет текст ответа на замечание.

    Спринт 5: право ограничено — исполнитель (assignee), ГИП проекта,
    администратор компании или superuser. Роли «только чтение» (viewer,
    customer, checker) больше не могут перезаписывать официальные ответы.
    """
    if not check_read_permission(user, issue.document):
        raise PermissionDenied("Нет доступа к документу")
    if not _can_edit_issue_answer(user, issue):
        raise PermissionDenied("Нет прав на изменение ответа на замечание")
    issue.answer_text = answer_text
    issue.save(update_fields=['answer_text', 'updated_at'])
    return issue


def _can_edit_issue_answer(user: User, issue: Issue) -> bool:
    """Матрица прав на редактирование официального ответа.

    Отвечающая сторона: исполнитель (assignee) и разработчики проекта,
    плюс ГИП проекта и администратор компании. Наблюдатель, заказчик и
    проверяющий — только чтение.
    """
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        return True
    if _is_project_gip(user, issue.document.project):
        return True
    if issue.assignee_id == user.pk:
        return True
    if profile is not None and profile.role == 'developer':
        return issue.document.project.memberships.filter(
            user=user, role_in_project__in=('developer', 'gip'),
        ).exists()
    return False


def delete_issue(user: User, issue: Issue) -> None:
    """Удаляет замечание: автор, администратор или суперпользователь."""
    profile = getattr(user, 'userprofile', None)
    if not (
        user.is_superuser
        or issue.author_id == user.pk
        or (profile is not None and profile.role == 'admin')
    ):
        raise PermissionDenied("Нет прав на удаление замечания")
    issue.delete()


# Цвета рамок замечаний в экспорте PDF приходят из дизайн-токенов:
# static/design-tokens/tokens.json -> scripts/build_design_tokens.py -> design_colors.py.
# Правится в tokens.json, не здесь.


def export_pdf_with_issues(user: User, document: Document) -> bytes:
    """Возвращает PDF текущей версии с наложенными маркапами замечаний.

    Реализация (замена PyMuPDF, лицензия AGPL): оверлей reportlab (BSD)
    с рамками/подписями замечаний + слияние на страницы pypdf (BSD).
    Координаты маркапов — неповёрнутая система PyMuPDF (TL-начало,
    как page.rect/get_drawings); в пользовательское пространство PDF
    конвертируются без учёта /Rotate — ровно как рисовало PyMuPDF
    (проверено зондом: draw_rect/insert_text пишут контент в потоке
    неповёрнутым даже на повернутых листах).
    """
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.colors import Color
    from reportlab.pdfgen import canvas as rl_canvas

    if not check_read_permission(user, document):
        raise PermissionDenied('Нет прав на скачивание документа')

    version = document.current_version
    if version is None or not version.file:
        raise ValueError('У документа нет текущей версии')
    if not version.file.storage.exists(version.file.name):
        raise ValueError('Файл текущей версии не найден')

    issues = document.issues.filter(page_number__isnull=False).order_by('pk')

    with open(version.file.path, 'rb') as source_handle:
        reader = PdfReader(source_handle)
        writer = PdfWriter(clone_from=reader)

        markers: dict[int, list[Issue]] = {}
        for issue in issues:
            page_index = issue.page_number - 1
            if page_index < 0 or page_index >= len(reader.pages):
                continue
            markers.setdefault(page_index, []).append(issue)

        buffer = io.BytesIO()
        if markers:
            # Оверлей: страница на каждую страницу исходника — сохраняем
            # соответствие индексов при слиянии.
            overlay_buffer = io.BytesIO()
            canvas = rl_canvas.Canvas(overlay_buffer)
            for page_index, base_page in enumerate(reader.pages):
                cropbox = base_page.cropbox
                width = float(cropbox.width)
                height = float(cropbox.height)
                canvas.setPageSize((width, height))
                # Размеры «display» — как page.rect в PyMuPDF (с учётом
                # /Rotate); сами маркапы при этом рисуются в неповёрнутом
                # потоке (семантика PyMuPDF, проверена зондом).
                rotation = int(base_page.get('/Rotate', 0) or 0) % 360
                if rotation in (90, 270):
                    display_w, display_h = height, width
                else:
                    display_w, display_h = width, height
                for issue in markers.get(page_index, []):
                    color = PDF_ISSUE_COLORS.get(
                        issue.status, PDF_ISSUE_COLORS['NEW'],
                    )
                    _draw_issue_marker(
                        rl_canvas, canvas,
                        float(cropbox.left), float(cropbox.bottom),
                        float(cropbox.right), float(cropbox.top),
                        issue, Color(*color), display_w, display_h,
                    )
                canvas.showPage()
            canvas.save()

            overlay_buffer.seek(0)
            overlay_reader = PdfReader(overlay_buffer)
            for page_index in markers:
                writer.pages[page_index].merge_page(
                    overlay_reader.pages[page_index],
                )

        writer.write(buffer)
        return buffer.getvalue()


def _display_to_user(left, bottom, right, top, x_tl, y_tl):
    """Точка в неповёрнутой TL-системе PyMuPDF -> пользовательское (BL).

    Поворот листа (/Rotate) НЕ учитывается — PyMuPDF пишет контент
    в поток неповёрнутым (проверено зондом на rot 90/180/270).
    """
    return left + x_tl, top - y_tl


def _draw_issue_marker(
    rl_canvas, canvas, left, bottom, right, top,
    issue: Issue, color, display_width, display_height,
):
    """Рисует маркап замечания на оверлей-странице reportlab.

    Эквивалент прежней PyMuPDF-отрисовки: draw_rect/draw_circle +
    insert_text подписи '#<pk>' (шрифт Helvetica 8, как base14 'helv').
    """
    canvas.setStrokeColor(color)
    canvas.setFillColor(color)
    canvas.setLineWidth(2)

    def to_user(x_d, y_d):
        return _display_to_user(left, bottom, right, top, x_d, y_d)

    if (
        issue.x1_ratio is not None and issue.y1_ratio is not None
        and issue.x2_ratio is not None and issue.y2_ratio is not None
    ):
        x1_d = display_width * min(issue.x1_ratio, issue.x2_ratio)
        y1_d = display_height * min(issue.y1_ratio, issue.y2_ratio)
        x2_d = display_width * max(issue.x1_ratio, issue.x2_ratio)
        y2_d = display_height * max(issue.y1_ratio, issue.y2_ratio)
        ux1, uy1 = to_user(x1_d, y1_d)
        ux2, uy2 = to_user(x2_d, y2_d)
        canvas.rect(min(ux1, ux2), min(uy1, uy2),
                    abs(ux2 - ux1), abs(uy2 - uy1), stroke=1, fill=0)
        label_x, label_y = to_user(x1_d + 3, max(y1_d - 3, 8))
    elif issue.x_ratio is not None and issue.y_ratio is not None:
        cx_d = display_width * issue.x_ratio
        cy_d = display_height * issue.y_ratio
        cx, cy = to_user(cx_d, cy_d)
        canvas.circle(cx, cy, 9, stroke=1, fill=0)
        label_x, label_y = to_user(cx_d + 12, max(cy_d - 12, 8))
    else:
        return

    canvas.setFont('Helvetica', 8)
    canvas.drawString(label_x, label_y, f'#{issue.pk}')


def add_issue_comment(user: User, issue: Issue, text: str):
    """Добавляет комментарий к замечанию с проверкой доступа и роли."""
    if not check_read_permission(user, issue.document):
        raise PermissionDenied('Нет доступа к этому замечанию')

    if not user.is_superuser:
        profile = getattr(user, 'userprofile', None)
        if profile is None or profile.role == 'viewer':
            raise PermissionDenied('Наблюдатели не могут комментировать')

    text = (text or '').strip()
    if not text:
        return None
    comment = IssueComment.objects.create(
        issue=issue,
        author=user,
        text=text,
    )
    notify_issue_commented(issue, user)
    return comment


def delete_issue_crop(user: User, issue: Issue) -> Issue:
    """Удаляет прикреплённый маркап замечания с проверкой прав."""
    if not check_read_permission(user, issue.document):
        raise PermissionDenied('Нет доступа')

    profile = getattr(user, 'userprofile', None)
    is_admin = profile is not None and profile.role == 'admin'
    if not (
        user.is_superuser
        or issue.author_id == user.pk
        or is_admin
    ):
        raise PermissionDenied('Нет прав на удаление маркапа')

    if issue.crop_image:
        issue.crop_image.delete(save=False)
        issue.crop_image = None
        issue.save(update_fields=['crop_image'])
    return issue


@transaction.atomic
def create_project_from_template(
    company: Company,
    code: str,
    name: str,
    customer_id: int | None,
    gip: User | None,
    created_by: User | None,
    template_key: str | None = None,
    base_code: str = '',
    stage: str | None = None,
    object_type: str | None = None,
    deploy_scope: str = 'rd',
) -> Project:
    """Создаёт проект и, при необходимости, разделы/папки из шаблона.

    Если template_key пуст и object_type указан — разворачиваются пресеты
    PRESETS по deploy_scope: 'pd' — П-пресет, 'rd' — РД-пресет,
    'full' — оба (П под ПД, РД под РД). stage проекта: 'pd' → П, иначе РД.
    Если object_type не указан — прежний путь только по template_key.
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f"Неизвестный deploy_scope: {deploy_scope!r}")
    actor = created_by or gip
    if actor is None:
        raise ValueError("Не указан создатель проекта")
    if not can_create_project(actor):
        raise PermissionDenied("Нет прав на создание проекта")

    if stage is None:
        stage = Project.STAGE_P if deploy_scope == 'pd' else Project.STAGE_RD

    project = create_project(
        company=company,
        code=code,
        name=name,
        customer_id=customer_id,
        gip=gip,
        created_by=created_by,
        base_code=base_code,
        stage=stage,
        object_type=object_type,
    )
    stored_template_key = template_key or ''
    if project.template_key != stored_template_key:
        project.template_key = stored_template_key
        project.save(update_fields=['template_key'])
    if gip is not None:
        ProjectMembership.objects.get_or_create(
            project=project,
            user=gip,
            defaults={'role_in_project': 'gip'},
        )
    if getattr(project, '_restored_from_trash', False):
        # Старый проект восстановлен вместе с существующей структурой;
        # повторно шаблон не разворачиваем, чтобы не создавать дубликаты.
        return project
    template = PROJECT_TEMPLATES.get(template_key)

    # Легаси-шаблон: сохраняем прежнюю структуру разделов/папок.
    if template_key == 'residential' and template is not None:
        sections = {}
        for index, section_data in enumerate(template.get('sections', []), start=1):
            section = create_section(
                project,
                section_data['code'],
                section_data['name'],
                index,
                user=actor,
                force=True,
            )
            sections[section.code] = section

        for folder_data in template.get('folders', []):
            section = sections.get(folder_data.get('section_code'))
            if section is None:
                continue
            create_folder(
                actor,
                project,
                folder_data['name'],
                section=section,
                code=folder_data.get('code', ''),
                force=True,
            )

        return project

    # Любой новый проект получает 4 корневые суперпапки.
    if template is None:
        if object_type:
            _populate_presets(project, actor, deploy_scope)
        else:
            _ensure_root_superfolders(project, actor)
        return project

    _populate_project_template(project, template, actor)
    return project


PRESET_SCOPES = ('pd', 'rd', 'full')
_PRESET_STAGES_BY_SCOPE = {
    'pd': (Project.STAGE_P,),
    'rd': (Project.STAGE_RD,),
    'full': (Project.STAGE_P, Project.STAGE_RD),
}


def _strip_sub_prefix(name: str) -> str:
    """«Подраздел 5.3. Система водоотведения» → «Система водоотведения»."""
    return re.sub(r'^Подраздел\s+\d+\.\d+\.\s*', '', (name or '').strip())


_RE_SECTION_PREFIX = re.compile(r'^Раздел\s+\d+\.\s*')


def pd_volume_name(k: int, section_name: str) -> str:
    """Имя ПД-тома: «Часть {K}. {имя раздела без префикса «Раздел N. »}».

    Единая формула для пресетного пути и подсказки в форме создания папки.
    """
    title = _RE_SECTION_PREFIX.sub('', (section_name or '').strip()).strip()
    return f'Часть {k}. {title}'


def _populate_presets(project: Project, actor: User, deploy_scope: str) -> None:
    """Разворачивает пресеты PRESETS[(stage, object_type)] по deploy_scope.

    Для каждой стадии из области — свой пресет в своей корневой папке
    (ПД для П, РД для РД). Разделы создаются только при отсутствии
    (get_or_create), переименования существующих разделов не выполняются.
    Пресет РД с кодом, уже созданным пресетом П (например, ЭОМ), не дублирует
    раздел: коды уникальны в проекте.
    """
    superfolders = _ensure_root_superfolders(project, actor)
    _create_ird_structure(project, actor, superfolders)
    common = _get_or_create_common_section(project)

    for stage in _PRESET_STAGES_BY_SCOPE[deploy_scope]:
        preset = PRESETS[(stage, project.object_type)]
        root = superfolders['PD' if stage == Project.STAGE_P else 'RD']
        sections: dict[str, Section] = {}
        for index, item in enumerate(preset, start=1):
            mark = item['mark']
            section_obj, _ = Section.objects.get_or_create(
                project=project,
                code=mark,
                defaults={'name': item['name'], 'order': index},
            )
            sections[mark] = section_obj
        # Заполняем full_code только у разделов без шифра: существующие не трогаем.
        for section in project.sections.filter(full_code=''):
            section.full_code = generate_gost_code(project.base_code, section.code)
            section.save(update_fields=['full_code'])
        prefix = _code_prefix(project)
        for item in preset:
            mark = item['mark']
            section_obj = sections.get(mark, common)
            if stage == Project.STAGE_P and item.get('subsections'):
                # ИОС-ветка — копия из _create_pd_structure (сведение на волне 1).
                section_folder = _ensure_preset_folder(
                    actor,
                    project,
                    name=item['name'],
                    section=section_obj,
                    parent=root,
                )
                # Схема (решение владельца): подраздел 5.N → {base}-ИОС{N},
                # том → {base}-ИОС{N}.K. Схема ИОС1.{N} старого пути — дефект,
                # в пресетный путь не переносится.
                # Подраздел без шифра (code=''); шифр несёт только том {base}-ИОС{N}.K.
                for subsection in item['subsections']:
                    sub_number = subsection['number'].split('.')[-1]
                    sub_code = f'{prefix}ИОС{sub_number}'
                    sub_folder = _ensure_preset_folder(
                        actor,
                        project,
                        name=subsection['name'],
                        section=section_obj,
                        parent=section_folder,
                    )
                    sub_name = _strip_sub_prefix(subsection['name'])
                    _ensure_preset_folder(
                        actor,
                        project,
                        name=f'Часть 1. {sub_name}',
                        section=section_obj,
                        parent=sub_folder,
                        code=f'{sub_code}.1',
                    )
                continue
            if stage == Project.STAGE_P:
                # ПД-марка без подразделов: папка марки + том «Часть 1. {раздел}» (МИКРО-2, МИКРО-7).
                _deploy_mark_folder(
                    project,
                    actor,
                    parent=root,
                    section_obj=section_obj,
                    name=item['name'],
                    child_name=pd_volume_name(1, item['name']),
                    child_mark_code=f'{prefix}{mark}1',
                )
                continue
            # РД-марка: комплект {prefix}{mark}1; имя комплекта — «Комплект {код}» (МИКРО-5).
            _deploy_mark_folder(
                project,
                actor,
                parent=root,
                section_obj=section_obj,
                name=item['name'],
                child_name=f'Комплект {mark}1',
                child_mark_code=f'{prefix}{mark}1',
            )


def _ensure_preset_folder(
    actor: User,
    project: Project,
    *,
    name: str,
    section: Section | None,
    parent: Folder,
    code: str = '',
) -> Folder:
    """Возвращает живую папку с тем же именем или шифром под parent, иначе создаёт.

    Идемпотентность пресетного пути: повторный вызов не дублирует папку и не
    переименовывает существующую. Совпадение по шифру нужно, чтобы не упасть
    на уникальности кода, если том переименован вручную.
    """
    lookup = Q(name=name)
    if code:
        lookup |= Q(code=code)
    existing = (
        Folder.objects.filter(project=project, parent=parent, is_deleted=False)
        .filter(lookup)
        .order_by('pk')
        .first()
    )
    if existing is not None:
        return existing
    return create_folder(
        actor,
        project,
        name=name,
        section=section,
        parent=parent,
        code=code,
        force=True,
    )


def _deploy_mark_folder(
    project: Project,
    actor: User,
    parent: Folder,
    section_obj: Section,
    name: str,
    child_name: str,
    child_mark_code: str,
) -> Folder:
    """Идемпотентный аналог _create_mark_folder для пресетного пути."""
    mark_folder = _ensure_preset_folder(
        actor,
        project,
        name=name,
        section=section_obj,
        parent=parent,
    )
    _ensure_preset_folder(
        actor,
        project,
        name=child_name,
        section=section_obj,
        parent=mark_folder,
        code=child_mark_code,
    )
    return mark_folder


def deploy_preset_to_project(
    actor: User,
    project: Project,
    deploy_scope: str,
) -> list[dict]:
    """Разворачивает пресет (stage, object_type) в существующий проект.

    deploy_scope: 'pd' — только ПД, 'rd' — только РД, 'full' — ПД и РД.
    Только создаёт недостающее: существующие разделы и папки не переименовываются
    и не дублируются, повторный вызов на том же проекте возвращает пустой список.
    Возвращает список созданных сущностей (для лога): dict с ключами
    type ('section' | 'folder'), id, code, name, full_code.
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f"Неизвестный deploy_scope: {deploy_scope!r}")
    if not can_edit_project(actor, project):
        raise PermissionDenied("Нет прав на изменение структуры проекта")
    if project.is_deleted:
        raise ValueError("Проект находится в корзине")
    if not project.object_type:
        raise ValueError("У проекта не указан тип объекта (object_type)")
    for stage in _PRESET_STAGES_BY_SCOPE[deploy_scope]:
        if (stage, project.object_type) not in PRESETS:
            raise ValueError(
                f"Нет пресета для стадии {stage} и типа {project.object_type}"
            )

    with transaction.atomic():
        folder_ids_before = set(
            Folder.objects.filter(project=project).values_list('pk', flat=True)
        )
        section_ids_before = set(
            Section.objects.filter(project=project).values_list('pk', flat=True)
        )
        _populate_presets(project, actor, deploy_scope)

        created: list[dict] = []
        new_sections = Section.objects.filter(project=project).exclude(
            pk__in=section_ids_before,
        ).order_by('pk')
        for section in new_sections:
            created.append({
                'type': 'section',
                'id': section.pk,
                'code': section.code,
                'name': section.name,
                'full_code': section.full_code,
            })
        new_folders = Folder.objects.filter(project=project).exclude(
            pk__in=folder_ids_before,
        ).order_by('pk')
        for folder in new_folders:
            created.append({
                'type': 'folder',
                'id': folder.pk,
                'code': folder.code,
                'name': folder.name,
                'full_code': folder.full_code,
            })

    logger.info(
        "Preset deploy scope=%s project=%s created=%d",
        deploy_scope, project.pk, len(created),
    )
    return created


def get_company_members(company: Company):
    """Все профили пользователей компании."""
    return UserProfile.objects.filter(company=company).select_related('user')


def _is_company_admin(actor: User) -> bool:
    if actor.is_superuser:
        return True
    # Сброс кэша user.userprofile: к этому моменту роль актёра могла быть
    # изменена (update_or_create в Панели управления кэширует старый профиль).
    _clear_profile_cache(actor)
    profile = getattr(actor, 'userprofile', None)
    return profile is not None and profile.role == 'admin'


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


FEEDBACK_SCREENSHOT_MAX_SIZE = 10 * 1024 * 1024
FEEDBACK_SCREENSHOT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
FEEDBACK_SCREENSHOT_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
FEEDBACK_ADMIN_COMMENT_MAX_LENGTH = 2000
# Аудит-5, волна 2 (W2-3): защита от спама через модалку обратной связи.
FEEDBACK_SUBMIT_RATE_LIMIT = 10
FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS = 60 * 60


class FeedbackRateLimited(Exception):
    """Превышен лимит отправок обратной связи (HTTP 429 на уровне вьюхи)."""

    def __init__(self, retry_after: int):
        self.retry_after = max(1, int(retry_after))
        super().__init__(
            "Слишком много обращений за короткое время. Попробуйте позже."
        )


def _check_feedback_rate_limit(user) -> None:
    """Ограничивает число сохранённых обращений пользователя за окно.

    Считаем именно созданные записи Feedback, а не попытки: это защищает
    от спама в БД, не наказывает за опечатки в форме и не требует
    внешнего кэша (лимит остаётся корректным при нескольких воркерах).
    """
    limit = int(
        getattr(settings, "FEEDBACK_SUBMIT_RATE_LIMIT", FEEDBACK_SUBMIT_RATE_LIMIT)
    )
    window = int(
        getattr(
            settings,
            "FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS",
            FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS,
        )
    )
    if limit <= 0 or window <= 0 or not getattr(user, "pk", None):
        return

    since = timezone.now() - timedelta(seconds=window)
    aggregate = Feedback.objects.filter(
        author=user, created_at__gte=since
    ).aggregate(count=Count("pk"), oldest=Min("created_at"))
    if aggregate["count"] < limit:
        return

    oldest = aggregate["oldest"]
    if oldest is None:
        retry_after = window
    else:
        retry_after = (
            oldest + timedelta(seconds=window) - timezone.now()
        ).total_seconds()
    raise FeedbackRateLimited(retry_after)


def _notify_feedback_status_changed(feedback, actor, old_status: str) -> None:
    """Сообщает автору обратной связи о смене статуса по email.

    In-app Notification завязан на Issue/Document и не подходит для
    Feedback; у автора обращения нет админского экрана обратной связи.
    Ошибка отправки не должна откатывать смену статуса.
    """
    author = feedback.author
    if author is None or author.pk == getattr(actor, "pk", None):
        return

    recipient_email = (author.email or feedback.contact_email or "").strip()
    if not recipient_email:
        return

    old_label = Feedback.Status(old_status).label
    new_label = feedback.get_status_display()
    subject = f"Обратная связь #{feedback.pk}: статус изменён"
    lines = [
        "Здравствуйте!",
        "",
        (
            "Статус вашего обращения "
            f"от {feedback.created_at:%d.%m.%Y} изменён: "
            f"{old_label} → {new_label}."
        ),
    ]
    if feedback.admin_comment:
        lines += ["", f"Комментарий: {feedback.admin_comment}"]
    if feedback.page_url:
        lines += ["", f"Страница: {feedback.page_url}"]

    try:
        from storage.tasks import send_notification_email

        send_notification_email.delay(
            recipient_email,
            subject,
            "\n".join(lines),
        )
    except Exception:  # noqa: BLE001 — статус важнее письма
        logger.exception(
            "Не удалось отправить email автору обратной связи #%s",
            feedback.pk,
        )


def _resolve_feedback_company(user, company):
    """Определяет компанию для обратной связи.

    Superuser без профиля/компании привязывается к первой компании или
    к новой «Stream-CAD». Обычный пользователь без компании получает
    понятную ValidationError.
    """
    profile = getattr(user, "userprofile", None)

    if user.is_superuser:
        if company is None:
            if profile is not None and profile.company_id is not None:
                company = profile.company
            else:
                company = Company.objects.order_by("pk").first()
                if company is None:
                    company, _ = Company.objects.get_or_create(
                        name="Stream-CAD"
                    )

        if profile is None:
            UserProfile.objects.create(
                user=user,
                company=company,
                role="admin",
            )
        elif profile.company_id is None:
            profile.company = company
            profile.save(update_fields=["company"])
        elif profile.company_id != company.pk:
            raise PermissionDenied("Пользователь не привязан к этой компании")

        return company

    if profile is None or profile.company_id is None:
        raise ValidationError(
            "У вас не указана компания. Обратитесь к администратору."
        )
    if company is None:
        return profile.company
    if profile.company_id != company.pk:
        raise PermissionDenied("Пользователь не привязан к этой компании")
    return company


def submit_feedback(
    user,
    company,
    message: str,
    category: str = "BUG",
    page_url: str = "",
    contact_email: str = "",
    screenshot=None,
    file_storage=None,
) -> Feedback:
    """Создаёт запись обратной связи от пользователя.

    Скриншот сохраняется через FileStorage-порт: адаптер передаёт view,
    по умолчанию используется Django default_storage.
    """
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Отправить обратную связь может только пользователь")

    company = _resolve_feedback_company(user, company)
    _check_feedback_rate_limit(user)

    message = (message or "").strip()
    if not message:
        raise ValidationError({"message": "Сообщение не может быть пустым"})
    if len(message) > 5000:
        raise ValidationError(
            {"message": "Сообщение не может быть длиннее 5000 символов"}
        )

    category = category or Feedback.Category.BUG
    if category not in Feedback.Category.values:
        raise ValidationError({"category": "Неверная категория обратной связи"})

    page_url = (page_url or "").strip()
    if len(page_url) > 500:
        raise ValidationError(
            {"page_url": "URL страницы не может быть длиннее 500 символов"}
        )

    contact_email = (contact_email or "").strip() or (user.email or "").strip()
    if contact_email:
        try:
            validate_email(contact_email)
        except ValidationError as exc:
            raise ValidationError({"contact_email": exc.messages}) from exc

    feedback = Feedback(
        company=company,
        author=user,
        category=category,
        message=message,
        page_url=page_url,
        contact_email=contact_email,
    )

    saved_path = None
    if screenshot is not None:
        size = getattr(screenshot, "size", 0) or 0
        if size > FEEDBACK_SCREENSHOT_MAX_SIZE:
            raise ValidationError(
                {"screenshot": "Скриншот не должен превышать 10 МБ"}
            )

        content_type = (
            getattr(screenshot, "content_type", "") or ""
        ).split(";", 1)[0].strip().lower()
        original_name = getattr(screenshot, "name", "") or ""
        original_ext = (
            original_name.rsplit(".", 1)[-1].lower()
            if "." in original_name
            else ""
        )

        if content_type:
            extension = FEEDBACK_SCREENSHOT_TYPES.get(content_type)
        else:
            extension = original_ext
            if extension not in FEEDBACK_SCREENSHOT_EXTENSIONS:
                extension = None

        if extension is None:
            raise ValidationError(
                {"screenshot": "Допустимы только JPEG, PNG, WebP"}
            )
        if extension == "jpeg":
            extension = "jpg"

        # Спринт 7: content_type приходит от клиента и подделывается —
        # проверяем, что байты действительно являются изображением.
        try:
            screenshot.open("rb")
            screenshot.seek(0)
        except (AttributeError, OSError):
            pass
        try:
            with Image.open(screenshot) as _img:
                _img.verify()
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ValidationError(
                {"screenshot": "Файл не является корректным изображением"}
            ) from exc
        finally:
            try:
                screenshot.seek(0)
            except (AttributeError, OSError):
                pass

        storage = file_storage or default_storage
        upload_to = Feedback._meta.get_field("screenshot").upload_to
        if isinstance(upload_to, str):
            folder = timezone.now().strftime(upload_to)
        else:
            folder = f"feedback/screenshots/{timezone.now():%Y/%m}/"
        path = f"{folder}{uuid.uuid4().hex}.{extension}"
        saved_path = storage.save(path, screenshot)
        feedback.screenshot.name = saved_path
        feedback.screenshot._committed = True

    try:
        feedback.save()
    except Exception:
        if saved_path is not None:
            storage.delete(saved_path)
        raise

    return feedback


def list_feedback(
    user,
    company,
    status: str | None = None,
    category: str | None = None,
):
    """Возвращает обратную связь компании для администратора или superuser."""
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Нет доступа к обратной связи")

    if not user.is_superuser:
        profile = getattr(user, "userprofile", None)
        if (
            company is None
            or profile is None
            or profile.role != "admin"
            or profile.company_id != company.pk
        ):
            raise PermissionDenied("Нет доступа к обратной связи")

    if company is None:
        raise PermissionDenied("Компания не указана")

    queryset = (
        Feedback.objects.filter(company=company)
        .select_related("author")
        .order_by("-created_at")
    )

    if status is not None:
        if status not in Feedback.Status.values:
            raise ValidationError({"status": "Неверный статус обратной связи"})
        queryset = queryset.filter(status=status)

    if category is not None:
        if category not in Feedback.Category.values:
            raise ValidationError({"category": "Неверная категория обратной связи"})
        queryset = queryset.filter(category=category)

    return queryset


def update_feedback_status(
    user,
    feedback,
    new_status: str,
    admin_comment: str | None = None,
) -> Feedback:
    """Меняет статус обратной связи и, при необходимости, комментарий админа.

    ``admin_comment=None`` — комментарий не трогаем (быстрая смена статуса);
    ``admin_comment=""`` — очищаем комментарий;
    непустая строка — заменяем комментарий.
    """
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Нет доступа к обратной связи")

    if not user.is_superuser:
        profile = getattr(user, "userprofile", None)
        if (
            profile is None
            or profile.role != "admin"
            or profile.company_id != feedback.company_id
        ):
            raise PermissionDenied("Нет доступа к обратной связи")

    if new_status not in Feedback.Status.values:
        raise ValidationError({"status": "Неверный статус обратной связи"})

    if admin_comment is None:
        comment = None
    else:
        comment = admin_comment.strip()
        if len(comment) > FEEDBACK_ADMIN_COMMENT_MAX_LENGTH:
            raise ValidationError(
                {
                    "admin_comment": (
                        "Комментарий не может быть длиннее "
                        f"{FEEDBACK_ADMIN_COMMENT_MAX_LENGTH} символов"
                    )
                }
            )

    old_status = feedback.status
    feedback.status = new_status
    update_fields = ["status", "updated_at"]
    if comment is not None:
        feedback.admin_comment = comment
        update_fields.append("admin_comment")
    feedback.save(update_fields=update_fields)
    if old_status != feedback.status:
        _notify_feedback_status_changed(feedback, user, old_status)
    return feedback


def _check_api_token_admin(user: User, company: Company | None) -> None:
    """Проверяет право управлять API-токенами компании."""
    if user is None or not user.is_authenticated:
        raise PermissionDenied("Нет доступа к API-токенам")
    if company is None:
        raise PermissionDenied("Компания не указана")
    if user.is_superuser:
        return
    profile = getattr(user, "userprofile", None)
    if (
        profile is None
        or profile.role != "admin"
        or profile.company_id != company.pk
    ):
        raise PermissionDenied("Нет доступа к API-токенам")


def create_api_token(
    user: User,
    company: Company,
    name: str,
    scopes: list[str],
    expires_at=None,
):
    """Создаёт API-токен. Возвращает (ApiToken, raw_token).

    raw_token показывается пользователю ОДИН РАЗ, в БД хранится только хэш.
    Доступ: admin компании / superuser. scopes — валидные значения ApiToken.Scope.
    """
    import hashlib
    import secrets

    from external_api.models import ApiToken

    _check_api_token_admin(user, company)

    name = (name or "").strip()
    if not name:
        raise ValidationError({"name": "Название токена обязательно"})
    if len(name) > 100:
        raise ValidationError(
            {"name": "Название токена не может быть длиннее 100 символов"}
        )

    if isinstance(scopes, str):
        scopes = [scopes]
    normalized_scopes = []
    for scope in scopes or []:
        scope = (scope or "").strip()
        if scope and scope not in normalized_scopes:
            normalized_scopes.append(scope)
    if not normalized_scopes:
        raise ValidationError({"scopes": "Выберите хотя бы один scope"})
    invalid = [
        scope
        for scope in normalized_scopes
        if scope not in ApiToken.Scope.values
    ]
    if invalid:
        raise ValidationError({"scopes": "Неверные scopes"})

    if expires_at is not None:
        if timezone.is_naive(expires_at):
            expires_at = timezone.make_aware(expires_at)
        if expires_at <= timezone.now():
            raise ValidationError(
                {"expires_at": "Срок действия должен быть в будущем"}
            )

    raw_token = secrets.token_urlsafe(48)
    token = ApiToken.objects.create(
        company=company,
        name=name,
        token_prefix=raw_token[:8],
        token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
        scopes=normalized_scopes,
        expires_at=expires_at,
        created_by=user,
    )
    return token, raw_token


def revoke_api_token(user: User, token) -> None:
    """Отзывает токен (is_active=False). Доступ: admin компании / superuser."""
    from external_api.models import ApiToken

    if not isinstance(token, ApiToken):
        raise ValidationError({"token": "Неверный токен"})
    _check_api_token_admin(user, token.company)
    if token.is_active:
        token.is_active = False
        token.save(update_fields=["is_active"])


def list_api_tokens(user: User, company: Company):
    """Список токенов компании. Доступ: admin / superuser."""
    from external_api.models import ApiToken

    _check_api_token_admin(user, company)
    return (
        ApiToken.objects.filter(company=company)
        .select_related("created_by")
        .order_by("-created_at")
    )

def get_project_specifications(project: Project):
    """Спецификации проекта."""
    return Specification.objects.filter(project=project).order_by(
        "section_code", "code"
    )


def create_vor_items(user: User, project: Project, items: list[dict]) -> list[VorItem]:
    """Создаёт строки ВОР с проверкой прав и валидацией входных данных."""
    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Нет прав на создание ВОР")
    role = _user_role(user)
    allowed = (
        user.is_superuser
        or _is_project_gip(user, project)
        or (
            role == "admin"
            and _check_company_access(user, project.company_id)
        )
    )
    if not allowed:
        raise PermissionDenied("Нет прав на создание ВОР")

    prepared = []
    for index, item in enumerate(items):
        code = (item.get("code") or "").strip()
        name = (item.get("name") or "").strip()
        unit = (item.get("unit") or "").strip()
        section_code = (item.get("section_code") or "").strip()
        if not code:
            raise ValidationError({f"items[{index}].code": "Код обязателен"})
        if not name:
            raise ValidationError({f"items[{index}].name": "Название обязательно"})
        if not unit:
            raise ValidationError({f"items[{index}].unit": "Ед. изм. обязательна"})
        try:
            quantity = Decimal(str(item.get("quantity")))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError({
                f"items[{index}].quantity": "Количество должно быть числом",
            })
        if quantity <= 0:
            raise ValidationError({
                f"items[{index}].quantity": "Количество должно быть > 0",
            })
        prepared.append({
            "section_code": section_code,
            "code": code,
            "name": name,
            "unit": unit,
            "quantity": quantity,
        })

    with transaction.atomic():
        return [
            VorItem.objects.create(project=project, **item)
            for item in prepared
        ]


def sync_issues(user: User, project: Project, issues_data: list[dict]) -> list[Issue]:
    """Создаёт или обновляет замечания проекта по данным внешней системы.

    При наличии external_id сопоставление идёт по нему в рамках проекта.
    Без external_id используется прежний fallback: document + description.
    Статус обновляется через сервисный слой с проверкой ролей.
    """
    synced = []
    for index, item in enumerate(issues_data):
        document = Document.objects.filter(
            project=project,
            code=item["document_code"],
            is_deleted=False,
        ).first()
        if document is None:
            raise ValidationError({
                f"issues[{index}].document_code": (
                    "Документ с таким кодом не найден в проекте"
                ),
            })
        if not check_issue_permission(user, document):
            raise PermissionDenied(
                "Нет прав на синхронизацию замечаний к документу"
            )

        text = (item.get("issue_text") or "").strip()
        if not text:
            raise ValidationError({
                f"issues[{index}].issue_text": "Текст замечания обязателен",
            })

        status = item.get("status") or "NEW"
        external_id = (item.get("external_id") or "").strip() or None
        if external_id:
            issue = (
                Issue.objects.filter(
                    document__project=project,
                    external_id=external_id,
                )
                .order_by("-created_at")
                .first()
            )
        else:
            issue = (
                Issue.objects.filter(
                    document=document,
                    description=text,
                )
                .order_by("-created_at")
                .first()
            )

        if issue is None:
            issue = create_issue(
                user,
                document,
                text,
                page_number=item.get("page_number"),
                x_ratio=item.get("x_ratio"),
                y_ratio=item.get("y_ratio"),
            )
            if external_id:
                issue.external_id = external_id
                issue.save(update_fields=["external_id"])
        else:
            update_fields = []
            if issue.description != text:
                issue.description = text
                update_fields.append("description")
            if external_id and issue.external_id != external_id:
                issue.external_id = external_id
                update_fields.append("external_id")
            if issue.document_id != document.pk:
                issue.document = document
                issue.version = None
                update_fields.extend(["document", "version"])
            if item.get("page_number") is not None:
                issue.page_number = item["page_number"]
                issue.x_ratio = item["x_ratio"]
                issue.y_ratio = item["y_ratio"]
                update_fields.extend(
                    ["page_number", "x_ratio", "y_ratio"]
                )
            if update_fields:
                issue.save(update_fields=update_fields)
        if status != issue.status:
            issue = update_issue_status(user, issue, status)
        synced.append(issue)
    return synced


def get_pending_issues(project: Project):
    """Замечания проекта в открытых статусах (ACTIVE_ISSUE_STATUSES).

    Включает DISCUSSION: спор — открытое состояние, и внешний API
    (Витро-трекер) должен видеть его наравне с NEW/IN_PROGRESS/REJECTED.
    """
    return (
        Issue.objects.filter(
            document__project=project,
            document__is_deleted=False,
            status__in=ACTIVE_ISSUE_STATUSES,
        )
        .select_related("document", "assignee")
        .order_by("-created_at")
    )


# =====================================================================
# Модуль «Задания» (DesignTask) — Этап 2, спека
# docs/DESIGN_TASKS_SPEC.md v1.0, раздел 3. Модели — Этап 1 (models.py),
# UI — Этапы 3–4. Бизнес-логика заданий живёт ТОЛЬКО здесь.
# =====================================================================

# URL карточки задания. Роут появится на Этапе 3 (спека 4.3:
# /projects/<id>/tasks/<task_id>/); до тех пор ссылка в уведомлениях
# ведёт на этот канонический адрес.
def _design_task_url(task: DesignTask) -> str:
    return f'/projects/{task.project_id}/tasks/{task.pk}/'


def _is_project_gip(user: User, project: Project) -> bool:
    """ГИП именно этого проекта: членство в составе с ролью gip.

    UserProfile.role == 'gip' сам по себе права на чужой проект не даёт —
    в отличие от роли 'admin', которая глобальна.
    """
    if user.is_superuser:
        return True
    # all() при prefetch_related('memberships') читает кэш без запроса.
    return any(m.user_id == user.pk and m.role_in_project == 'gip'
               for m in project.memberships.all())


def _project_gip_user_id(project: Project) -> int | None:
    """user_id действующего ГИП проекта из состава (кэш prefetch, без запроса)."""
    gips = [m for m in project.memberships.all() if m.role_in_project == 'gip']
    if not gips:
        return None
    return max(gips, key=lambda m: m.pk).user_id


def _project_gip_user(project: Project) -> User | None:
    """Действующий ГИП проекта из состава (для уведомлений и маршрутизации)."""
    return project.gip


def _is_project_admin(user: User, project: Project) -> bool:
    """Админ: superuser или глобальная роль admin в UserProfile."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.role == 'admin'


def _is_gip_or_admin(user: User, project: Project) -> bool:
    return _is_project_gip(user, project) or _is_project_admin(user, project)


def _is_task_participant(user: User, task: DesignTask) -> bool:
    """Участник задания: автор, исполнитель, ГИП проекта или админ."""
    if task.author_id == user.pk or task.assignee_id == user.pk:
        return True
    return _is_gip_or_admin(user, task.project)


def _is_project_participant(user: User | None, project: Project) -> bool:
    """Может ли пользователь получить уведомление по проекту (Этап 5).

    Граница доступа в СОД — компания (см. get_accessible_projects):
    участником проекта для уведомлений считается пользователь компании
    проекта, ГИП проекта или superuser. Пользователь другой компании или
    без профиля уведомлений не получает — уведомления не утекают за
    пределы проекта.
    """
    if user is None:
        return False
    if user.is_superuser or _is_project_gip(user, project):
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.company_id == project.company_id


def _notify_task(
    task: DesignTask,
    recipient: User | None,
    actor: User,
    message: str,
    verb: str = 'status_changed',
) -> None:
    """Уведомление по заданию через существующий Notification.

    Verb'ы DesignTask в Notification.VERB_CHOICES отсутствуют (модель
    issues не расширялась — Этап 2 не трогает существующие модели),
    поэтому используются ближайшие по смыслу: 'assigned' при выдаче,
    'status_changed' при переходах и напоминаниях. create_notification
    сам не шлёт уведомление актору и молча переживает ошибки; перед
    созданием проверяется принадлежность получателя проекту
    (_is_project_participant, Этап 5, безопасность).
    """
    if not _is_project_participant(recipient, task.project):
        return
    create_notification(
        recipient=recipient,
        actor=actor,
        verb=verb,
        project=task.project,
        message=message,
        url=_design_task_url(task),
    )


def _log_status_change(
    task: DesignTask,
    old_status: str,
    new_status: str,
    user: User,
    comment: str = '',
) -> None:
    DesignTaskStatusLog.objects.create(
        task=task,
        old_status=old_status,
        new_status=new_status,
        changed_by=user,
        comment=comment or '',
    )


def create_task(
    user: User,
    project: Project,
    source_section: Section,
    target_section: Section,
    title: str,
    description: str,
    due_date=None,
    assignee: User | None = None,
    template: TaskTemplate | None = None,
    priority: str = 'normal',
) -> DesignTask:
    """Создание задания со статусом DRAFT (спека 3, create_task).

    Права: user должен иметь write-доступ к source_section
    (check_write_permission) — инициатором может быть любой представитель
    отдела-источника, не обязательно ГИП. При template копируется
    чек-лист; если срок не задан — берётся template.default_duration_days.
    """
    if source_section.project_id != project.pk or target_section.project_id != project.pk:
        raise ValueError("Разделы должны принадлежать проекту задания")
    if not check_write_permission(user, source_section):
        raise PermissionDenied("Нет прав на выдачу задания от этого раздела")
    if priority not in DesignTask.Priority.values:
        raise ValueError(f"Неизвестный приоритет: {priority}")
    if assignee is not None and assignee.pk == user.pk:
        # Себе задание «через себя» — допустимо? Спека не запрещает;
        # автор одновременно исполнитель — не блокируем.
        pass

    with transaction.atomic():
        if due_date is None and template is not None:
            due_date = timezone.localdate() + timedelta(
                days=template.default_duration_days
            )
        task = DesignTask.objects.create(
            project=project,
            source_section=source_section,
            target_section=target_section,
            author=user,
            assignee=assignee,
            template=template,
            title=title,
            description=description,
            due_date=due_date,
            status=DesignTask.Status.DRAFT,
            priority=priority,
        )
        if template is not None and template.checklist:
            DesignTaskChecklistItem.objects.bulk_create(
                DesignTaskChecklistItem(task=task, text=str(item))
                for item in template.checklist
            )
    logger.info(
        "create_task: user=%s task=%s project=%s %s→%s template=%s",
        user.pk, task.pk, project.code,
        source_section.code, target_section.code,
        template.pk if template else None,
    )
    return task


def issue_task(user: User, task: DesignTask) -> DesignTask:
    """Выдача задания: DRAFT → ISSUED (спека 3, issue_task).

    Права: только author или gip/admin. Заполняет issued_at, пишет лог и
    уведомляет исполнителя.
    """
    if task.status != DesignTask.Status.DRAFT:
        raise ValueError("Выдать можно только задание в статусе DRAFT")
    if task.author_id != user.pk and not _is_gip_or_admin(user, task.project):
        raise PermissionDenied("Выдать задание может автор, ГИП или админ")

    old_status = task.status
    with transaction.atomic():
        task.status = DesignTask.Status.ISSUED
        task.issued_at = timezone.now()
        task.save(update_fields=['status', 'issued_at', 'updated_at'])
        _log_status_change(task, old_status, DesignTask.Status.ISSUED, user)
        if task.assignee is not None:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Вам выдано задание #{task.pk}: {task.title}',
                verb='assigned',
            )
    logger.info(
        "issue_task: user=%s task=%s assignee=%s",
        user.pk, task.pk, task.assignee_id,
    )
    return task


# Матрица переходов (спека 3): (old_status, new_status) → кто разрешён.
# Роли: A=assignee, AU=author, G=gip/admin. Условия (обязательный
# комментарий, output-attachment) проверяются отдельно.
_DESIGN_TASK_TRANSITIONS = {
    (DesignTask.Status.ISSUED, DesignTask.Status.IN_PROGRESS): {'A'},
    (DesignTask.Status.IN_PROGRESS, DesignTask.Status.ON_HOLD): {'A'},
    (DesignTask.Status.ON_HOLD, DesignTask.Status.IN_PROGRESS): {'A'},
    (DesignTask.Status.IN_PROGRESS, DesignTask.Status.COMPLETED): {'A'},
    (DesignTask.Status.COMPLETED, DesignTask.Status.REVIEW): {'AU', 'G'},
    (DesignTask.Status.REVIEW, DesignTask.Status.ACCEPTED): {'AU', 'G'},
    (DesignTask.Status.REVIEW, DesignTask.Status.RETURNED): {'AU', 'G'},
    (DesignTask.Status.RETURNED, DesignTask.Status.IN_PROGRESS): {'A'},
}

# Переходы «Любой → CANCELLED»: author/gip/admin, с комментарием.
# Терминальные статусы отменять нельзя: ACCEPTED уже закрыт заданием,
# CANCELLED — повторная отмена бессмысленна (интерпретация «Любой»,
# см. отчёт аудита).
_DESIGN_TASK_FINAL_STATUSES = {
    DesignTask.Status.ACCEPTED,
    DesignTask.Status.CANCELLED,
}

# Переходы, требующие непустого комментария (колонка «Условие» матрицы).
_COMMENT_REQUIRED = {
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.RETURNED,
    DesignTask.Status.CANCELLED,
}


def update_task_status(
    user: User,
    task: DesignTask,
    new_status: str,
    comment: str = '',
) -> DesignTask:
    """Смена статуса по матрице переходов (спека 3, update_task_status).

    Права — по матрице (assignee / author / gip / admin). Недопустимый
    переход или нарушенное условие → ValidationError; отсутствие прав →
    PermissionDenied. Каждый переход пишется в DesignTaskStatusLog;
    переходы уведомляют противоположную сторону (Этап 5): действия
    исполнителя (принято в работу, приостановлено, возобновлено,
    выполнено) видят автор/ГИП, действия автора/ГИПа (на проверку,
    доработка, принято, отмена) видит исполнитель (+ автор при отмене).
    """
    if new_status not in DesignTask.Status.values:
        raise ValueError(f"Неизвестный статус: {new_status}")
    if new_status == task.status:
        raise ValueError("Новый статус совпадает с текущим")

    old_status = task.status

    if new_status == DesignTask.Status.CANCELLED:
        if old_status in _DESIGN_TASK_FINAL_STATUSES:
            raise ValidationError(
                f"Нельзя отменить задание в статусе {old_status}"
            )
        if task.author_id != user.pk and not _is_gip_or_admin(user, task.project):
            raise PermissionDenied("Отменить задание может автор, ГИП или админ")
    else:
        allowed = _DESIGN_TASK_TRANSITIONS.get((old_status, new_status))
        if allowed is None:
            raise ValidationError(
                f"Переход {old_status} → {new_status} запрещён матрицей"
            )
        if not (
            ('A' in allowed and task.assignee_id == user.pk)
            or ('AU' in allowed and task.author_id == user.pk)
            or ('G' in allowed and _is_gip_or_admin(user, task.project))
        ):
            raise PermissionDenied(
                f"Переход {old_status} → {new_status} недоступен вашей роли"
            )

    comment = (comment or '').strip()
    if new_status in _COMMENT_REQUIRED and not comment:
        raise ValidationError(
            f"Переход в статус {new_status} требует комментария"
        )

    if (
        new_status == DesignTask.Status.COMPLETED
        and not task.attachments.filter(kind=DesignTaskAttachment.Kind.OUTPUT).exists()
    ):
        raise ValidationError(
            "Перед отметкой выполнения приложите результат (output)"
        )

    with transaction.atomic():
        task.status = new_status
        update_fields = ['status', 'updated_at']
        if new_status == DesignTask.Status.ACCEPTED:
            task.accepted_at = timezone.now()
            task.closed_by = user
            update_fields += ['accepted_at', 'closed_by']
        task.save(update_fields=update_fields)
        _log_status_change(task, old_status, new_status, user, comment)

        # Уведомления (Этап 5): ключевые переходы сообщают заинтересованной
        # стороне. Получатель — противоположная по роли сторона: действия
        # исполнителя видят автор/ГИП (create_notification не уведомляет
        # актора), действия автора/ГИПа видит исполнитель. Длинная причина
        # обрезается до 200 знаков (полный текст — в DesignTaskStatusLog).
        if new_status == DesignTask.Status.COMPLETED:
            for recipient in {task.author, _project_gip_user(task.project)} - {None, user}:
                _notify_task(
                    task,
                    recipient,
                    user,
                    f'Задание #{task.pk} ожидает проверки',
                )
        elif new_status == DesignTask.Status.IN_PROGRESS:
            # ISSUED → IN_PROGRESS («принято в работу») и
            # ON_HOLD → IN_PROGRESS («возобновлено») — оба делает
            # исполнитель, уведомляем автора и ГИПа.
            message = (
                f'Задание #{task.pk} принято в работу'
                if old_status == DesignTask.Status.ISSUED
                else f'Задание #{task.pk} возобновлено'
            )
            for recipient in {task.author, _project_gip_user(task.project)} - {None, user}:
                _notify_task(task, recipient, user, message)
        elif new_status == DesignTask.Status.ON_HOLD:
            for recipient in {task.author, _project_gip_user(task.project)} - {None, user}:
                _notify_task(
                    task,
                    recipient,
                    user,
                    f'Задание #{task.pk} приостановлено. '
                    f'Причина: {comment[:200]}',
                )
        elif new_status == DesignTask.Status.RETURNED:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Задание #{task.pk} возвращено на доработку. '
                f'Причина: {comment[:200]}',
            )
        elif new_status == DesignTask.Status.REVIEW:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Задание #{task.pk} отправлено на проверку',
            )
        elif new_status == DesignTask.Status.ACCEPTED:
            _notify_task(
                task,
                task.assignee,
                user,
                f'Задание #{task.pk} принято: {task.title}',
            )
        elif new_status == DesignTask.Status.CANCELLED:
            for recipient in {task.assignee, task.author} - {None, user}:
                _notify_task(
                    task,
                    recipient,
                    user,
                    f'Задание #{task.pk} отменено. Причина: {comment[:200]}',
                )

    logger.info(
        "update_task_status: user=%s task=%s %s→%s",
        user.pk, task.pk, old_status, new_status,
    )
    return task


def add_task_attachment(
    user: User,
    task: DesignTask,
    kind: str,
    document: Document | None = None,
    file=None,
) -> DesignTaskAttachment:
    """Вложение к заданию (спека 3, add_task_attachment).

    Права по kind: input — author или gip/admin (передача исходных
    данных), output — только assignee (результат, только в статусе
    IN_PROGRESS), comment — любые участники. Требуется хотя бы одно из
    document/file.
    """
    if kind not in DesignTaskAttachment.Kind.values:
        raise ValueError(f"Неизвестный тип вложения: {kind}")
    if document is None and file is None:
        raise ValidationError("Вложение требует документ или файл")

    is_gip_or_admin = _is_gip_or_admin(user, task.project)
    if kind == DesignTaskAttachment.Kind.INPUT:
        if task.author_id != user.pk and not is_gip_or_admin:
            raise PermissionDenied(
                "Входные данные добавляет автор задания, ГИП или админ"
            )
    elif kind == DesignTaskAttachment.Kind.OUTPUT:
        if task.assignee_id != user.pk:
            raise PermissionDenied("Результат добавляет только исполнитель")
        if task.status != DesignTask.Status.IN_PROGRESS:
            raise ValidationError(
                "Результат можно прикладывать только в статусе В работе"
            )
    else:  # comment
        if not _is_task_participant(user, task):
            raise PermissionDenied(
                "Комментарии оставляют только участники задания"
            )

    attachment = DesignTaskAttachment.objects.create(
        task=task,
        document=document,
        file=file,
        kind=kind,
        uploaded_by=user,
    )
    logger.info(
        "add_task_attachment: user=%s task=%s kind=%s attachment=%s",
        user.pk, task.pk, kind, attachment.pk,
    )
    return attachment


def toggle_checklist_item(
    user: User,
    item: DesignTaskChecklistItem,
) -> DesignTaskChecklistItem:
    """Отметка/снятие пункта чек-листа (спека 3, toggle_checklist_item).

    Права: только assignee или gip/admin. При выполнении фиксируются
    done_by/done_at; при снятии — сбрасываются.
    """
    task = item.task
    if task.assignee_id != user.pk and not _is_gip_or_admin(user, task.project):
        raise PermissionDenied("Чек-лист отмечает исполнитель, ГИП или админ")

    item.is_done = not item.is_done
    if item.is_done:
        item.done_by = user
        item.done_at = timezone.now()
    else:
        item.done_by = None
        item.done_at = None
    item.save(update_fields=['is_done', 'done_by', 'done_at'])
    logger.info(
        "toggle_checklist_item: user=%s item=%s is_done=%s",
        user.pk, item.pk, item.is_done,
    )
    return item


# Не-терминальные статусы заданий (спека 4.4, Этап 6): всё, кроме
# ACCEPTED / CANCELLED. Определяют «просрочено» в сводке ГИПа и состав
# открытых заданий в экспорте дашборда: «выполнено» (COMPLETED) и
# «возвращено» (RETURNED) тоже считаются незакрытыми — просрочка не
# исчезает от смены статуса (семантика сводки Этапа 2 сохранена;
# _NOT_CLOSED_TASK_STATUSES Этапа 5 не трогается — другой состав).
_NOT_TERMINAL_TASK_STATUSES = [
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
]


def task_summary_for_gip(project: Project) -> dict:
    """Сводка по заданиям проекта для дашборда ГИПа (спека 3, 4.4).

    overdue: due_date < сегодня и статус не в терминальных
    (ACCEPTED, CANCELLED) — см. _NOT_TERMINAL_TASK_STATUSES.
    awaiting_review: статус REVIEW.
    """
    today = timezone.localdate()
    queryset = DesignTask.objects.filter(project=project)
    by_status_counts = queryset.values('status').annotate(total=Count('id'))
    by_status = {row['status']: row['total'] for row in by_status_counts}
    return {
        'total': queryset.count(),
        'by_status': by_status,
        'overdue': queryset.filter(
            due_date__lt=today,
            status__in=_NOT_TERMINAL_TASK_STATUSES,
        ).count(),
        'on_hold': by_status.get(DesignTask.Status.ON_HOLD, 0),
        'awaiting_review': by_status.get(DesignTask.Status.REVIEW, 0),
    }


def tasks_requiring_attention(project: Project) -> list[DesignTask]:
    """Задания «Требуют внимания» для дашборда ГИПа (спека 4.4, Этап 6).

    Просроченные (due_date < сегодня, статус не-терминальный),
    ожидающие проверки (REVIEW), на уточнении (ON_HOLD) и задания,
    заблокированные активными замечаниями (blocking_issues__status__in
    ACTIVE_ISSUE_STATUSES). Один запрос с select_related, как в list_tasks
    (производительность); задание попадает в результат один раз —
    причина выбирается по приоритету overdue → blocked → review → on_hold.
    Сортировка: группа по приоритету причины, внутри группы due_date
    по возрастанию (без срока — в конец), затем pk.
    """
    from issues.models import Issue

    today = timezone.localdate()
    active_issue_statuses = ACTIVE_ISSUE_STATUSES
    rows = (
        DesignTask.objects.filter(project=project)
        .filter(
            Q(status__in=(
                DesignTask.Status.REVIEW,
                DesignTask.Status.ON_HOLD,
            ))
            | Q(due_date__lt=today,
                status__in=_NOT_TERMINAL_TASK_STATUSES)
            | Q(blocking_issues__status__in=active_issue_statuses)
        )
        .select_related(
            'project', 'source_section', 'target_section',
            'author', 'assignee', 'template',
        )
        .prefetch_related(
            Prefetch(
                'blocking_issues',
                queryset=Issue.objects.filter(status__in=active_issue_statuses),
                to_attr='_active_blocking',
            ),
        )
        .distinct()
    )
    reason_rank = {'overdue': 0, 'blocked': 1, 'review': 2, 'on_hold': 3}
    decorated = []
    for task in rows:
        is_overdue = bool(
            task.due_date
            and task.due_date < today
            and task.status in _NOT_TERMINAL_TASK_STATUSES
        )
        if is_overdue:
            reason = 'overdue'
        elif len(task._active_blocking) > 0:
            reason = 'blocked'
        elif task.status == DesignTask.Status.REVIEW:
            reason = 'review'
        else:
            reason = 'on_hold'
        task.is_overdue = is_overdue
        task.attention_reason = reason
        task.overdue_days = (today - task.due_date).days if is_overdue else 0
        decorated.append(
            (reason_rank[reason], task.due_date is None,
             task.due_date or today, task.pk, task)
        )
    decorated.sort(key=lambda row: row[:4])
    return [row[-1] for row in decorated]


def tasks_matrix_for_project(project: Project, today=None) -> dict:
    """Матрица заданий проекта: агрегированный статус по парам разделов.

    Источник — существующие DesignTask (К2): ноль новых моделей, ноль
    миграций. Оси — Section проекта без COMMON (прецедент
    get_sections_with_counts, :550–551), порядок (order, code). Ячейка
    показывает 7-статусную цепочку К1 (compute_cell_status) и четыре
    честных счётчика К3/Ф3.

    Запросы: один на оси + один GROUP BY по
    (source_section_id, target_section_id) — префикс индекса
    design_task_proj_src_tgt_idx (models.py:807–814).

    Права не проверяет: гейт — во вьюхе, как у task_summary_for_gip
    (прецедент views.py:1885–1888).
    """
    if today is None:
        today = timezone.localdate()

    sections = list(
        Section.objects.filter(project=project)
        .exclude(code='COMMON')
        .order_by('order', 'code')
    )
    section_ids = {section.pk for section in sections}

    not_cancelled = ~Q(status__in=CELL_CANCELLED_STATUSES)
    rows = (
        DesignTask.objects.filter(project=project)
        .values('source_section_id', 'target_section_id')
        .annotate(
            non_cancelled=Count('id', filter=not_cancelled),
            done=Count('id', filter=Q(status__in=CELL_DONE_STATUSES)),
            overdue=Count(
                'id',
                filter=Q(
                    due_date__lt=today,
                    status__in=CELL_OVERDUE_STATUSES,
                ),
            ),
            returned=Count('id', filter=Q(status__in=CELL_REWORK_STATUSES)),
            on_hold=Count('id', filter=Q(status__in=CELL_WAITING_INFO_STATUSES)),
            review=Count('id', filter=Q(status__in=CELL_REVIEW_STATUSES)),
            in_progress=Count('id', filter=Q(status__in=CELL_IN_PROGRESS_STATUSES)),
        )
    )

    cells = {}
    for row in rows:
        source_id = row['source_section_id']
        target_id = row['target_section_id']
        # Пары с разделом вне осей (COMMON) в решётку не попадают.
        if source_id not in section_ids or target_id not in section_ids:
            continue
        counters = {key: row[key] for key in COUNTER_KEYS}
        # Ячейка — dict (З2: без NamedTuple); в шаблоне работает и как
        # cell.status, и как cell['status'].
        # Служебные ключи — не для шаблона (внутренние счётчики правил 1/3/4/5):
        #   non_cancelled, returned, on_hold, review.
        # Отображаемых счётчиков ровно 4 (К3, план §3.2): total, in_progress, overdue, done.
        cells[(source_id, target_id)] = {
            'source_section_id': source_id,
            'target_section_id': target_id,
            'status': compute_cell_status(counters),
            'total': counters['non_cancelled'],
            'in_progress': counters['in_progress'],
            'overdue': counters['overdue'],
            'done': counters['done'],
            'non_cancelled': counters['non_cancelled'],
            'returned': counters['returned'],
            'on_hold': counters['on_hold'],
            'review': counters['review'],
        }

    return {'sections': sections, 'cells': cells, 'today': today}


def can_view_all_tasks(user: User, project: Project) -> bool:
    """Видит ли пользователь все задания проекта (спека 3, list_tasks 'all').

    Тонкая обёртка над _is_gip_or_admin — тот же предикат, что и
    PermissionDenied-гейт внутри list_tasks('all'). Нужна вкладке
    «Задания» (спека 4.1, Этап 3): сегмент-контрол «Все / Входящие /
    Исходящие» показывает сегмент «Все» только тем, кого сервис не
    отклонит, — UI и права не расходятся. Новая функция, существующие
    сервисы Этапа 2 не изменены.
    """
    return _is_gip_or_admin(user, project)


def list_tasks(
    project: Project,
    user: User,
    role_filter: str = 'all',
) -> QuerySet:
    """Список заданий проекта (спека 3, list_tasks).

    role_filter: 'incoming' — назначенные мне; 'outgoing' — созданные
    мной; 'all' — все задания (только gip/admin проекта, иначе
    PermissionDenied). Доступ к проекту обязателен для всех вариантов.
    """
    _ensure_project_access(user, project)
    if role_filter not in ('incoming', 'outgoing', 'all'):
        raise ValueError(f"Неизвестный role_filter: {role_filter}")
    if role_filter == 'all' and not _is_gip_or_admin(user, project):
        raise PermissionDenied(
            "Все задания проекта видит только ГИП или админ"
        )
    queryset = (
        DesignTask.objects.filter(project=project)
        .select_related(
            'project', 'source_section', 'target_section',
            'author', 'assignee', 'template',
        )
    )
    if role_filter == 'incoming':
        queryset = queryset.filter(assignee=user)
    elif role_filter == 'outgoing':
        queryset = queryset.filter(author=user)
    return queryset.order_by('-created_at')


# --- Этап 5: напоминания о сроках (Celery-задачи storage/tasks.py) ------

# Открытые статусы для напоминаний «срок скоро/сегодня» (спека Этап 5):
# ISSUED, IN_PROGRESS, ON_HOLD, REVIEW.
_OPEN_TASK_STATUSES = [
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.REVIEW,
]

# Не-терминальные статусы для напоминания о просрочке: всё, кроме
# COMPLETED / ACCEPTED / CANCELLED (черновик и «возвращено» тоже
# считаются незакрытыми — просрочка не исчезает от смены статуса).
_NOT_CLOSED_TASK_STATUSES = [
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
]


def _deadline_tasks(target_date, statuses, overdue: bool = False) -> QuerySet:
    """Выборка заданий для напоминаний — ОДИН запрос (производительность).

    select_related тянет проект (компания, ГИП), исполнителя и автора
    вместе с их профилями (компания нужна проверке участника), .only()
    ограничивает столбцы полями, которые реально читает рассылка.
    """
    queryset = DesignTask.objects.filter(status__in=statuses)
    queryset = (
        queryset.filter(due_date__lt=target_date)
        if overdue
        else queryset.filter(due_date=target_date)
    )
    return queryset.select_related(
        'project',
        'assignee', 'assignee__userprofile',
        'author', 'author__userprofile',
    ).prefetch_related(
        'project__memberships',
    ).only(
        'id', 'title', 'due_date',
        'project_id', 'project__id', 'project__company_id',
        'assignee_id', 'assignee__id', 'assignee__is_superuser',
        'assignee__userprofile__id', 'assignee__userprofile__company_id',
        'author_id', 'author__id', 'author__is_superuser',
        'author__userprofile__id', 'author__userprofile__company_id',
    )


def _reminder_recipients(task: DesignTask, include_author: bool) -> set[int]:
    """user_id получателей напоминания: исполнитель (просрочка — ещё автор и ГИП).

    Кандидаты-участники (исполнитель, автор) проверяются через
    _is_project_participant — уведомления не уходят за пределы проекта
    (спека Этап 5). ГИП берётся из состава и участник по определению,
    поэтому обязательный получатель просрочки всегда попадает в набор.
    """
    # Бюджет запросов — константа, от числа задач не зависит:
    # 1 (задания) + 1 (состав проекта, prefetch) + 1 (идемпотентность) +
    # 1 (bulk_create) = 4. Объекты пользователей состава не загружаются:
    # получатели — user_id; исполнитель и автор уже приходят из
    # select_related с профилями.
    candidates = {task.assignee_id: task.assignee}
    if include_author:
        candidates[task.author_id] = task.author
    recipient_ids = {
        user_id
        for user_id, user in candidates.items()
        if user_id is not None and _is_project_participant(user, task.project)
    }
    if include_author:
        gip_id = _project_gip_user_id(task.project)
        if gip_id is not None:
            recipient_ids.add(gip_id)
    return recipient_ids


def _send_task_deadline_notifications(tasks, today, recipients_of, message_of) -> int:
    """Массовая рассылка напоминаний с идемпотентностью и bulk_create.

    Идемпотентность (спека Этап 5): пара (recipient, url, message)
    уже встречалась СЕГОДНЯ → уведомление не дублируется. Ретрай
    Celery или повторный запуск beat в течение суток безопасны.
    Возвращает число созданных уведомлений.
    """
    tasks = list(tasks)
    if not tasks:
        return 0

    day_start = timezone.make_aware(datetime.combine(today, datetime.min.time()))
    url_set = {_design_task_url(task) for task in tasks}
    existing = set(
        Notification.objects.filter(
            url__in=url_set,
            created_at__gte=day_start,
        ).values_list('recipient_id', 'url', 'message')
    )

    rows = []
    for task in tasks:
        url = _design_task_url(task)
        message = message_of(task)[:300]
        for recipient_id in recipients_of(task):
            if (recipient_id, url, message) in existing:
                continue
            rows.append(Notification(
                recipient_id=recipient_id,
                actor=None,
                project_id=task.project_id,
                verb='status_changed',
                message=message,
                url=url,
            ))
    if rows:
        Notification.objects.bulk_create(rows)
    logger.info(
        "notify deadline batch: tasks=%s created=%s",
        len(tasks), len(rows),
    )
    return len(rows)


# =====================================================================
# RFI (Request For Information) — модуль Этапа R1
# =====================================================================

_RFI_STATUS_TRANSITIONS: dict[tuple[str, str], str] = {
    ('open', 'sent'): 'send',
    ('sent', 'answered'): 'answer',
    ('escalated', 'answered'): 'answer',
    ('answered', 'registered'): 'register',
    ('sent', 'escalated'): 'escalate',
    ('answered', 'escalated'): 'escalate',
    ('registered', 'closed'): 'close',
    ('escalated', 'closed'): 'close',
    ('open', 'closed'): 'close',
}

_RFI_CAN_CHANGE = frozenset({'author', 'assignee', 'gip', 'admin'})

_RFI_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    'send': frozenset({'author', 'assignee', 'gip', 'admin'}),
    'answer': frozenset({'author', 'assignee', 'gip', 'admin'}),
    'register': frozenset({'author', 'assignee', 'gip', 'admin'}),
    'escalate': frozenset({'assignee', 'gip', 'admin'}),
    'close': frozenset({'author', 'assignee', 'gip', 'admin'}),
}


def _rfi_check_can_change(rfi: RfiTask, user: User) -> bool:
    """Проверяет, может ли user изменять RFI (D5 — author/assignee/gip/admin)."""
    if user.is_superuser:
        return True
    if rfi.author_id == user.pk:
        return True
    if rfi.assignee_id == user.pk:
        return True
    if _is_gip_or_admin(user, rfi.project):
        return True
    return False


def _rfi_url(rfi: RfiTask) -> str:
    return f'/projects/{rfi.project_id}/rfis/{rfi.pk}/'


def _rfi_notify(
    rfi: RfiTask, recipient: User | None, actor: User, message: str,
    verb: str = 'status_changed',
) -> None:
    """Уведомление по RFI через существующий Notification (по образцу _notify_task)."""
    from issues.notify import create_notification

    if not _is_project_participant(recipient, rfi.project):
        return
    create_notification(
        recipient=recipient,
        actor=actor,
        verb=verb,
        project=rfi.project,
        message=message,
        url=_rfi_url(rfi),
    )


def _rfi_write_status_log(
    rfi: RfiTask, old_status: str, new_status: str, user: User, comment: str = '',
) -> None:
    RfiStatusLog.objects.create(
        rfi=rfi, old_status=old_status, new_status=new_status,
        changed_by=user, comment=comment or '',
    )


def _rfi_can_create(user: User, project: Project) -> bool:
    """Может ли user создавать RFI в проекте (D5)."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        return True
    membership = project.memberships.filter(
        user=user,
        role_in_project__in=('gip', 'developer', 'contractor'),
    ).exists()
    return membership


def _rfi_folder(project: Project) -> Folder | None:
    """Папка RFI в ИРД (существующая или None)."""
    return Folder.objects.filter(
        project=project, name='Запросы информации (RFI)', is_deleted=False,
    ).first()


def _rfi_project_access(user: User, project: Project) -> bool:
    """Проверяет доступ к RFI проекта: участник, ГИП или админ."""
    if user.is_superuser:
        return True
    if _is_gip_or_admin(user, project):
        return True
    return project.memberships.filter(user=user).exists()


def create_rfi(
    user: User,
    project: Project,
    subject: str,
    reason: str,
    assignee: User | None = None,
    rfi_due_date=None,
) -> RfiTask:
    """Создаёт RFI со статусом open."""
    if not _rfi_project_access(user, project):
        raise PermissionDenied("Нет доступа к проекту")
    if not _rfi_can_create(user, project):
        raise PermissionDenied("Нет прав на создание запроса информации")
    if not subject or not reason:
        raise ValueError("Тема и суть запроса обязательны")
    from django.db import IntegrityError

    assignee = assignee or project.gip
    for attempt in range(3):
        max_num = RfiTask.objects.filter(project=project).aggregate(
            max_num=Max('number'),
        )['max_num'] or 0
        try:
            rfi = RfiTask.objects.create(
                project=project, number=max_num + 1,
                subject=subject.strip(), reason=reason.strip(),
                author=user, assignee=assignee,
                rfi_due_date=rfi_due_date,
            )
        except IntegrityError:
            if attempt < 2:
                continue
            raise ValueError("Не удалось создать RFI (конфликт номера) — повторите")
        else:
            break
    _rfi_write_status_log(rfi, '', 'open', user)
    return rfi


def _rfi_do_transition(
    user: User, rfi: RfiTask, new_status: str, comment: str,
) -> RfiTask:
    """Общий каркас перехода: права, матрица, лог, таймстемп."""
    if not _rfi_project_access(user, rfi.project):
        raise PermissionDenied("Нет доступа к проекту")
    old_status = rfi.status
    action = _RFI_STATUS_TRANSITIONS.get((old_status, new_status))
    if action is None:
        raise ValueError(
            f"Переход {old_status} → {new_status} запрещён матрицей"
        )
    allowed_roles = _RFI_ALLOWED_TRANSITIONS[action]
    if not _rfi_check_can_change(rfi, user):
        raise PermissionDenied("Нет прав на изменение статуса этого запроса")
    user_roles = set()
    if user.is_superuser:
        user_roles.add('admin')
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        user_roles.add('admin')
    if rfi.author_id == user.pk:
        user_roles.add('author')
    if rfi.assignee_id == user.pk:
        user_roles.add('assignee')
    if _is_gip_or_admin(user, rfi.project):
        user_roles.add('gip')
    if not user_roles & allowed_roles:
        raise PermissionDenied("Нет прав на этот переход")
    rfi.status = new_status
    rfi.save(update_fields=['status', 'updated_at'])
    _rfi_write_status_log(rfi, old_status, new_status, user, comment)
    return rfi


def send_rfi(user: User, rfi: RfiTask, comment: str = '') -> RfiTask:
    """Переход open → sent: обязателен document_request."""
    if rfi.document_request_id is None:
        raise ValueError("Нельзя отправить запрос без файла запроса")
    rfi = _rfi_do_transition(user, rfi, 'sent', comment)
    rfi.sent_at = timezone.now()
    rfi.save(update_fields=['sent_at'])
    return rfi


def answer_rfi(user: User, rfi: RfiTask, comment: str = '') -> RfiTask:
    """Переход sent/escalated → answered."""
    rfi = _rfi_do_transition(user, rfi, 'answered', comment)
    rfi.answered_at = timezone.now()
    rfi.save(update_fields=['answered_at'])
    return rfi


def register_rfi_response(
    user: User, rfi: RfiTask, document: Document,
) -> RfiTask:
    """Переход answered → registered: привязка документа ответа."""
    if document.project_id != rfi.project_id:
        raise ValueError("Документ должен принадлежать тому же проекту")
    rfi = _rfi_do_transition(user, rfi, 'registered', '')
    rfi.document_response = document
    rfi.registered_at = timezone.now()
    rfi.save(update_fields=['document_response_id', 'registered_at'])
    return rfi


def escalate_rfi(user: User, rfi: RfiTask, comment: str = '') -> RfiTask:
    """Переход sent/answered → escalated."""
    rfi = _rfi_do_transition(user, rfi, 'escalated', comment)
    rfi.escalated_at = timezone.now()
    rfi.save(update_fields=['escalated_at'])
    return rfi


def close_rfi(user: User, rfi: RfiTask, comment: str = '') -> RfiTask:
    """Переход registered/escalated/open → closed."""
    if rfi.status == 'open' and not comment:
        raise ValueError("При отмене черновика запроса комментарий обязателен")
    rfi = _rfi_do_transition(user, rfi, 'closed', comment)
    rfi.closed_at = timezone.now()
    rfi.closed_by = user
    rfi.save(update_fields=['closed_at', 'closed_by'])
    return rfi


def get_or_create_rfi_folder(project: Project, actor: User) -> Folder:
    """Идемпотентное создание папки RFI под корневой ИРД."""
    existing = _rfi_folder(project)
    if existing is not None:
        return existing
    ird_root = Folder.objects.filter(
        project=project, parent__isnull=True,
        is_system_zone=False, is_deleted=False,
        name='Исходные данные (ИРД)',
    ).first()
    from storage.domain.models import Section

    common = Section.objects.filter(project=project, code='COMMON').first()
    folder = Folder.objects.create(
        project=project, parent=ird_root,
        section=common, name='Запросы информации (RFI)',
        zone='WIP', created_by=actor, is_system_zone=False,
    )
    return folder


def get_or_create_ird_subfolder(
    project: Project, actor: User, name: str,
) -> Folder:
    """Идемпотентно создаёт подпапку в «Прочие исходные данные» (ИРД).

    Используется базой знаний: документы стандартов сохраняются в
    соответствующую папку ИРД, а не «в корень» проекта.
    """
    common = _get_or_create_common_section(project)
    ird_root = Folder.objects.filter(
        project=project, parent__isnull=True,
        is_system_zone=False, is_deleted=False,
        name='Исходные данные (ИРД)',
    ).first()
    source_data = Folder.objects.filter(
        project=project, parent=ird_root, is_deleted=False,
        name='Прочие исходные данные',
    ).first()
    if source_data is None:
        source_data = Folder.objects.create(
            project=project, parent=ird_root, section=common,
            name='Прочие исходные данные', zone='WIP',
            created_by=actor, is_system_zone=False,
        )
    folder = Folder.objects.filter(
        project=project, parent=source_data, is_deleted=False,
        name=name,
    ).first()
    if folder is not None:
        return folder
    return Folder.objects.create(
        project=project, parent=source_data, section=common,
        name=name, zone='WIP', created_by=actor, is_system_zone=False,
    )


def upload_rfi_document(
    user: User, rfi: RfiTask, kind: str, file,
    name: str = '',
) -> Document:
    """Загружает документ запроса (kind=request) или ответа (kind=response) в папку RFI."""
    if kind not in ('request', 'response'):
        raise ValueError("kind должен быть 'request' или 'response'")
    if not _rfi_check_can_change(rfi, user):
        raise PermissionDenied("Нет прав на загрузку документов в этот RFI")
    folder = get_or_create_rfi_folder(rfi.project, user)
    from storage.domain.models import Section

    common = Section.objects.filter(project=rfi.project, code='COMMON').first()
    if common is None:
        raise ValueError("В проекте нет раздела COMMON")
    suffix = 'Запрос' if kind == 'request' else 'Ответ'
    doc_code = f'RFI-{rfi.number:02d}-{suffix}'
    doc_name = name or (
        f'RFI-{rfi.number:02d}: '
        f'{"Запрос" if kind == "request" else "Ответ Заказчика"}'
        f' — {rfi.subject[:80]}'
    )
    version = upload_document(
        user, rfi.project, common, code=doc_code, name=doc_name,
        doc_type='source_data', file=file, folder=folder,
        skip_section_write_check=True,
        skip_zone_check=True,
        reason_type='rfi',
        reason_object=rfi,
        reason_text=f'RFI №{rfi.number}: {suffix.lower()}',
    )
    doc = version.document
    if kind == 'request':
        RfiTask.objects.filter(pk=rfi.pk).update(document_request=doc)
        rfi.document_request = doc
    else:
        RfiTask.objects.filter(pk=rfi.pk).update(document_response=doc)
        rfi.document_response = doc
    return doc


def attach_rfi_document(
    user: User, rfi: RfiTask, kind: str, document: Document,
) -> RfiTask:
    """Привязывает уже существующий документ из папки RFI."""
    if kind not in ('request', 'response'):
        raise ValueError("kind должен быть 'request' или 'response'")
    if not _rfi_check_can_change(rfi, user):
        raise PermissionDenied("Нет прав на привязку документов к этому RFI")
    if document.project_id != rfi.project_id:
        raise ValueError("Документ должен принадлежать тому же проекту")
    folder = _rfi_folder(rfi.project)
    if folder is None or document.folder_id != folder.pk:
        raise ValueError("Документ должен находиться в папке RFI")
    if kind == 'request':
        rfi.document_request = document
    else:
        rfi.document_response = document
    rfi.save(update_fields=[
        'document_request_id' if kind == 'request' else 'document_response_id',
    ])
    return rfi


def list_rfis(
    project: Project, user: User, status_filter: list[str] | None = None,
) -> QuerySet:
    """Список RFI проекта с правами на чтение."""
    if not _rfi_project_access(user, project):
        raise PermissionDenied("Нет доступа к проекту")
    qs = RfiTask.objects.filter(project=project).select_related(
        'author', 'assignee', 'document_request', 'document_response',
    )
    if status_filter:
        qs = qs.filter(status__in=status_filter)
    return qs


def rfi_summary_for_gip(project: Project) -> dict[str, int]:
    """Сводка по RFI для Сводки ГИПа."""
    today = timezone.localdate()
    qs = RfiTask.objects.filter(project=project)
    total = qs.count()
    by_status = {s: qs.filter(status=s).count() for s, _ in RfiTask.STATUS_CHOICES}
    overdue = qs.filter(
        status__in=('sent', 'escalated'),
        rfi_due_date__lt=today,
    ).count()
    return {
        'total': total,
        'open': by_status.get('open', 0),
        'sent': by_status.get('sent', 0),
        'answered': by_status.get('answered', 0),
        'registered': by_status.get('registered', 0),
        'closed': by_status.get('closed', 0),
        'escalated': by_status.get('escalated', 0),
        'overdue': overdue,
    }


def rfis_requiring_attention(project: Project) -> list:
    """RFI для блока «Требуют внимания» на Сводке."""
    today = timezone.localdate()
    rfis = list(
        RfiTask.objects.filter(
            project=project,
            status__in=('sent', 'escalated'),
        ).select_related('author', 'assignee')
    )
    for rfi in rfis:
        rfi.is_overdue = bool(rfi.rfi_due_date and rfi.rfi_due_date < today)
        rfi.overdue_days = (
            (today - rfi.rfi_due_date).days
            if rfi.rfi_due_date and rfi.rfi_due_date < today
            else 0
        )
        if rfi.status == 'escalated':
            rfi.attention_reason = 'escalated'
        else:
            rfi.attention_reason = 'overdue_sent'
    rfis.sort(key=lambda r: (
        0 if r.status == 'escalated' else 1,
        r.rfi_due_date or today,
    ))
    return rfis


def escalate_overdue_rfis() -> int:
    """Автоэскалация просроченных sent-RFI (для beat)."""
    from django.db.models import F

    today = timezone.localdate()
    overdue = list(
        RfiTask.objects.filter(
            status='sent', rfi_due_date__lt=today,
        ).select_related('project').only(
            'pk', 'status', 'assignee_id', 'project_id',
        )
    )
    count = 0
    for rfi in overdue:
        try:
            actor = rfi.assignee or rfi.project.gip
            if actor is None:
                continue
            escalate_rfi(
                actor, rfi,
                comment='Автоэскалация: истёк срок ответа Заказчика',
            )
            count += 1
        except Exception:
            continue
    return count


def notify_tasks_due_soon() -> int:
    """Напоминание за 2 дня до срока (спека Этап 5, notify_task_due_soon).

    Статусы ISSUED/IN_PROGRESS/ON_HOLD/REVIEW, срок == сегодня+2.
    Получатель — исполнитель. Возвращает число созданных уведомлений.
    """
    today = timezone.localdate()
    tasks = _deadline_tasks(today + timedelta(days=2), _OPEN_TASK_STATUSES)
    return _send_task_deadline_notifications(
        tasks,
        today,
        recipients_of=lambda task: _reminder_recipients(task, include_author=False),
        message_of=lambda task: (
            f'Задание #{task.pk} «{task.title}»: срок через 2 дня '
            f'({task.due_date:%d.%m.%Y})'
        ),
    )


def notify_tasks_due_today() -> int:
    """Напоминание в день срока (спека Этап 5, notify_task_due_today).

    Те же открытые статусы, срок == сегодня. Получатель — исполнитель.
    """
    today = timezone.localdate()
    tasks = _deadline_tasks(today, _OPEN_TASK_STATUSES)
    return _send_task_deadline_notifications(
        tasks,
        today,
        recipients_of=lambda task: _reminder_recipients(task, include_author=False),
        message_of=lambda task: (
            f'Задание #{task.pk} «{task.title}»: срок истекает сегодня '
            f'({task.due_date:%d.%m.%Y})'
        ),
    )


def notify_tasks_overdue() -> int:
    """Напоминание о просрочке (спека Этап 5, notify_task_overdue).

    Срок < сегодня и статус ещё не COMPLETED/ACCEPTED/CANCELLED.
    Получатели — исполнитель, автор и ГИП (просрочка важна всем
    сторонам; автор и ГИП = source задания). Идемпотентность за сутки:
    beat запускает задачу раз в час, дубликаты в пределах дня не
    создаются.
    """
    today = timezone.localdate()
    tasks = _deadline_tasks(today, _NOT_CLOSED_TASK_STATUSES, overdue=True)
    return _send_task_deadline_notifications(
        tasks,
        today,
        recipients_of=lambda task: _reminder_recipients(task, include_author=True),
        message_of=lambda task: (
            f'Задание #{task.pk} «{task.title}»: просрочено, '
            f'срок был {task.due_date:%d.%m.%Y}'
        ),
    )


# =====================================================================
# Этап РВИ — разрешения на внесение изменений (SPEC 2.0, волна 4).
# Бизнес-логика РВИ живёт только здесь. Черновик редактирует ГИП;
# утверждает Руководитель организации либо ГИП, если ни один документ
# РВИ не находится в архиве. Нумерацию выдаёт реестр организации.
# =====================================================================


def _is_organization_manager(user: User | None, organization: Company) -> bool:
    """Руководитель организации: системная роль manager в этой компании."""
    if user is None or not user.is_authenticated:
        return False
    profile = getattr(user, 'userprofile', None)
    return bool(
        profile is not None
        and profile.role == 'manager'
        and profile.company_id == organization.pk
    )


def change_permission_requires_manager(permission: ChangePermission) -> bool:
    """Требуется ли Руководитель: хотя бы один документ РВИ в архиве."""
    return permission.document_links.filter(
        document__state=Document.STATE_ARCHIVED,
    ).exists()


def can_approve_change_permission(
    user: User | None,
    permission: ChangePermission,
) -> bool:
    """Кто утверждает РВИ — вычисляется в момент действия, не хранится.

    - документ РВИ в архиве → только Руководитель организации;
    - все документы вне архива → ГИП проекта или Руководитель;
    - черновик и утверждённое РВИ утверждать нельзя.
    """
    if user is None or not user.is_authenticated:
        return False
    if permission.status != ChangePermission.STATUS_DRAFT:
        return False
    if _is_organization_manager(user, permission.organization):
        return True
    if change_permission_requires_manager(permission):
        return False
    return _is_project_gip(user, permission.project)


def _ensure_change_permission_draft_editor(
    user: User,
    permission: ChangePermission,
) -> None:
    """Черновик РВИ составляет и правит ГИП проекта."""
    if not _is_project_gip(user, permission.project):
        raise PermissionDenied(
            "Составлять и редактировать РВИ может только ГИП проекта"
        )
    if permission.status != ChangePermission.STATUS_DRAFT:
        raise ValidationError(
            "Утверждённое разрешение на внесение изменений неизменяемо"
        )


def create_change_permission_draft(
    user: User,
    project: Project,
    content: str,
    reason_code: str = '',
    note: str = '',
) -> ChangePermission:
    """Создаёт черновик РВИ. Составление — ГИП проекта.

    ``code`` остаётся пустым до утверждения: обозначение выдаёт реестр.
    """
    if not _is_project_gip(user, project):
        raise PermissionDenied("Составить РВИ может только ГИП проекта")
    content = (content or '').strip()
    if not content:
        raise ValueError("Содержание изменения обязательно")
    reason_code = (reason_code or '').strip()
    if reason_code and reason_code not in dict(
        CHANGE_PERMISSION_REASON_CHOICES
    ):
        raise ValueError("Неверный код причины изменения")
    with transaction.atomic():
        permission = ChangePermission.objects.create(
            project=project,
            organization=project.company,
            author=user,
            content=content,
            reason_code=reason_code,
            note=note or '',
            status=ChangePermission.STATUS_DRAFT,
        )
        ChangePermissionStatusLog.objects.create(
            permission=permission,
            old_status='',
            new_status=ChangePermission.STATUS_DRAFT,
            changed_by=user,
            comment='Черновик создан',
        )
    return permission


def update_change_permission_draft(
    user: User,
    permission: ChangePermission,
    **fields,
) -> ChangePermission:
    """Правит содержимое черновика. Утверждённое РВИ неизменяемо."""
    _ensure_change_permission_draft_editor(user, permission)
    editable = {'content', 'reason_code', 'note'}
    unknown = set(fields) - editable
    if unknown:
        raise ValueError(
            "Недопустимые поля РВИ: " + ', '.join(sorted(unknown))
        )

    update_fields = []
    if 'content' in fields:
        content = (fields['content'] or '').strip()
        if not content:
            raise ValueError("Содержание изменения обязательно")
        permission.content = content
        update_fields.append('content')
    if 'reason_code' in fields:
        reason_code = (fields['reason_code'] or '').strip()
        if reason_code and reason_code not in dict(
            CHANGE_PERMISSION_REASON_CHOICES
        ):
            raise ValueError("Неверный код причины изменения")
        permission.reason_code = reason_code
        update_fields.append('reason_code')
    if 'note' in fields:
        permission.note = fields['note'] or ''
        update_fields.append('note')

    if update_fields:
        update_fields.append('updated_at')
        permission.save(update_fields=update_fields)
    return permission


def _next_change_number_for_document(document: Document) -> int:
    """Следующий номер изменения для документа (графа 4).

    Номер — порядковый по документу, а не по РВИ: максимум по всем
    связям этого документа, включая черновики, утверждённые и
    аннулированные, плюс один. Два документа в одном общем РВИ могут
    иметь одинаковый номер изменения — это нормально.

    Черновики участвуют в нумерации, чтобы параллельные черновики не
    получали одинаковый номер (номер занимается в момент добавления
    документа в черновик). Удаление черновика может оставить «дыру» в
    последовательности, если более поздние номера сохранились; это
    ожидаемое поведение, номер не переиспользуется.
    """
    max_number = (
        ChangePermissionDocument.objects
        .filter(
            document=document,
            permission__status__in=(
                ChangePermission.STATUS_DRAFT,
                ChangePermission.STATUS_APPROVED,
                ChangePermission.STATUS_ANNULLED,
            ),
        )
        .aggregate(max_number=Max('change_number'))['max_number']
    )
    return (max_number or 0) + 1


def add_change_permission_document(
    user: User,
    permission: ChangePermission,
    document: Document,
    sheets: str = '',
) -> ChangePermissionDocument:
    """Связывает документ с черновиком РВИ (графы 4 и 5).

    Номер изменения назначает система: следующий порядковый номер
    изменения этого документа (см. ``_next_change_number_for_document``).
    Ручной ввод номера из UI и сервиса удалён (W4-2, задача 0.2).
    """
    _ensure_change_permission_draft_editor(user, permission)
    if document.project_id != permission.project_id:
        raise ValueError("Документ относится к другому проекту")
    with transaction.atomic():
        # Блокировка строки документа сериализует автонумерацию: две
        # параллельные связи одного документа не получат один номер.
        locked_document = (
            Document.objects.select_for_update().get(pk=document.pk)
        )
        if ChangePermissionDocument.objects.filter(
            permission=permission, document=locked_document,
        ).exists():
            raise ValueError("Документ уже включён в это РВИ")
        change_number = _next_change_number_for_document(locked_document)
        return ChangePermissionDocument.objects.create(
            permission=permission,
            document=locked_document,
            change_number=change_number,
            sheets=sheets or '',
        )


def remove_change_permission_document(
    user: User,
    permission: ChangePermission,
    document: Document,
) -> None:
    """Убирает документ из черновика РВИ."""
    _ensure_change_permission_draft_editor(user, permission)
    link = ChangePermissionDocument.objects.filter(
        permission=permission, document=document,
    ).first()
    if link is None:
        raise ValueError("Документ не входит в это РВИ")
    link.delete()


def _next_change_permission_code(organization: Company) -> str:
    """Выдаёт сквозной номер реестра организации атомарно.

    Формат обозначения (приложение К, графа 1) — «номер-YY»: порядковый
    номер по журналу регистрации, дефис и ДВЕ последние цифры года
    (примеры ГОСТ: 15-12, 15/12). Вызывается только внутри
    ``transaction.atomic``.
    """
    registry, _ = ChangePermissionRegistry.objects.get_or_create(
        organization=organization,
    )
    registry = ChangePermissionRegistry.objects.select_for_update().get(
        pk=registry.pk,
    )
    registry.last_number += 1
    registry.save(update_fields=['last_number'])
    year_suffix = timezone.localdate().year % 100
    return f'{registry.last_number}-{year_suffix:02d}'


def _next_change_permission_original_number(organization: Company) -> str:
    """Выдаёт сквозной инвентарный номер подлинника РВИ атомарно.

    Формат — «номер-YY» по аналогии с реестром РВИ; блокировка строки
    реестра ``select_for_update`` сериализует выдачу номеров. Вызывается
    только внутри ``transaction.atomic``.
    """
    registry, _ = ChangePermissionOriginalRegistry.objects.get_or_create(
        organization=organization,
    )
    registry = ChangePermissionOriginalRegistry.objects.select_for_update().get(
        pk=registry.pk,
    )
    registry.last_number += 1
    registry.save(update_fields=['last_number'])
    year_suffix = timezone.localdate().year % 100
    return f'{registry.last_number}-{year_suffix:02d}'


def _write_change_permission_original(
    permission: ChangePermission,
    record_type: str,
    annulment: bool = False,
) -> ChangePermissionOriginal:
    """Записывает подлинник РВИ (PDF формы 9/9а) в архив организации.

    Insert-only: повторная запись того же типа для РВИ невозможна
    (UniqueConstraint + явная проверка), файл и хэш после записи не
    меняются. Инвентарный номер, хэш и время записи дублируются в
    ``ChangePermissionStatusLog`` той же транзакции.
    """
    if not ChangePermission.objects.filter(pk=permission.pk).exists():
        raise ValidationError("РВИ не существует")

    existing = ChangePermissionOriginal.objects.filter(
        permission=permission,
        record_type=record_type,
    ).first()
    if existing is not None:
        raise ValidationError(
            "Подлинник РВИ этого типа уже записан и неизменяем"
        )

    data = get_change_permission_print_rows(permission, annulment=annulment)
    buffer = build_change_permission_pdf(data)
    content = buffer.getvalue()

    with transaction.atomic():
        inventory_number = _next_change_permission_original_number(
            permission.organization,
        )
        file_name = f'change_permission_originals/{permission.pk}/{record_type}.pdf'
        storage = FileSystemStorage()
        saved_path = storage.save(file_name, ContentFile(content))
        sha256 = hashlib.sha256(content).hexdigest()
        original = ChangePermissionOriginal.objects.create(
            permission=permission,
            file=saved_path,
            sha256=sha256,
            inventory_number=inventory_number,
            recorded_at=timezone.now(),
            record_type=record_type,
        )
        ChangePermissionStatusLog.objects.create(
            permission=permission,
            old_status=permission.status,
            new_status=permission.status,
            changed_by=permission.approved_by or permission.author,
            comment=(
                f'Записан подлинник ({original.get_record_type_display()}), '
                f'инв. {inventory_number}, sha256 {sha256[:12]}...'
            ),
        )
    return original


def approve_change_permission(
    user: User,
    permission: ChangePermission,
) -> ChangePermission:
    """Утверждает РВИ и присваивает обозначение из реестра.

    Утверждающий вычисляется в момент действия: Руководитель организации
    всегда; ГИП проекта — только если ни один документ РВИ не в архиве.
    После утверждения записывается подлинник РВИ (форма 9/9а).
    """
    with transaction.atomic():
        locked = (
            ChangePermission.objects
            .select_for_update()
            .select_related('project', 'organization')
            .get(pk=permission.pk)
        )
        if locked.status != ChangePermission.STATUS_DRAFT:
            raise ValidationError(
                "Утвердить можно только черновик разрешения"
            )
        if not can_approve_change_permission(user, locked):
            if change_permission_requires_manager(locked):
                raise PermissionDenied(
                    "Документ РВИ находится в архиве — утверждать может "
                    "только Руководитель организации"
                )
            raise PermissionDenied(
                "Утвердить РВИ может ГИП проекта или Руководитель "
                "организации"
            )
        locked.code = _next_change_permission_code(locked.organization)
        locked.status = ChangePermission.STATUS_APPROVED
        locked.approved_by = user
        locked.approved_at = timezone.now()
        locked.save(update_fields=[
            'code', 'status', 'approved_by', 'approved_at', 'updated_at',
        ])
        ChangePermissionStatusLog.objects.create(
            permission=locked,
            old_status=ChangePermission.STATUS_DRAFT,
            new_status=ChangePermission.STATUS_APPROVED,
            changed_by=user,
            comment=f'Утверждено, обозначение {locked.code}',
        )
        _write_change_permission_original(
            locked, ChangePermissionOriginal.TYPE_APPROVAL,
        )
    permission.refresh_from_db()
    return permission


def get_unapplied_change_permission(
    document: Document,
    change_number: int | None = None,
) -> ChangePermissionDocument | None:
    """Утверждённое РВИ с нерасходованным изменением для документа.

    Точка срабатывания W4-2 (повторная загрузка версии, вывод из архива,
    аннулирование) будет вызывать этот запрос. Черновики и уже
    израсходованные изменения не возвращаются.
    """
    links = ChangePermissionDocument.objects.filter(
        document=document,
        permission__status=ChangePermission.STATUS_APPROVED,
        applied_at__isnull=True,
    ).select_related('permission')
    if change_number is not None:
        links = links.filter(change_number=change_number)
    return links.order_by('pk').first()


def mark_change_permission_applied(
    permission: ChangePermission,
    document: Document,
    action: str = ChangePermissionDocument.APPLIED_BY_VERSION,
) -> ChangePermissionDocument:
    """Фиксирует расходование изменения РВИ для документа.

    ``action`` — чем именно израсходовано: загрузка версии, вывод из
    архива или аннулирование документа. Повторное расходование одной
    связи запрещено.
    """
    if action not in dict(ChangePermissionDocument.APPLIED_ACTION_CHOICES):
        raise ValueError("Неизвестное действие расходования РВИ")
    with transaction.atomic():
        link = (
            ChangePermissionDocument.objects
            .select_for_update()
            .select_related('permission')
            .filter(permission=permission, document=document)
            .first()
        )
        if link is None:
            raise ValueError("Документ не входит в это РВИ")
        if link.permission.status != ChangePermission.STATUS_APPROVED:
            raise ValidationError(
                "Расходовать можно только утверждённое РВИ"
            )
        if link.applied_at is not None:
            raise ValidationError(
                "Изменение по этому РВИ уже израсходовано"
            )
        link.applied_at = timezone.now()
        link.applied_action = action
        link.save(update_fields=['applied_at', 'applied_action'])
    return link


# ---------------------------------------------------------------------
# W4-3: печатные формы 9/9а, 10 и аннулирование РВИ
# ---------------------------------------------------------------------


def abbreviate_document_codes(codes, base_code: str = '') -> str:
    """Обозначения документов для графы 2 формы 9/9а.

    Первый документ печатается полностью, у последующих допускается
    сокращение базовой части (пример ГОСТ: «2345-12-АР; КЖ; ОВ»).
    База берётся из ``Project.base_code``; если её нет или коды не
    начинаются с неё, общая часть вычисляется по самим обозначениям.
    """
    codes = [str(code).strip() for code in codes if str(code).strip()]
    if not codes:
        return '—'
    if len(codes) == 1:
        return codes[0]

    base = (base_code or '').strip()
    prefix = ''
    if base and all(code.startswith(f'{base}-') for code in codes):
        prefix = f'{base}-'
    else:
        common = codes[0]
        for code in codes[1:]:
            while common and not code.startswith(common):
                common = common[:-1]
        cut = common.rfind('-')
        if cut > 0:
            prefix = common[:cut + 1]

    if not prefix:
        return '; '.join(codes)
    shortened = []
    for index, code in enumerate(codes):
        if index and code.startswith(prefix):
            shortened.append(code[len(prefix):])
        else:
            shortened.append(code)
    return '; '.join(shortened)


def get_change_permission_print_rows(permission: ChangePermission, annulment: bool = False) -> dict:
    """Данные печатной формы 9/9а (приложение К).

    Возвращает шапку формы, обозначения для графы 2 и строки по каждому
    документу РВИ. Содержание изменения повторяется в каждой строке с
    подчёркнутым обозначением документа — документы разделяются линией.
    Если документов нет, печатается одна строка с прочерками.

    При ``annulment=True`` в ``note`` каждой строки добавляется
    «АННУЛИРОВАНО» (метка аннул-подлинника; отдельная графа ГОСТ не
    предусмотрена).
    """
    links = list(
        permission.document_links
        .select_related('document')
        .order_by('document__code', 'change_number', 'pk')
    )
    codes = [link.document.code for link in links]
    designations = abbreviate_document_codes(
        codes, permission.project.base_code,
    )
    rows = [
        {
            'document_code': link.document.code,
            'document_name': link.document.name,
            'change_number': link.change_number,
            'sheets': (link.sheets or '').strip() or 'Все',
            'content': permission.content,
            'reason_code': permission.reason_code or '—',
            'note': permission.note or '—',
        }
        for link in links
    ]
    if not rows:
        rows = [{
            'document_code': '—',
            'document_name': '',
            'change_number': '—',
            'sheets': '—',
            'content': permission.content,
            'reason_code': permission.reason_code or '—',
            'note': permission.note or '—',
        }]
    if annulment:
        rows = [
            dict(row, note=f'{row["note"]} | АННУЛИРОВАНО')
            for row in rows
        ]
    return {
        'permission': permission,
        'code': permission.code or '—',
        'project_name': permission.project.name,
        'project_code': permission.project.code,
        'designations': designations,
        'rows': rows,
        # Графа 12 нижнего блока: наименование проектной организации
        # (подразделение/отдел отдельным полем не ведётся).
        'organization': permission.organization.name,
        'author': permission.author,
        'gip': _project_gip_user(permission.project),
        'approved_by': permission.approved_by,
        'approved_at': permission.approved_at,
        'created_at': permission.created_at,
    }


def get_document_change_registration_rows(document: Document) -> list[dict]:
    """Строки таблицы регистрации изменений (форма 10, приложение М).

    Одна строка — версия, выпущенная по РВИ (``change_permission``
    заполнен). Графы листов в модели версии отдельно не хранятся:
    доступен только свободный текст ``ChangeSetEntry.affected_sheets``,
    поэтому листы изменённые/заменённые/новые/аннулированные и «Всего
    листов в док.» печатаются прочерком до появления данных.
    """
    versions = (
        document.versions
        .filter(
            change_permission__isnull=False,
            change_number__isnull=False,
        )
        .select_related('change_permission')
        .order_by('change_number', 'version_number', 'pk')
    )
    return [
        {
            'change_number': version.change_number,
            'permission_code': (
                version.change_permission.code
                if version.change_permission_id
                else '—'
            ) or '—',
            'date': version.uploaded_at,
            'changed_sheets': '—',
            'replaced_sheets': '—',
            'new_sheets': '—',
            'annulled_sheets': '—',
            'total_sheets': '—',
        }
        for version in versions
    ]


def can_annul_change_permission(
    user: User | None,
    permission: ChangePermission,
) -> bool:
    """Кто может аннулировать РВИ.

    - черновик — ГИП-автор черновика или Руководитель организации;
    - утверждённое — Руководитель всегда; ГИП проекта — только если
      все документы РВИ вне архива;
    - аннулированное — уже никто (только просмотр).
    """
    if user is None or not user.is_authenticated:
        return False
    if permission.status == ChangePermission.STATUS_DRAFT:
        return (
            user.pk == permission.author_id
            or _is_organization_manager(user, permission.organization)
        )
    if permission.status == ChangePermission.STATUS_APPROVED:
        if _is_organization_manager(user, permission.organization):
            return True
        if change_permission_requires_manager(permission):
            return False
        return _is_project_gip(user, permission.project)
    return False


def annul_change_permission(
    user: User,
    permission: ChangePermission,
    comment: str = '',
) -> ChangePermission:
    """Аннулирует РВИ с записью в истории статусов.

    Обозначение остаётся занятым в журнале регистрации и не
    переиспользуется: реестр не откатывается, связь ``code`` уникальна.
    Аннулированное РВИ доступно только для просмотра; запрос
    нерасходованного изменения его не возвращает (там фильтр approved).
    """
    with transaction.atomic():
        locked = (
            ChangePermission.objects
            .select_for_update()
            .select_related('project', 'organization')
            .get(pk=permission.pk)
        )
        if locked.status == ChangePermission.STATUS_ANNULLED:
            raise ValidationError("Разрешение уже аннулировано")
        if not can_annul_change_permission(user, locked):
            if (
                locked.status == ChangePermission.STATUS_APPROVED
                and change_permission_requires_manager(locked)
            ):
                raise PermissionDenied(
                    "Документ РВИ находится в архиве — аннулировать может "
                    "только Руководитель организации"
                )
            if locked.status == ChangePermission.STATUS_DRAFT:
                raise PermissionDenied(
                    "Аннулировать черновик может его автор-ГИП или "
                    "Руководитель организации"
                )
            raise PermissionDenied(
                "Аннулировать утверждённое РВИ может Руководитель "
                "организации или ГИП, если все документы вне архива"
            )
        old_status = locked.status
        locked.status = ChangePermission.STATUS_ANNULLED
        locked.save(
            update_fields=['status', 'updated_at'],
            allow_annulment=True,
        )
        ChangePermissionStatusLog.objects.create(
            permission=locked,
            old_status=old_status,
            new_status=ChangePermission.STATUS_ANNULLED,
            changed_by=user,
            comment=comment or 'РВИ аннулировано',
        )
        _write_change_permission_original(
            locked, ChangePermissionOriginal.TYPE_ANNULMENT,
            annulment=True,
        )
    permission.refresh_from_db()
    return permission


def issue_document_copy(
    user: User,
    change_permission: ChangePermission,
    document: Document,
    issued_to: User,
    basis: str = '',
) -> DocumentCopyIssue:
    """Выдаёт электронную копию архивного документа по утверждённому РВИ.

    Канон процесса (постановка W5-2, п. 1–7):
    1. доступно только для РВИ по документу в Архиве (state ARCHIVED) с
       утверждённым РВИ (status APPROVED);
    2. выдаёт только Руководитель организации (UserProfile.role='manager');
    3. получатель — любой пользователь с доступом к проекту
       (``get_accessible_documents`` / видимость РВИ по матрице W4-2);
    4. выдач может быть несколько — каждая строка журнала, constraint на
       «одну открытую выдачу» отсутствует намеренно;
    5. выдача самому себе НЕ запрещается.

    Запись insert-only после создания, кроме ``returned_at`` (автозакрытие
    в точке загрузки версии со статусом А в Архив — существующий механизм
    W4-2, без ручной операции).
    """
    if change_permission is None:
        raise ValidationError("РВИ не существует")
    if document is None:
        raise ValidationError("Документ не существует")
    if not ChangePermission.objects.filter(pk=change_permission.pk).exists():
        raise ValidationError("РВИ не существует")
    if not Document.objects.filter(pk=document.pk).exists():
        raise ValidationError("Документ не существует")
    if change_permission.status != ChangePermission.STATUS_APPROVED:
        raise ValidationError("Выдача копии возможна только по утверждённому РВИ")
    if document.state != Document.STATE_ARCHIVED:
        raise ValidationError(
            "Выдача электронной копии возможна только для документа в Архиве"
    )
    if not ChangePermissionDocument.objects.filter(
        permission=change_permission, document=document,
    ).exists():
        raise ValidationError("Документ не входит в это РВИ")
    if not _is_organization_manager(user, change_permission.organization):
        raise PermissionDenied(
            "Выдавать электронную копию архивного документа может только "
            "Руководитель организации"
        )
    if issued_to is None or not issued_to.is_authenticated:
        raise ValidationError("Получатель копии обязателен")
    if not can_view_change_permission(issued_to, change_permission):
        raise PermissionDenied("Получатель не имеет доступа к проекту РВИ")

    basis = (basis or '').strip()
    if not basis:
        raise ValueError("Основание выдачи (ссылка на РВИ) обязательно")

    with transaction.atomic():
        issue = DocumentCopyIssue.objects.create(
            change_permission=change_permission,
            document=document,
            issued_to=issued_to,
            issued_by=user,
            issued_at=timezone.now(),
            basis=basis,
        )
    return issue


def close_document_copy_issues_on_archive_return(document: Document) -> int:
    """Автозакрытие открытых выдач при возврате документа в Архив (W5-2 п.5).

    Вызывается в точке загрузки версии со статусом А в Архив (существующий
    механизм W4-2): ``returned_at`` заполняется автоматически, без ручной
    операции. Согласование цикла не меняется. Возвращает число закрытых
    выдач.
    """
    if document is None or document.state != Document.STATE_ARCHIVED:
        return 0
    return DocumentCopyIssue.objects.filter(
        document=document,
        returned_at__isnull=True,
    ).update(returned_at=timezone.now())


def can_issue_document_copy(user: User, change_permission: ChangePermission) -> bool:
    """Может ли пользователь выдать копию (только Руководитель организации)."""
    if user is None or not user.is_authenticated:
        return False
    if change_permission is None:
        return False
    return _is_organization_manager(user, change_permission.organization)


def get_visible_document_copy_issues(user: User):
    """Журнал выдач копий, видимый пользователю (по доступу к проекту РВИ)."""
    if user is None or not user.is_authenticated:
        return DocumentCopyIssue.objects.none()
    return DocumentCopyIssue.objects.filter(
        change_permission__in=get_visible_change_permissions(user),
    ).select_related('document', 'change_permission', 'issued_to', 'issued_by')


def get_document_copy_issues_for_user(user: User, document: Document):
    """Выдачи по документу, видимые пользователю (доступ к проекту)."""
    if user is None or not user.is_authenticated:
        return DocumentCopyIssue.objects.none()
    if not get_accessible_documents(user).filter(pk=document.pk).exists():
        return DocumentCopyIssue.objects.none()
    return document.copy_issues.select_related(
        'change_permission', 'issued_to', 'issued_by',
    ).order_by('-issued_at', '-pk')


def can_download_change_permission_original(user: User, original: ChangePermissionOriginal) -> bool:
    """Скачивание PDF 9/9а открыто всем с доступом к проекту РВИ (W5-2 п.7)."""
    return can_view_change_permission(user, original.permission)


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
