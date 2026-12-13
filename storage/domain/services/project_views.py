"""Сохранённые виды таблицы, реестр документов проекта, участники.

Вынесено из ``storage/domain/services.py`` (шаг ТД-1, план волн
§11.1). Публичный API пакета — ``storage.domain.services``.
"""

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.db import transaction
from storage.domain.models import (
    ChangeSetEntry,
    Document,
    DocumentView,
    Folder,
    Project,
    ProjectMembership,
    User,
)
from issues.models import Issue
from issues.services import ACTIVE_ISSUE_STATUSES

from storage.domain.services.common import (
    DOCUMENT_VIEW_COLUMNS,
    DOCUMENT_VIEW_FILTERS,
    DOCUMENT_VIEW_MAX_WIDTH,
    DOCUMENT_VIEW_MIN_WIDTH,
    DOCUMENT_VIEW_SORT_FIELDS,
    LEGACY_VIEW_COLUMN_ALIASES,
    _document_row,
    _states_matching,
    _zone_filter_q,
)
from storage.domain.services.access import (
    _ensure_project_access,
    _validate_gip_role,
    can_manage_project_participants,
    get_accessible_documents,
    get_accessible_sections,
)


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
        'outcome_override_by',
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
