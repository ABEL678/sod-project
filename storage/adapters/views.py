import hashlib
import json
import re
import uuid
import zipfile
from datetime import date, timedelta
from io import BytesIO
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.paginator import Paginator
from django.db.models import Count, Max, Prefetch, Q
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseGone,
    HttpResponseNotFound,
    JsonResponse,
)
from django import forms
from django.contrib.staticfiles import finders
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import get_template
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.safestring import mark_safe
from django.utils.text import get_valid_filename
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView, UpdateView
from django_scotty.views import CottonTableView
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from storage.adapters.filters import DocumentFilter
from storage.adapters.local_storage import LocalFileStorage
from storage.adapters.rvi_print import (
    build_change_permission_pages,
    build_change_permission_pdf,
    build_document_change_table_pdf,
    first_sheet_label,
)
from storage.adapters.tables import DocumentTable
from storage.domain.models import (
    CHANGE_PERMISSION_REASON_CHOICES,
    ChangePermission,
    ChangePermissionDocument,
    ChangeSetEntry,
    Company,
    DesignTask,
    DesignTaskAttachment,
    DesignTaskChecklistItem,
    DesignTaskStatusLog,
    Document,
    DocumentCopyIssue,
    DocumentVersion,
    Feedback,
    Folder,
    MailRule,
    Project,
    ProjectMembership,
    RfiTask,
    RfiStatusLog,
    Section,
    TaskTemplate,
    User,
    UserProfile,
    VERSION_REASON_CHOICES_UI,
)
from storage.domain.design_colors import (
    EXCEL_LINK,
    EXCEL_OVERDUE_TEXT,
    ISSUE_STATUS_HEX,
)
from storage.domain.services import (
    _NOT_TERMINAL_TASK_STATUSES,
    ACTIVE_ISSUE_STATUSES,
    ALLOWED_UPLOAD_EXTENSIONS,
    DOCUMENT_VIEW_COLUMNS,
    MAX_UPLOAD_SIZE,
    FeedbackRateLimited,
    approval_outcome,
    approval_override_action,
    blocking_issues_for_document,
    can_override_outcome,
    add_company_member,
    add_task_attachment,
    add_change_permission_document,
    allowed_issue_statuses,
    archive_project,
    attach_user_to_company,
    can_archive_project,
    can_create_project,
    create_customer,
    list_customers,
    can_delete_project,
    can_edit_project,
    can_manage_project_participants,
    can_restore_project,
    can_view_all_tasks,
    check_issue_permission,
    can_purge_trash,
    check_read_permission,
    check_write_permission,
    check_zone_permission,
    create_folder,
    create_project,
    create_project_from_template,
    create_section,
    create_task,
    create_change_permission_draft,
    approve_change_permission,
    annul_change_permission,
    can_annul_change_permission,
    can_approve_change_permission,
    can_create_change_permission,
    get_change_permission_print_rows,
    get_document_change_registration_rows,
    get_visible_change_permissions,
    can_issue_document_copy,
    issue_document_copy,
    remove_change_permission_document,
    update_change_permission_draft,
    delete_document,
    delete_documents,
    delete_folder,
    delete_project,
    empty_trash,
    export_pdf_with_issues,
    generate_share_link,
    get_accessible_documents,
    get_accessible_projects,
    get_accessible_sections,
    get_deleted_projects,
    get_readable_documents,
    rename_section,
    reorder_folders,
    get_document_version_for_view,
    get_document_versions,
    get_document_view,
    get_flat_folders,
    get_folder_documents,
    get_folder_mark_id,
    get_folder_tree,
    get_issue_assignees,
    get_issues_for_version,
    get_project_documents_for_view,
    get_project_documents_queryset,
    get_project_membership,
    get_sections_with_counts,
    get_trash,
    get_company_members,
    get_user_company,
    get_zone_counts,
    list_tasks,
    issue_task,
    revoke_share_link,
    task_summary_for_gip,
    tasks_matrix_for_project,
    tasks_requiring_attention,
    create_rfi,
    list_rfis,
    rfi_summary_for_gip,
    rfis_requiring_attention,
    _rfi_can_create,
    get_or_create_rfi_folder,
    upload_rfi_document,
    send_rfi,
    answer_rfi,
    register_rfi_response,
    escalate_rfi,
    close_rfi,
    attach_rfi_document,
    document_actions,
    document_workflow_actions,
    _effective_zone,
    _open_issues_count,
    transition_document_zone,
    update_internal_status,
    ZONE_WORKFLOW_ACTIONS,
    list_document_views,
    list_feedback,
    list_project_participants,
    move_document,
    remove_company_member,
    move_document_to_section,
    move_documents,
    move_folder,
    normalize_document_view_config,
    pd_volume_name,
    restore_project,
    rename_folder,
    reset_project_structure,
    restore_document,
    restore_folder,
    ru_plural,
    save_document_view,
    search_documents,
    submit_feedback,
    update_company_info,
    update_feedback_status,
    update_project,
    update_project_member_role,
    update_task_status,
    toggle_checklist_item,
    upload_document,
)

from issues.models import Issue
from storage.domain.project_templates import ROOT_SUPERFOLDER_NAMES
from storage.domain.tasks_matrix import (
    CELL_STATUS_LABELS,
    matrix_sum,
    matrix_summary,
)


RECENT_DOCUMENTS_SESSION_KEY = 'recent_documents'
RECENT_DOCUMENTS_TS_KEY = 'recent_documents_ts'
RECENT_DOCUMENTS_LIMIT = 10

DOCUMENT_VIEW_COLUMN_LABELS = {
    'code': 'Шифр',
    'section': 'Раздел',
    'folder': 'Папка',
    'name': 'Название',
    'doc_type': 'Тип',
    'zone': 'Состояние',
    'suitability': 'Статус документа',
    'internal_status': 'Внутренний статус',
    'issues': 'Замечания',
    'version': 'Версия',
    'date': 'Дата',
    'author': 'Автор',
}

DEFAULT_COLUMN_WIDTHS = {
    'selection': 36,
    'code': 120,
    'section': 100,
    'folder': 150,
    'name': 315,
    'doc_type': 100,
    'zone': 150,
    'suitability': 180,
    'internal_status': 170,
    'issues': 90,
    'version': 70,
    'date': 130,
    'author': 120,
}

DOCUMENT_TABLE_COLUMN_MAP = {
    'selection': 'selection',
    'code': 'code',
    'section': 'section',
    'folder': 'folder',
    'name': 'name',
    'doc_type': 'doc_type',
    'zone': 'zone',
    'suitability_code': 'suitability',
    'internal_status': 'internal_status',
    'issues': 'issues',
    'current_version': 'version',
    'updated_at': 'date',
    'created_by': 'author',
}

ALWAYS_VISIBLE_TABLE_COLUMNS = {
    'selection', 'actions', 'suitability_code', 'internal_status', 'issues',
}

# Иконки зон ISO 19650 для сегмент-контрола (синхронно с tables.py)
ZONE_WORKFLOW_ICONS = {
    'WIP': 'bi-pencil-square',
    'SHARED': 'bi-people',
    'PUBLISHED': 'bi-shield-check',
    'ARCHIVE': 'bi-lock',
}

FILTER_QUERY_KEYS = (
    'section', 'doc_type', 'status', 'suitability_code', 'internal_status',
    'code', 'name',
)

# Спринт 8: чипы активных фильтров — (param, подпись, choices для display).
FILTER_CHIP_FIELDS = (
    ('q', 'Поиск', None),
    ('section', 'Раздел', None),
    ('doc_type', 'Тип', Document.DOC_TYPE_CHOICES),
    ('status', 'Статус', Document.STATUS_CHOICES),
    # UI-аудит (треб. 1.4): подпись чипа как у колонки «Статус документа».
    ('suitability_code', 'Статус документа', Document.SUITABILITY_CHOICES),
    ('internal_status', 'Внутр. статус', Document.INTERNAL_STATUS_CHOICES),
    ('code', 'Шифр', None),
    ('name', 'Название', None),
)

DOCUMENT_SORT_COLUMN_MAP = {
    'code': 'code',
    'name': 'name',
    'date': 'updated_at',
    'version': 'current_version',
}

# Этап 3 (спека 4.1): Bootstrap-бейджи статусов задания во вкладке
# «Задания». Существующие классы bootstrap.min.css, без нового CSS.
TASK_STATUS_BADGES = {
    DesignTask.Status.DRAFT: 'text-bg-secondary',
    DesignTask.Status.ISSUED: 'text-bg-primary',
    DesignTask.Status.IN_PROGRESS: 'text-bg-info',
    DesignTask.Status.ON_HOLD: 'text-bg-warning',
    DesignTask.Status.COMPLETED: 'text-bg-success',
    DesignTask.Status.REVIEW: 'text-bg-light border',
    DesignTask.Status.ACCEPTED: 'text-bg-success',
    DesignTask.Status.RETURNED: 'text-bg-danger',
    DesignTask.Status.CANCELLED: 'text-bg-dark',
}

# M3 («Матрица заданий»): подписи и иконки статусов ячейки (план §4.3).
# Цвета — токены --s-* через класс task-matrix__cell--<status> (redesign.css).
MATRIX_CELL_STATUS_META = {
    'DONE': ('Готово', 'bi-check2-circle'),
    'OVERDUE': ('Просрочено', 'bi-exclamation-triangle'),
    'REWORK': ('Доработка', 'bi-arrow-counterclockwise'),
    'WAITING_INFO': ('Пауза', 'bi-pause-circle'),
    'REVIEW': ('На проверке', 'bi-eye'),
    'IN_PROGRESS': ('В работе', 'bi-arrow-repeat'),
    'NOT_STARTED': ('Не начато', 'bi-circle'),
}

# M3: «краткое правило» статуса — текст title/aria-label чипа легенды
# (план §4.4, дословно).
MATRIX_LEGEND_RULES = {
    'DONE': 'все задания пары закрыты',
    'OVERDUE': 'есть просрочка по сроку',
    'REWORK': 'есть возврат на доработку',
    'WAITING_INFO': 'есть пауза (жду ИД)',
    'REVIEW': 'есть задание на проверке',
    'IN_PROGRESS': 'есть задание в работе',
    'NOT_STARTED': 'задания не начаты',
}

HIGHLIGHT_ROW_SECONDS = 5


def _document_column_defs(config):
    visible = set(config['columns'])
    widths = config.get('widths') or {}
    return [
        {
            'key': key,
            'label': DOCUMENT_VIEW_COLUMN_LABELS[key],
            'visible': key in visible,
            'width': widths.get(key, DEFAULT_COLUMN_WIDTHS[key]),
        }
        for key in DOCUMENT_VIEW_COLUMNS
    ]


def _overlay_request_filters(request, base_config, folder=None):
    """Накладывает GET-параметры на сохранённый вид таблицы.

    GET-параметры ``section``, ``folder`` и фильтры в шапке таблицы
    применяются автоматически, без отдельной кнопки «Применить».
    """
    config = {
        'columns': base_config['columns'],
        'widths': base_config.get('widths', {}),
        'filters': dict(base_config['filters']),
        'sort': list(base_config['sort']),
    }
    requested = False

    for key in FILTER_QUERY_KEYS:
        if key not in request.GET:
            continue
        requested = True
        value = (request.GET.get(key) or '').strip()
        if value:
            config['filters'][key] = value
        else:
            config['filters'].pop(key, None)

    if 'sort' in request.GET:
        requested = True
        requested_sort = (request.GET.get('sort') or '').strip()
        if not requested_sort:
            config['sort'] = []
        elif requested_sort.lstrip('-') in DOCUMENT_SORT_COLUMN_MAP:
            config['sort'] = [requested_sort]

    if folder is not None:
        requested = True
        if folder.section_id:
            config['filters']['section'] = folder.section_id
        else:
            config['filters'].pop('section', None)

    if not requested:
        return base_config

    try:
        return normalize_document_view_config(config)
    except ValueError:
        # Некорректные GET-параметры не должны ронять страницу проекта.
        return base_config


def _folder_chain(folder):
    """Возвращает путь папки от корня до текущей."""
    chain = []
    current = folder
    seen = set()
    while current is not None and current.pk not in seen:
        chain.append(current)
        seen.add(current.pk)
        current = current.parent
    return list(reversed(chain))


def _folder_has_superfolder_ancestor(folder):
    """Папка находится внутри одной из 4 корневых суперпапок T68."""
    current = folder
    seen = set()
    while current is not None and current.pk not in seen:
        if (
            current.parent_id is None
            and current.section_id is None
            and current.name in ROOT_SUPERFOLDER_NAMES
        ):
            return True
        seen.add(current.pk)
        current = current.parent
    return False


def _project_breadcrumbs(project, section=None, folder=None):
    """Хлебные крошки страницы проекта: Проект > Раздел > Папка."""
    project_url = reverse('storage:project_detail', args=[project.pk])
    crumbs = [{
        'label': project.name,
        'url': project_url,
        'active': section is None and folder is None,
    }]

    if folder is not None:
        if folder.section_id and not _folder_has_superfolder_ancestor(folder):
            crumbs.append({
                'label': f'{folder.section.code} — {folder.section.name}',
                'url': f'{project_url}?section={folder.section_id}',
                'active': False,
            })
        chain = _folder_chain(folder)
        for index, node in enumerate(chain):
            crumbs.append({
                'label': node.name,
                'url': f'{project_url}?folder={node.pk}',
                'active': index == len(chain) - 1,
            })
    elif section is not None:
        crumbs.append({
            'label': f'{section.code} — {section.name}',
            'url': f'{project_url}?section={section.pk}',
            'active': True,
        })

    return crumbs


def _document_breadcrumbs(document):
    """Хлебные крошки документа: Проект > Раздел > Папка > Документ."""
    project_url = reverse('storage:project_detail', args=[document.project_id])
    crumbs = [{
        'label': document.project.name,
        'url': project_url,
        'active': False,
    }]
    section = document.section
    if not _folder_has_superfolder_ancestor(document.folder):
        crumbs.append({
            'label': f'{section.code} — {section.name}',
            'url': f'{project_url}?section={section.pk}',
            'active': False,
        })
    for node in _folder_chain(document.folder):
        crumbs.append({
            'label': node.name,
            'url': f'{project_url}?folder={node.pk}',
            'active': False,
        })
    crumbs.append({
        'label': document.code,
        'url': '',
        'active': True,
    })
    return crumbs


def _remember_document(request, document_id):
    """Сохраняет в сессии ID и время недавних документов.

    Спринт 3: рядом с основным списком (совместимый формат — только ID)
    хранится словарь времён открытия RECENT_DOCUMENTS_TS_KEY — чипы
    «Последних документов» показывают, когда документ открывали.
    """
    recent = [
        pk
        for pk in request.session.get(RECENT_DOCUMENTS_SESSION_KEY, [])
        if isinstance(pk, int) and pk != document_id
    ]
    kept = [document_id, *recent][:RECENT_DOCUMENTS_LIMIT]
    request.session[RECENT_DOCUMENTS_SESSION_KEY] = kept

    stamps = request.session.get(RECENT_DOCUMENTS_TS_KEY, {})
    if not isinstance(stamps, dict):
        stamps = {}
    # ключи приходят строками (сессия хранится в JSON) — нормализуем к int
    kept_set = set(kept)
    normalized = {}
    for key, ts in stamps.items():
        try:
            pk = int(key)
        except (TypeError, ValueError):
            continue
        if pk in kept_set:
            normalized[pk] = ts
    normalized[document_id] = timezone.now().isoformat()
    request.session[RECENT_DOCUMENTS_TS_KEY] = normalized


def _recent_documents(request, user, project):
    """Недавние документы, отфильтрованные по текущим правам.

    Спринт 3: возвращает список словарей
    ``{'doc': Document, 'opened_at': datetime | None}`` — шаблон рисует
    чипы с типом, версией и временем открытия. Для старых сессий без
    времён ``opened_at`` равен None (чип просто не показывает время).
    """
    ids = [
        pk
        for pk in request.session.get(RECENT_DOCUMENTS_SESSION_KEY, [])
        if isinstance(pk, int)
    ]
    if not ids:
        return []

    stamps = request.session.get(RECENT_DOCUMENTS_TS_KEY, {})
    if not isinstance(stamps, dict):
        stamps = {}

    documents = {
        document.pk: document
        for document in get_accessible_documents(user).filter(
            project=project,
            pk__in=ids,
        ).select_related(
            'section',
            'current_version',
            'current_version__uploaded_by',
        )
    }
    result = []
    for pk in ids:
        doc = documents.get(pk)
        if doc is None:
            continue
        opened_at = None
        # ключ в сессии — строка (JSON), в свежезаписанном dict — int
        raw = stamps.get(pk) or stamps.get(str(pk))
        if raw:
            opened_at = parse_datetime(str(raw))
        result.append({'doc': doc, 'opened_at': opened_at})
        if len(result) >= RECENT_DOCUMENTS_LIMIT:
            break
    return result


class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = 'storage/project_list.html'
    context_object_name = 'projects'
    ordering = ['code']

    def get_queryset(self):
        if self.request.GET.get('tab') == 'trash':
            return get_deleted_projects(self.request.user)
        return get_accessible_projects(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        active_tab = 'trash' if self.request.GET.get('tab') == 'trash' else 'active'
        context['active_tab'] = active_tab
        context['can_create_project'] = can_create_project(user)
        context['project_status_choices'] = Project.STATUS_CHOICES
        context['stage_choices'] = Project.STAGE_CHOICES
        projects = list(context['projects'])
        for project in projects:
            project.can_edit = (
                active_tab == 'active' and can_edit_project(user, project)
            )
            project.can_archive = (
                active_tab == 'active' and can_archive_project(user, project)
            )
            project.can_delete = (
                active_tab == 'active' and can_delete_project(user, project)
            )
            project.can_restore = (
                active_tab == 'trash' and can_restore_project(user, project)
            )
        context['projects'] = projects
        company_for_customers = get_user_company(user)
        if company_for_customers is not None:
            context['customer_choices'] = list_customers(company_for_customers)
        if context['can_create_project']:
            company = get_user_company(user)
            candidates = get_user_model().objects.filter(
                Q(userprofile__role__in=('gip', 'admin')) | Q(is_superuser=True)
            )
            if company is not None:
                candidates = candidates.filter(
                    Q(userprofile__company=company) | Q(is_superuser=True)
                )
            context['gip_candidates'] = candidates.distinct().order_by(
                'last_name',
                'username',
            )
        return context


class ProjectDetailView(LoginRequiredMixin, CottonTableView):
    model = Document
    table_class = DocumentTable
    filterset_class = DocumentFilter
    paginate_by = 50
    title = 'Документы проекта'
    template_name = 'storage/project_detail.html'
    strict = False
    export_formats = ('xlsx',)
    export_name = 'documents'
    available_filter_buttons = []
    show_filter_line = False
    show_bulk_actions = False
    table_show_download_link = False
    table_empty_text = mark_safe(
        '<div class="doc-empty">'
        '<i class="bi bi-folder2-open doc-empty-icon" aria-hidden="true"></i>'
        '<div class="doc-empty-title">Документов пока нет</div>'
        '<div class="doc-empty-hint">'
        'Перетащите файл в таблицу или загрузите его кнопкой «Загрузить»'
        '</div>'
        '<label for="fileInput" class="btn btn-primary btn-sm">'
        '<i class="bi bi-plus-lg" aria-hidden="true"></i> '
        'Загрузить первый документ'
        '</label>'
        '</div>'
    )

    def _get_project(self):
        if not hasattr(self, '_project_cache'):
            self._project_cache = get_object_or_404(
                get_accessible_projects(self.request.user).prefetch_related(
                    # project.gip и проверки прав ГИПа читают состав
                    # проекта; без префетча топбар и guard-ветки дают
                    # несколько одинаковых membership-запросов.
                    Prefetch(
                        'memberships',
                        queryset=ProjectMembership.objects.select_related(
                            'user',
                        ),
                    ),
                ),
                pk=self.kwargs['pk'],
            )
        return self._project_cache

    def _get_active_zone(self):
        """Сегмент-контрол зон ISO 19650 (?zone=WIP/SHARED/PUBLISHED/ARCHIVE)."""
        if not hasattr(self, '_active_zone_cache'):
            zone = (self.request.GET.get('zone') or '').strip()
            if zone not in dict(Folder.ZONE_CHOICES):
                zone = ''
            self._active_zone_cache = zone
        return self._active_zone_cache

    def _get_selected_folder(self):
        if not hasattr(self, '_selected_folder_cache'):
            folder = None
            raw_folder = (self.request.GET.get('folder') or '').strip()
            if raw_folder:
                try:
                    folder_id = int(raw_folder)
                except (TypeError, ValueError):
                    folder_id = None
                if folder_id is not None:
                    folder = get_flat_folders(
                        self.request.user,
                        self._get_project(),
                    ).filter(pk=folder_id).select_related('section', 'parent').first()

            # Выбор раздела в панели фильтров отменяет фильтр папки,
            # если пользователь переключился на другой раздел.
            raw_section = (self.request.GET.get('section') or '').strip()
            if folder is not None and raw_section:
                try:
                    section_id = int(raw_section)
                except (TypeError, ValueError):
                    section_id = None
                if section_id is not None and section_id != folder.section_id:
                    folder = None
            self._selected_folder_cache = folder
        return self._selected_folder_cache

    def _get_selected_section(self):
        if not hasattr(self, '_selected_section_cache'):
            folder = self._get_selected_folder()
            if folder is not None and folder.section_id:
                self._selected_section_cache = folder.section
            else:
                section = None
                raw_section = (self.request.GET.get('section') or '').strip()
                if raw_section:
                    try:
                        section_id = int(raw_section)
                    except (TypeError, ValueError):
                        section_id = None
                    if section_id is not None:
                        section = get_accessible_sections(
                            self.request.user,
                            self._get_project(),
                        ).filter(pk=section_id).first()
                self._selected_section_cache = section
        return self._selected_section_cache

    def _get_view_state(self):
        if not hasattr(self, '_view_state_cache'):
            user = self.request.user
            project = self._get_project()
            document_views = list_document_views(user, project)
            selected_view = get_document_view(
                user,
                project,
                self.request.GET.get('view'),
            )

            if selected_view is not None:
                try:
                    base_config = normalize_document_view_config(selected_view.config)
                except ValueError:
                    # Повреждённый JSON в БД не должен ронять страницу проекта.
                    selected_view = None
                    base_config = normalize_document_view_config({})
            else:
                base_config = normalize_document_view_config({})

            view_config = _overlay_request_filters(
                self.request,
                base_config,
                folder=self._get_selected_folder(),
            )

            self._view_state_cache = (document_views, selected_view, view_config)
        return self._view_state_cache

    def get_queryset(self):
        return get_project_documents_queryset(
            self.request.user,
            self._get_project(),
            self._get_view_state()[2],
            folder=self._get_selected_folder(),
            zone=self._get_active_zone() or None,
        )

    def get_table_data(self):
        if hasattr(self, 'object_list'):
            return self.object_list
        filterset = self.get_filterset(self.filterset_class)
        if filterset.is_valid():
            return filterset.qs
        return self.get_queryset()

    def get(self, request, *args, **kwargs):
        # Проверяем доступ к проекту до PaginationFixMixin, иначе его
        # обработчик Http404 превращает 404 в редирект.
        self._get_project()
        return super().get(request, *args, **kwargs)

    def get_filterset(self, filterset_class):
        filterset = super().get_filterset(filterset_class)
        section_field = filterset.form.fields.get('section')
        if section_field is not None:
            section_field.queryset = Section.objects.filter(
                project=self._get_project()
            ).exclude(code='COMMON')
        return filterset

    def get_filterset_kwargs(self, filterset_class):
        kwargs = super().get_filterset_kwargs(filterset_class)
        config = self._get_view_state()[2]
        data = self.request.GET.copy()
        changed = False
        for key in FILTER_QUERY_KEYS:
            value = config['filters'].get(key)
            if value and not data.get(key):
                data[key] = str(value)
                changed = True
        if changed:
            kwargs['data'] = data
        # Спринт 8: таблица строится на аннотированном queryset
        # (select_related проекта/версий + счётчики открытых замечаний).
        kwargs['queryset'] = self.get_queryset()
        return kwargs

    def _build_filter_chips(self, saved_filters, get_params, sections, active_zone):
        """Спринт 8: чипы активных фильтров для строки «Отфильтровано».

        Учитываются и GET-параметры, и фильтры сохранённого вида
        (get_filterset_kwargs подмешивает их в форму).
        """
        chips = []
        for param, label, choices in FILTER_CHIP_FIELDS:
            value = (get_params.get(param) or '').strip()
            if not value and saved_filters:
                value = str(saved_filters.get(param) or '').strip()
            if not value:
                continue
            if param == 'section':
                section = next(
                    (s for s in sections if str(s.pk) == value), None,
                )
                display = (
                    f'{section.code} — {section.name}' if section else value
                )
            elif choices:
                display = dict(choices).get(value, value)
            else:
                display = value
            chips.append({
                'param': param,
                'label': label,
                'display': display,
            })
        if active_zone:
            chips.insert(0, {
                'param': 'zone',
                # UI-аудит (треб. 4.1): «Зона» → «Состояние».
                'label': 'Состояние',
                'display': dict(Folder.ZONE_CHOICES).get(
                    active_zone, active_zone,
                ),
            })
        return chips

    def get_table_kwargs(self):
        kwargs = super().get_table_kwargs()
        visible = set(self._get_view_state()[2]['columns'])
        kwargs['exclude'] = [
            name
            for name in DocumentTable.base_columns
            if name not in ALWAYS_VISIBLE_TABLE_COLUMNS
            and DOCUMENT_TABLE_COLUMN_MAP.get(name, name) not in visible
        ]
        return kwargs

    def get_template_names(self):
        if getattr(self.request, 'htmx', False):
            # UX-аудит P0-1/P0-2: запрос смены вкладки («ИИ-поиск»,
            # «Отчёт ГИПу») возвращает полную страницу — htmx вырезает
            # из неё #mainTabs (hx-select). Остальные htmx-запросы
            # (фильтры/сортировка/зоны) получают только панель документов.
            # Этап 3: вкладка «Задания» тоже полная страница — вкладка
            # рендерится без htmx (обычные ссылки, как «Участники»).
            if self.request.GET.get('tab') in (
                    'ai-search', 'ai-report', 'ai-kb', 'tasks', 'matrix',
            ):
                return [self.template_name]
            return ['storage/_documents_panel.html']
        return [self.template_name]

    def get_table(self, **kwargs):
        table = super().get_table(**kwargs)
        config = self._get_view_state()[2]

        names = {column.name for column in table.columns}
        ordering = []
        for field in config['sort']:
            name = DOCUMENT_SORT_COLUMN_MAP[field.lstrip('-')]
            if name in names:
                prefix = '-' if field.startswith('-') else ''
                ordering.append(f'{prefix}{name}')
        if self.request.GET.get('apply') or not self.request.GET.get('sort'):
            table.order_by = ordering

        raw_highlight = (self.request.GET.get('highlight') or '').strip()
        table.highlight_id = int(raw_highlight) if raw_highlight.isdigit() else None

        return table

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        project = self._get_project()
        document_views, selected_view, view_config = self._get_view_state()

        can_manage_participants = can_manage_project_participants(user, project)
        active_tab = 'documents'
        requested_tab = self.request.GET.get('tab')
        # UX-аудит P0-2: вкладки ИИ-контура живут в URL наравне с остальными
        # (видимость самих вкладок по-прежнему регулируют ai_checks_enabled /
        # ai_report_allowed в шаблоне; при выключенном контуре вкладка
        # мягко откатывается на «Документы»).
        # Этап 3 (спека 4.1): вкладка «Задания» доступна всем участникам
        # проекта — исполнитель видит входящие задания без права
        # управления участниками; остальные вкладки — как прежде.
        # M3 (план §4.2): вкладка «Матрица заданий» — гейт can_view_all_tasks
        # (ГИП/админ), не-ГИП получает откат на documents (прецедент §3.1).
        can_view_matrix = can_view_all_tasks(user, project)
        allowed_tabs = ('tasks', 'rfi', 'issues')
        if can_view_matrix:
            allowed_tabs += ('matrix',)
        if can_manage_participants:
            allowed_tabs += (
                'participants', 'trash', 'ai-search', 'ai-report', 'ai-kb',
            )
        if requested_tab in allowed_tabs:
            active_tab = requested_tab

        # UX-аудит P0 (интеграция): панели ИИ-вкладок рендерятся серверно,
        # поэтому дефолтный период отчёта задаётся здесь (раньше его
        # отдавал htmx-фрагмент report_panel).
        if active_tab in ('ai-search', 'ai-report'):
            from datetime import date as _date, timedelta as _timedelta

            _today = _date.today()
            context['default_start'] = (
                _today - _timedelta(days=30)
            ).isoformat()
            context['default_end'] = _today.isoformat()

        # Бэта-тест 2026-11-08: при серверном include фрагментов ai_checks
        # из project_detail их контекст нужно собрать здесь — htmx-фрагменты
        # (rag_history/report_panel) при полной загрузке страницы не
        # вызываются. Без этого «Например:» пуст (нет example_questions),
        # а «История отчётов» показывает «Отчётов ещё нет» даже при
        # существующих отчётах (нет reports).
        if active_tab == 'ai-search':
            from ai_checks.views import RAG_EXAMPLE_QUESTIONS

            context['example_questions'] = RAG_EXAMPLE_QUESTIONS
        elif active_tab == 'ai-report':
            from ai_checks.views import _gip_reports

            context['reports'] = _gip_reports(project)

        sections = list(get_sections_with_counts(user, project))
        all_roots = list(get_folder_tree(user, project))
        project_folders = [
            folder
            for folder in all_roots
            if folder.section_id is None
            and not folder.is_system_zone
        ]
        folder_roots = [
            folder for folder in all_roots if folder.section_id is not None
        ]
        all_folders = [
            folder
            for folder in get_flat_folders(user, project)
            if not (
                folder.parent_id is None
                and folder.section_id is None
                and folder.is_system_zone
            )
        ]
        document_move_folders = list(
            Folder.objects.filter(
                project=project,
                is_deleted=False,
            )
            .exclude(is_system_zone=True)
            # Спринт 8: project/parent нужны check_write_permission,
            # check_zone_permission и get_folder_mark_id на каждую папку —
            # без select_related это ~130 запросов N+1 на страницу.
            .select_related(
                'section',
                'section__project',
                'project',
                'parent',
                'parent__parent',
                'parent__parent__parent',
                'parent__parent__parent__parent',
                'parent__parent__parent__parent__parent',
            )
            .prefetch_related(
                # check_write_permission проверяет ГИПа через
                # section.project.memberships, check_zone_permission —
                # через folder.project.memberships. Два префетча снимают
                # по два запроса на каждую папку списка.
                'project__memberships',
                'section__project__memberships',
            )
            .order_by('order', 'name')
        )
        for folder in document_move_folders:
            folder.mark_id = get_folder_mark_id(folder)
            folder.can_move_to = bool(
                folder.section_id
                and check_write_permission(user, folder.section)
                and check_zone_permission(user, folder, folder.section)
            )

        move_folder_by_id = {
            folder.pk: folder for folder in document_move_folders
        }
        for folder in document_move_folders:
            names = []
            current = folder
            while current is not None:
                label = (
                    f'{current.code} {current.name}'.strip()
                    if current.code
                    else current.name
                )
                names.append(label)
                current = move_folder_by_id.get(current.parent_id)
            folder.tree_label = ' / '.join(reversed(names))

            ancestors = []
            parent_id = folder.parent_id
            while parent_id:
                ancestors.append(str(parent_id))
                parent = move_folder_by_id.get(parent_id)
                parent_id = parent.parent_id if parent is not None else None
            folder.ancestor_ids = ','.join(ancestors)

        folder_move_folders = document_move_folders
        folders_by_section = {}
        for folder in folder_roots:
            folders_by_section.setdefault(folder.section_id, []).append(folder)
        for section in sections:
            section.folder_nodes = folders_by_section.get(section.pk, [])

        # Секции, представленные папками внутри суперпапок ИРД/РИИ/ПД/РД,
        # не дублируем отдельными узлами дерева. Ручные секции остаются видны.
        superfolder_ids = {
            folder.pk
            for folder in project_folders
            if folder.name in ROOT_SUPERFOLDER_NAMES
        }
        parent_by_id = {folder.pk: folder.parent_id for folder in all_folders}
        represented_section_ids = set()
        for folder in all_folders:
            if not folder.section_id:
                continue
            current_id = folder.pk
            seen = set()
            while current_id and current_id not in seen:
                if current_id in superfolder_ids:
                    represented_section_ids.add(folder.section_id)
                    break
                seen.add(current_id)
                current_id = parent_by_id.get(current_id)
        section_nodes = [
            section
            for section in sections
            if section.pk not in represented_section_ids
        ]

        selected_folder = self._get_selected_folder()
        selected_section = self._get_selected_section()

        column_defs = _document_column_defs(view_config)
        active_zone = self._get_active_zone()
        documents = get_project_documents_for_view(
            user,
            project,
            view_config,
            folder=selected_folder,
            zone=active_zone or None,
        )
        active_search = (self.request.GET.get('q') or '').strip()
        if active_search:
            needle = active_search.lower()
            documents = [
                document
                for document in documents
                if needle in document['code'].lower()
                or needle in document['name'].lower()
                or needle in str(document.get('author', '')).lower()
            ]

        active_filter_chips = self._build_filter_chips(
            view_config['filters'],
            self.request.GET,
            sections,
            active_zone,
        )

        highlight_id = None
        raw_highlight = (self.request.GET.get('highlight') or '').strip()
        if raw_highlight.isdigit():
            highlight_id = int(raw_highlight)

        if selected_folder is not None:
            upload_target_name = selected_folder.name
        elif selected_section is not None:
            upload_target_name = f'раздел {selected_section.code}'
        else:
            upload_target_name = 'выбранный раздел'

        context.update({
            'project': project,
            'sections': sections,
            'section_nodes': section_nodes,
            'folder_tree': folder_roots,
            'project_folders': project_folders,
            'all_folders': all_folders,
            'document_move_folders': document_move_folders,
            'folder_move_folders': folder_move_folders,
            'documents': documents,
            'document_views': document_views,
            'selected_view': selected_view,
            'selected_folder': selected_folder,
            'selected_section': selected_section,
            'breadcrumbs': _project_breadcrumbs(
                project,
                section=selected_section,
                folder=selected_folder,
            ),
            'upload_target_name': upload_target_name,
            'highlight_id': highlight_id,
            'highlight_seconds': HIGHLIGHT_ROW_SECONDS,
            'active_search': active_search,
            'active_filter_chips': active_filter_chips,
            'view_config': view_config,
            'widths_json': json.dumps(view_config['widths']),
            'active_filters': view_config['filters'],
            'column_defs': column_defs,
            'visible_columns': [column for column in column_defs if column['visible']],
            'active_sort': (
                self.request.GET.get('sort')
                or (view_config['sort'][0] if view_config['sort'] else '')
            ),
            'active_tab': active_tab,
            'can_manage_participants': can_manage_participants,
            'can_manage_structure': can_manage_participants,
            # Этап 3 (спека 4.1): вкладка «Задания» доступна всем, у кого
            # есть доступ к проекту (list_tasks проверяет его в сервисе).
            'can_view_tasks': True,
            'can_purge_trash': can_purge_trash(user, project),
            'doc_type_choices': Document.DOC_TYPE_CHOICES,
            # SPEC 2.0, волна 0, п. 5: источники причины версии — только
            # объекты того же проекта (issue/task/rfi).
            'reason_issues': Issue.objects.filter(
                document__project=project,
                document__is_deleted=False,
            ).select_related('document').order_by('-created_at'),
            'reason_tasks': DesignTask.objects.filter(
                project=project,
            ).order_by('-pk'),
            'reason_rfis': RfiTask.objects.filter(
                project=project,
            ).order_by('-number'),
            # W4-2: основания изменения — утверждённые РВИ проекта с
            # нерасходованным изменением. Конкретное РВИ проверяется на
            # связь с документом в upload_document().
            'change_permission_choices': (
                ChangePermissionDocument.objects
                .filter(
                    permission__project=project,
                    permission__status=ChangePermission.STATUS_APPROVED,
                )
                .filter(
                    Q(applied_at__isnull=True)
                    | Q(
                        applied_action=(
                            ChangePermissionDocument.APPLIED_BY_UNARCHIVE
                        ),
                        document__state__startswith='wip',
                    )
                )
                .select_related('permission', 'document')
                .order_by('permission__code', 'document__code')
            ),
            # W7: «Исходная версия» в словаре загрузки (VERSION_REASON_CHOICES_UI
            # — не choices поля модели: без миграции); пригодность первой
            # версии проверяет upload_document.
            'version_reason_choices': VERSION_REASON_CHOICES_UI,
            'status_choices': Document.STATUS_CHOICES,
            'active_zone': active_zone,
            'zone_segments': [
                {
                    'code': code,
                    'label': label,
                    'icon': ZONE_WORKFLOW_ICONS[code],
                }
                for code, label in Folder.ZONE_CHOICES
            ],
            'zone_counts': get_zone_counts(user, project),
        })

        # Счётчики замечаний проекта — «нервная система» для ГИПа:
        # видно из тулбара таблицы, сколько требует внимания прямо сейчас.
        # (Тот же смысл, что и в реестре: issues:issue_registry.)
        context['issue_counts'] = Issue.objects.filter(
            document__project=project,
            document__in=get_accessible_documents(user),
        ).aggregate(
            total=Count('pk'),
            open=Count('pk', filter=~Q(status__in=('CLOSED', 'CANCELLED'))),
            overdue=Count(
                'pk',
                filter=Q(due_date__isnull=False)
                & Q(due_date__lt=timezone.localdate())
                & Q(status__in=ACTIVE_ISSUE_STATUSES),
            ),
        )

        if can_manage_participants:
            context['participants'] = list_project_participants(user, project)
            context['membership_role_choices'] = ProjectMembership.ROLE_IN_PROJECT_CHOICES

        if active_tab == 'trash':
            context['trash'] = get_trash(user, project)

        # Этап 3 (спека 4.1): контекст вкладки «Задания». Вьюха тонкая:
        # выборка и права — в list_tasks, здесь только GET-фильтры
        # отображения (статус/приоритет/срок) и декор строк для бейджей.
        if active_tab == 'tasks':
            context.update(self._get_tasks_context(user, project, sections))
            # Разделы для фильтра (все разделы проекта).
            context['section_choices'] = Section.objects.filter(
                project=project,
            ).order_by('order').values('pk', 'code', 'name')

        # M3 (план §4.2 п.3): контекст вкладки «Матрица заданий».
        if active_tab == 'matrix':
            context.update(self._get_matrix_context(project))
        context['can_view_matrix'] = can_view_matrix

        if active_tab == 'rfi':
            from storage.domain.services import _rfi_can_create

            rfi_qs = list_rfis(project, user)
            # Фильтр по разделу: если ?rfi_section задан, фильтруем по
            # document_request__section_id (источник запроса).
            rfi_section = self.request.GET.get('rfi_section') or ''
            if rfi_section.isdigit() and len(rfi_section) == len(str(int(rfi_section))):
                rfi_qs = rfi_qs.filter(
                    Q(document_request__section_id=int(rfi_section))
                    | Q(document_response__section_id=int(rfi_section)),
                ).distinct()
            context['rfi_list'] = list(rfi_qs)
            context['rfi_summary'] = rfi_summary_for_gip(project)
            context['rfi_can_create'] = _rfi_can_create(user, project)
            context['today'] = timezone.localdate()
            context['rfi_section_filter'] = rfi_section
            for rfi in context['rfi_list']:
                rfi.status_badge = RFI_STATUS_BADGES.get(rfi.status, 'text-bg-secondary')
            context['rfi_open_count'] = rfi_qs.filter(status__in=_RFI_OPEN_STATUSES).count()

        if active_tab == 'issues':
            context.update(self._get_issues_context(user, project))

        return context

    def _get_matrix_context(self, project):
        """Данные вкладки «Матрица заданий» (M3, план §4.2 п.4–5, §4.5).

        Права проверяются в get_context_data (гейт can_view_all_tasks).
        Решётка — декартово произведение осей сервиса: ячейка из cells
        или None (пустая пара, в шаблоне «—»). Задачи не материализуются.
        """
        matrix = tasks_matrix_for_project(project)
        sections = matrix['sections']
        cells = matrix['cells']
        grid = []
        column_cells = [[] for _ in sections]
        # Видимые пары — без диагонали (source == target). Итоги и плашки
        # считаются только по ним (Python, без новых запросов); состав
        # итогов вынесен в чистые функции tasks_matrix (M6, решение 5).
        for i, source in enumerate(sections):
            row = []
            row_cells = []
            for j, target in enumerate(sections):
                cell = cells.get((source.pk, target.pk))
                if cell is not None:
                    label, icon = MATRIX_CELL_STATUS_META[cell['status']]
                    cell = dict(cell, label=label, icon=icon)
                    if i != j:
                        row_cells.append(cell)
                        column_cells[j].append(cell)
                row.append({'source': source, 'target': target, 'cell': cell})
            grid.append({
                'source': source,
                'cells': row,
                'totals': matrix_sum(row_cells),
            })
        return {
            'matrix_sections': sections,
            'matrix_grid': grid,
            'matrix_col_totals': [matrix_sum(column) for column in column_cells],
            'matrix_summary': matrix_summary(sections, cells),
            'matrix_today': matrix['today'],
            'matrix_legend': [
                {
                    'status': status,
                    'label': label,
                    'icon': icon,
                    'hint': MATRIX_LEGEND_RULES[status],
                }
                for status, (label, icon) in MATRIX_CELL_STATUS_META.items()
            ],
        }

    def _get_tasks_context(self, user, project, sections):
        """Данные вкладки «Задания»: role_filter, фильтры, декор строк."""
        can_view_all = can_view_all_tasks(user, project)

        # Сегмент-контрол (спека 4.1): ГИП/админ — «Все», остальные
        # переключаются только между «Входящие»/«Исходящие».
        segments = [
            {'value': 'incoming', 'label': 'Входящие'},
            {'value': 'outgoing', 'label': 'Исходящие'},
        ]
        if can_view_all:
            segments.insert(0, {'value': 'all', 'label': 'Все'})

        # role_filter из GET (спека 4.1): по умолчанию «all» для ГИПа
        # и «incoming» для остальных; подделанный ?role_filter=all
        # не-ГИПом мягко откатывается к «incoming» — то же правило,
        # что внутри list_tasks, без ошибки на странице.
        role_filter = self.request.GET.get('role_filter') or ''
        if role_filter not in ('incoming', 'outgoing', 'all'):
            role_filter = 'all' if can_view_all else 'incoming'
        elif role_filter == 'all' and not can_view_all:
            role_filter = 'incoming'

        tasks = list(list_tasks(project, user, role_filter))

        # Фильтры отображения (статус / приоритет / срок). Правила
        # просрочки — как в task_summary_for_gip: терминальные статусы
        # (ACCEPTED, CANCELLED) просроченными не считаются.
        today = timezone.localdate()
        final_statuses = (
            DesignTask.Status.ACCEPTED,
            DesignTask.Status.CANCELLED,
        )
        status_filter = self.request.GET.get('status') or ''
        if status_filter in DesignTask.Status.values:
            tasks = [t for t in tasks if t.status == status_filter]
        priority_filter = self.request.GET.get('priority') or ''
        if priority_filter in DesignTask.Priority.values:
            tasks = [t for t in tasks if t.priority == priority_filter]
        due_filter = self.request.GET.get('due') or ''
        if due_filter == 'overdue':
            tasks = [
                t for t in tasks
                if t.due_date and t.due_date < today
                and t.status not in final_statuses
            ]
        elif due_filter == 'week':
            week_end = today + timedelta(days=7)
            tasks = [
                t for t in tasks
                if t.due_date and today <= t.due_date <= week_end
                and t.status not in final_statuses
            ]

        # Фильтр по разделу (источник или цель).
        task_section_filter = self.request.GET.get('task_section') or ''
        if task_section_filter.isdigit() and len(task_section_filter) == len(str(int(task_section_filter))):
            sid = int(task_section_filter)
            tasks = [t for t in tasks if t.source_section_id == sid or t.target_section_id == sid]

        # M4 (drill-down из ячейки матрицы): пара source AND target, без
        # CANCELLED (решение Координатора 20.11.2026: «всего» ячейки не
        # учитывает отменённые — Ф3 плана). Существующий ?task_section (ИЛИ)
        # выше не меняется.
        task_source_filter = self.request.GET.get('task_source') or ''
        task_target_filter = self.request.GET.get('task_target') or ''
        if (
            task_source_filter.isdigit() and task_target_filter.isdigit()
            and len(task_source_filter) == len(str(int(task_source_filter)))
            and len(task_target_filter) == len(str(int(task_target_filter)))
        ):
            src_id = int(task_source_filter)
            tgt_id = int(task_target_filter)
            tasks = [
                t for t in tasks
                if t.source_section_id == src_id
                and t.target_section_id == tgt_id
                and t.status != DesignTask.Status.CANCELLED
            ]
        else:
            task_source_filter = task_target_filter = ''

        # Декор строк для шаблона: бейдж статуса, просрочка, доступность
        # кнопки «Выдать» (черновик + автор/ГИП/админ; сама проверка прав
        # выполняется в issue_task — здесь только подсказка UI).
        can_manage = can_manage_project_participants(user, project)
        for task in tasks:
            task.status_badge = TASK_STATUS_BADGES.get(task.status, 'text-bg-secondary')
            task.is_overdue = bool(
                task.due_date
                and task.due_date < today
                and task.status not in final_statuses
            )
            task.can_issue = (
                task.status == DesignTask.Status.DRAFT
                and (task.author_id == user.pk or can_manage)
            )

        return {
            'tasks': tasks,
            'task_segments': segments,
            'active_role_filter': role_filter,
            'task_status_filter': status_filter,
            'task_priority_filter': priority_filter,
            'task_due_filter': due_filter,
            'task_section_filter': task_section_filter,
            'task_source_filter': task_source_filter,
            'task_target_filter': task_target_filter,
            'task_status_choices': DesignTask.Status.choices,
            'task_priority_choices': DesignTask.Priority.choices,
            'can_issue_task': _can_issue_task(user, project),
            # Этап 6 (спека 4.4): вход на дашборд ГИПа из тулбара вкладки.
            'can_view_all_tasks': can_view_all,
        }

    def _get_issues_context(self, user, project):
        """Данные вкладки «Замечания»: сводка, фильтры, таблица (по образцу _get_tasks_context)."""
        from urllib.parse import urlencode

        from issues.services import (
            ACTIVE_ISSUE_STATUSES,
            ISSUE_STATUS_GROUPS,
            _readable_document_pks,
            apply_issue_filters,
            blocking_links_map,
            issue_summary,
            project_issues,
        )
        from issues.tables import STATUS_BADGES
        from django.core.paginator import Paginator

        qs = project_issues(user, project)
        counts = issue_summary(user, project)

        params = self.request.GET.copy()
        params['_user'] = user
        # Для select-фильтра «Автор» параметр 'me' раскрываем в pk текущего пользователя.
        if params.get('author') == 'me':
            params['author'] = str(user.pk)
        filtered = apply_issue_filters(qs, params).order_by('-created_at')

        paginator = Paginator(filtered, 50)
        page_number = params.get('page', '1')
        page_obj = paginator.get_page(page_number)

        readable_pks = _readable_document_pks(user, project)
        assignee_choices = list(
            get_user_model()
            .objects.filter(
                assigned_issues__document_id__in=readable_pks,
            )
            .distinct()
            .order_by('last_name', 'first_name')
        )
        author_choices = list(
            get_user_model()
            .objects.filter(
                created_issues__document_id__in=readable_pks,
            )
            .distinct()
            .order_by('last_name', 'first_name')
        )
        document_choices = list(
            Document.objects.filter(
                pk__in=readable_pks, issues__isnull=False, is_deleted=False,
            )
            .distinct()
            .order_by('code')
        )
        today = timezone.localdate()

        issues_data = []
        for issue in page_obj:
            issue.status_badge = STATUS_BADGES.get(issue.status, 'bg-secondary')
            # Тот же цвет, что у пина на PDF (statusColor в pdf_viewer.js):
            # единый источник — tokens.json → design_colors.ISSUE_STATUS_HEX.
            issue.status_color = ISSUE_STATUS_HEX.get(issue.status, '#5D6770')
            issue.is_overdue = bool(
                issue.due_date and issue.due_date < today and issue.status in ACTIVE_ISSUE_STATUSES
            )
            issue.overdue_days = (
                (today - issue.due_date).days if issue.is_overdue else 0
            )
            issues_data.append(issue)

        block_map = blocking_links_map(user, project)

        filters = {
            'status': params.get('status', ''),
            'flag': params.get('flag', ''),
            'assignee': params.get('assignee', ''),
            'author': params.get('author', ''),
            'document': params.get('document', ''),
            'q': params.get('q', ''),
        }
        export_params = {k: v for k, v in filters.items() if v}
        export_url = reverse(
            'issues:issue_registry_export', args=[project.pk],
        )
        if export_params:
            export_url += '?' + urlencode(export_params)

        return {
            'issues': issues_data,
            'page_obj': page_obj,
            'paginator': paginator,
            'is_paginated': paginator.num_pages > 1,
            'counts': counts,
            'issue_summary': counts,
            'blocking_links': block_map,
            'status_choices': Issue.STATUS_CHOICES,
            'assignee_choices': assignee_choices,
            'author_choices': author_choices,
            'document_choices': document_choices,
            'filters': filters,
            'export_url': export_url,
            'today': today,
        }


def _can_issue_task(user, project):
    """Может ли пользователь выдавать задания в проекте (спека 4.1–4.2).

    Не зависит от наличия разделов — проверяет только роль пользователя
    и его связь с проектом.
    """
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        return True
    return project.memberships.filter(user=user, role_in_project='gip').exists()


class TaskCreateView(LoginRequiredMixin, View):
    """Форма создания задания (спека 4.2, Этап 3).

    GET — обычная HTML-форма (без HTMX по условию Этапа 3). POST —
    create_task: права и проверки разделов остаются в сервисе, вьюха
    только разбирает ввод и показывает ошибки. Кнопка «Выдать» создаёт
    задание и сразу переводит его в ISSUED через issue_task.
    """

    template_name = 'storage/task_form.html'

    def _get_project(self, request, project_id):
        return get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )

    def _project_sections(self, request, project):
        """Разделы проекта для формы — как во вкладке «Задания».

        get_sections_with_counts исключает сервисный COMMON: задания
        выдаются между смежными проектными разделами (спека 2.1).
        """
        return list(get_sections_with_counts(request.user, project))

    def _form_context(self, request, project, form_data=None, errors=None):
        """Разделы, участники, шаблоны + сохранённый ввод при ошибках."""
        # Для тех, у кого есть право на выдачу — показываем все разделы
        # проекта (без COMMON). get_sections_with_counts может вернуть
        # пусто из-за get_accessible_sections, поэтому берём напрямую.
        if _can_issue_task(request.user, project):
            sections = list(
                Section.objects.filter(project=project).exclude(
                    code='COMMON'
                ).order_by('code', 'name')
            )
        else:
            sections = self._project_sections(request, project)
        writable_sections = sections
        # Исполнители — участники проекта (спека 4.2) плюс ГИП проекта,
        # даже если он не заведён в участники. Прямое чтение memberships:
        # список нужен любому автору с write-доступом к своему разделу,
        # а list_project_participants разрешён только ГИПу/админу.
        # Права на само создание всё равно проверяет create_task.
        members = (
            project.memberships.select_related('user')
            .order_by('user__last_name', 'user__first_name', 'user__username')
        )
        assignee_choices = []
        seen_ids = set()
        for membership in members:
            if membership.user_id in seen_ids:
                continue
            seen_ids.add(membership.user_id)
            assignee_choices.append(membership.user)
        gip = project.gip
        if gip is not None and gip.pk not in seen_ids:
            assignee_choices.append(gip)

        return {
            'project': project,
            'writable_sections': writable_sections,
            'all_sections': sections,
            'assignee_choices': assignee_choices,
            'task_templates': TaskTemplate.objects.filter(
                company=project.company, is_active=True,
            ).order_by('title'),
            'priority_choices': DesignTask.Priority.choices,
            'form_data': form_data or {},
            'errors': errors or [],
        }

    def get(self, request, project_id):
        project = self._get_project(request, project_id)
        if not _can_issue_task(request.user, project):
            messages.error(
                request,
                'У вас нет прав на выдачу заданий в этом проекте.',
            )
            return redirect(
                reverse('storage:project_detail', args=[project.pk])
                + '?tab=tasks'
            )
        return render(
            request, self.template_name, self._form_context(request, project),
        )

    def _section_or_none(self, project, raw_id):
        """Раздел проекта по id из формы; чужой/битый id → None."""
        if raw_id and str(raw_id).isdigit():
            return Section.objects.filter(project=project, pk=raw_id).first()
        return None

    def _resolve_input(self, project, form_data):
        """Разбор ввода формы. Возвращает (cleaned, errors)."""
        errors = []
        cleaned = {}

        source = self._section_or_none(project, form_data['source_section'])
        if source is None:
            errors.append(
                'Выберите раздел-источник (доступен только раздел '
                'с правом записи).'
            )
        target = self._section_or_none(project, form_data['target_section'])
        if target is None:
            errors.append('Выберите раздел-цель проекта.')
        cleaned['source_section'] = source
        cleaned['target_section'] = target

        title = (form_data['title'] or '').strip()
        if not title:
            errors.append('Укажите краткое название задания.')
        elif len(title) > 255:
            errors.append('Название не должно превышать 255 символов.')
        cleaned['title'] = title

        description = (form_data['description'] or '').strip()
        if not description:
            errors.append('Опишите суть задания.')
        cleaned['description'] = description

        due_date = None
        raw_due = (form_data['due_date'] or '').strip()
        if raw_due:
            try:
                due_date = date.fromisoformat(raw_due)
            except ValueError:
                errors.append('Некорректный формат срока.')
        cleaned['due_date'] = due_date

        assignee = None
        raw_assignee = (form_data['assignee'] or '').strip()
        if raw_assignee:
            candidate = None
            if str(raw_assignee).isdigit():
                candidate = get_user_model().objects.filter(pk=raw_assignee).first()
            if candidate is None or not project.memberships.filter(user=candidate).exists():
                errors.append('Исполнитель должен быть участником проекта.')
            else:
                assignee = candidate
        cleaned['assignee'] = assignee

        template = None
        raw_template = (form_data['template'] or '').strip()
        if raw_template:
            if str(raw_template).isdigit():
                template = TaskTemplate.objects.filter(
                    company=project.company, pk=raw_template, is_active=True,
                ).first()
            if template is None:
                errors.append('Шаблон не найден.')
        cleaned['template'] = template

        priority = form_data['priority'] or 'normal'
        if priority not in DesignTask.Priority.values:
            errors.append(f'Неизвестный приоритет: {priority}')
        cleaned['priority'] = priority

        return cleaned, errors

    def post(self, request, project_id):
        project = self._get_project(request, project_id)
        form_data = {
            'source_section': request.POST.get('source_section', ''),
            'target_section': request.POST.get('target_section', ''),
            'title': request.POST.get('title', ''),
            'description': request.POST.get('description', ''),
            'due_date': request.POST.get('due_date', ''),
            'assignee': request.POST.get('assignee', ''),
            'template': request.POST.get('template', ''),
            'priority': request.POST.get('priority', 'normal'),
            'action': request.POST.get('action', 'draft'),
        }

        cleaned, errors = self._resolve_input(project, form_data)
        task = None
        if not errors:
            try:
                task = create_task(
                    request.user,
                    project,
                    cleaned['source_section'],
                    cleaned['target_section'],
                    title=cleaned['title'],
                    description=cleaned['description'],
                    due_date=cleaned['due_date'],
                    assignee=cleaned['assignee'],
                    template=cleaned['template'],
                    priority=cleaned['priority'],
                )
            except (PermissionDenied, ValueError, ValidationError) as exc:
                errors.append(str(exc))

        if errors:
            context = self._form_context(
                request, project, form_data=form_data, errors=errors,
            )
            return render(request, self.template_name, context, status=400)

        issue_failed = None
        if form_data['action'] == 'issue':
            try:
                issue_task(request.user, task)
            except (PermissionDenied, ValueError, ValidationError) as exc:
                # Черновик уже создан — сообщаем и оставляем его в списке.
                issue_failed = str(exc)

        if issue_failed is not None:
            messages.warning(
                request,
                f'Задание #{task.pk} сохранено как черновик, но выдать '
                f'не удалось: {issue_failed}',
            )
        elif form_data['action'] == 'issue':
            messages.success(request, f'Задание #{task.pk} выдано.')
        else:
            messages.success(
                request, f'Задание #{task.pk} сохранено как черновик.',
            )
        return redirect(
            reverse('storage:project_detail', args=[project.pk]) + '?tab=tasks'
        )


class TaskIssueActionView(LoginRequiredMixin, View):
    """Выдача черновика из списка заданий (колонка «Действия», Этап 3).

    Тонкая POST-вьюха над issue_task: права и статус проверяет сервис.
    Карточка задания с полным набором действий — Этап 4.3 (спека 4.3).
    """

    def post(self, request, project_id, task_id):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id,
        )
        task = get_object_or_404(
            DesignTask.objects.filter(project=project), pk=task_id,
        )
        try:
            issue_task(request.user, task)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Задание #{task.pk} выдано.')
        return redirect(
            reverse('storage:project_detail', args=[project.pk]) + '?tab=tasks'
        )


# ============================================================================
# Этап 4 (спека 4.3): карточка задания
# ============================================================================

# Статусы, в которых живой дедлайн ещё «давит». Терминальные (ACCEPTED,
# CANCELLED) исключаются — тот же принцип, что у issue_extras для
# замечаний. Сам фильтр deadline_label переиспользовать нельзя: там
# ACTIVE_STATUSES — статусы Issue (NEW/IN_PROGRESS/DISCUSSION/REJECTED),
# с DesignTask совпадает только «IN_PROGRESS», поэтому бейдж показывался
# бы исключительно в работе. Аналог ниже — с Bootstrap-классами
# (новый CSS по условию Этапа 4 не добавляется).
TASK_DEADLINE_ACTIVE_STATUSES = frozenset({
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
})


def _design_task_deadline(task):
    """Живой дедлайн задания (спека 4.3): {'label', 'badge'} или None.

    «осталось N дней» / «срок сегодня» / «просрочено на N дней».
    Классы — только Bootstrap: просрочка красным, ≤3 дней жёлтым,
    остальное нейтральным. Плюрализация — сервис ru_plural (как в
    issue_extras, но для DesignTask). Флаг overdue — для иконки
    (bi-alarm-fill у просрочки) без изменения цвета в шаблоне.
    """
    due = task.due_date
    if due is None or task.status not in TASK_DEADLINE_ACTIVE_STATUSES:
        return None
    days = (due - timezone.localdate()).days
    if days > 0:
        label = f'осталось {days} {ru_plural(days, "день", "дня", "дней")}'
        badge = 'text-bg-warning' if days <= 3 else 'text-bg-secondary'
    elif days == 0:
        label, badge = 'срок сегодня', 'text-bg-warning'
    else:
        overdue_days = abs(days)
        label = (
            f'просрочено на {overdue_days} '
            f'{ru_plural(overdue_days, "день", "дня", "дней")}'
        )
        badge = 'text-bg-danger'
    return {'label': label, 'badge': badge, 'overdue': days < 0}


class _DesignTaskCardMixin:
    """Общий доступ к заданию проекта для вьюх карточки (спека 4.3).

    Проект — только из get_accessible_projects (чужой проект → 404),
    задание — только из этого проекта (чужое задание → 404). Права на
    конкретные действия проверяют сервисы; здесь только поиск объектов.
    """

    def _get_task(self):
        if not hasattr(self, '_task_cache'):
            project = get_object_or_404(
                get_accessible_projects(self.request.user),
                pk=self.kwargs['project_id'],
            )
            self._task_cache = get_object_or_404(
                DesignTask.objects.select_related(
                    'project', 'source_section', 'target_section',
                    'author', 'assignee', 'template', 'closed_by',
                ),
                pk=self.kwargs['task_id'],
                project=project,
            )
        return self._task_cache

    def _redirect_to_task(self, task):
        """После POST — назад на карточку (спека 4.3)."""
        return redirect('storage:task_detail', task.project_id, task.pk)


def _task_card_flags(user, task):
    """UI-флаги видимости кнопок и форм карточки (спека 4.3, Этап 4).

    Общий источник для TaskDetailView и HTMX-фрагментов действий:
    сами матрица переходов, права и условия (обязательный комментарий,
    output-вложение) проверяются сервисами update_task_status /
    add_task_attachment / toggle_checklist_item — здесь только
    подсказка «какие кнопки имеет смысл показать» для текущей роли
    и статуса. Значения согласованы с интерпретацией матрицы п. 3
    в сервисе: CANCELLED недоступен из финальных (ACCEPTED/CANCELLED),
    output — только в IN_PROGRESS.
    """
    is_author = task.author_id == user.pk
    is_assignee = task.assignee_id == user.pk
    can_manage = can_view_all_tasks(user, task.project)
    status = task.status
    is_final = status in (
        DesignTask.Status.ACCEPTED, DesignTask.Status.CANCELLED,
    )
    return {
        'is_author': is_author,
        'is_assignee': is_assignee,
        'can_manage': can_manage,
        'can_start_work': is_assignee and status in (
            DesignTask.Status.ISSUED, DesignTask.Status.RETURNED,
        ),
        'can_hold': is_assignee and status == DesignTask.Status.IN_PROGRESS,
        'can_resume': is_assignee and status == DesignTask.Status.ON_HOLD,
        'can_complete': is_assignee
        and status == DesignTask.Status.IN_PROGRESS,
        'can_send_review': (is_author or can_manage)
        and status == DesignTask.Status.COMPLETED,
        'can_review': (is_author or can_manage)
        and status == DesignTask.Status.REVIEW,
        'can_cancel': (is_author or can_manage) and not is_final,
        # Вложение input — автор/ГИП/админ (правило сервиса),
        # output — только исполнитель в статусе «В работе».
        'can_add_input': is_author or can_manage,
        'can_add_output': is_assignee
        and status == DesignTask.Status.IN_PROGRESS,
        'can_toggle_checklist': is_assignee or can_manage,
    }


def _task_attachments_context(user, task):
    """Списки вложений и справочник документов для фрагментов карточки.

    select_related убирает N+1 по document/uploaded_by; для свободных
    файлов показывается только имя файла, а не путь хранения.
    """
    attachments_by_kind = {}
    for kind in (DesignTaskAttachment.Kind.INPUT, DesignTaskAttachment.Kind.OUTPUT):
        kind_attachments = list(
            task.attachments.filter(kind=kind)
            .select_related('document', 'uploaded_by')
        )
        for attachment in kind_attachments:
            if attachment.file:
                attachment.file_name = attachment.file.name.rsplit(
                    '/', 1,
                )[-1]
        attachments_by_kind[kind] = kind_attachments
    return {
        'task': task,
        'project': task.project,
        'input_attachments': attachments_by_kind[
            DesignTaskAttachment.Kind.INPUT
        ],
        'output_attachments': attachments_by_kind[
            DesignTaskAttachment.Kind.OUTPUT
        ],
        'document_choices': get_readable_documents(
            user, task.project,
        ).order_by('code'),
    }


class TaskDetailView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """Карточка задания /projects/<id>/tasks/<task_id>/ (спека 4.3, Этап 4).

    GET — только чтение: шапка (заголовок, статус-бейдж, приоритет,
    живой дедлайн), блоки «Суть», «Входные данные», «Результат»,
    «Чек-лист», «История» и панель действий. Видимость кнопок —
    UI-подсказка по роли и текущему статусу: сама матрица переходов,
    права и условия (обязательный комментарий, output-вложение)
    проверяются сервисами update_task_status / add_task_attachment /
    toggle_checklist_item, дублировать матрицу во вьюхе запрещено.
    POST-действия — в TaskStatusActionView / TaskAttachmentActionView /
    TaskChecklistActionView.
    """

    template_name = 'storage/task_detail.html'
    deadline_partial = 'storage/_task_deadline.html'

    def get(self, request, *args, **kwargs):
        task = self._get_task()
        user = request.user

        # HTMX-поллинг живого дедлайна (аудит Этапа 4): шапка опрашивает
        # этот же URL с ?partial=deadline раз в 60 секунд и заменяет
        # только слот бейджа. Эндпоинт защищён тем же LoginRequiredMixin
        # и проверкой доступа к проекту в _get_task (чужой проект → 404).
        if request.GET.get('partial') == 'deadline':
            return render(request, self.deadline_partial, {
                'task': task,
                'deadline': _design_task_deadline(task),
            })

        flags = _task_card_flags(user, task)
        attachments_context = _task_attachments_context(user, task)

        # История: статусы в логе — CharField без choices (спека 2.2),
        # подписи и бейджи подставляем здесь, чтобы шаблон не собирал
        # их сам (тот же TASK_STATUS_BADGES, что в шапке и списке).
        status_labels = dict(DesignTask.Status.choices)
        status_logs = list(task.status_logs.select_related('changed_by'))
        for log in status_logs:
            log.old_label = status_labels.get(log.old_status, log.old_status)
            log.new_label = status_labels.get(log.new_status, log.new_status)
            log.old_badge = TASK_STATUS_BADGES.get(
                log.old_status, 'text-bg-secondary',
            )
            log.new_badge = TASK_STATUS_BADGES.get(
                log.new_status, 'text-bg-secondary',
            )

        checklist_items = list(task.checklist_items.order_by('id'))

        # P-3 (Спека P3 п. 3): блок «Источники» — письма-источники задания
        # (EmailTaskLink) и черновик ответа «Re: …». Импорт на уровне
        # функции: storage не зависит от mail на уровне модуля.
        from mail.domain.services import can_convert_email

        email_sources = list(
            task.email_links.select_related(
                'incoming_email__email_account',
            ).order_by('pk')
        )
        reply_subject = ''
        if email_sources:
            source_subject = email_sources[0].incoming_email.subject or '(без темы)'
            reply_subject = (
                source_subject
                if source_subject.lower().startswith('re:')
                else f'Re: {source_subject}'
            )

        context = {
            'task': task,
            'project': task.project,
            'status_badge': TASK_STATUS_BADGES.get(
                task.status, 'text-bg-secondary',
            ),
            'deadline': _design_task_deadline(task),
            'input_attachments': attachments_context['input_attachments'],
            'output_attachments': attachments_context['output_attachments'],
            'document_choices': attachments_context['document_choices'],
            'checklist_items': checklist_items,
            'checklist_total': len(checklist_items),
            'checklist_done': sum(
                1 for item in checklist_items if item.is_done
            ),
            'status_logs': status_logs,
            'email_sources': email_sources,
            'can_reply_email': bool(email_sources) and can_convert_email(user),
            'reply_subject': reply_subject,
        }
        context.update(flags)
        return render(request, self.template_name, context)


# --- Этап 6 (спека 4.4): дашборд ГИПа -------------------------------------

# Причины попадания в таблицу «Требуют внимания» → бейдж и подпись.
# Классы — те же Bootstrap-бейджи, что и TASK_STATUS_BADGES (без нового CSS).
TASK_ATTENTION_BADGES = {
    'overdue': 'text-bg-danger',
    'review': 'text-bg-warning',
    'on_hold': 'text-bg-info',
    'blocked': 'text-bg-secondary',
}
TASK_ATTENTION_LABELS = {
    'overdue': 'Просрочено',
    'review': 'Ожидает проверки',
    'on_hold': 'На уточнении',
    'blocked': 'Блокировано замечанием',
}


def _safe_excel_value(value):
    """Защита от Formula Injection (как в реестре замечаний): строка,
    начинающаяся с =, +, - или @, экранируется апострофом."""
    if value is None:
        return ''
    if not isinstance(value, str):
        return value
    if value[:1] in ('=', '+', '-', '@'):
        return "'" + value
    return value


class TaskDashboardView(LoginRequiredMixin, View):
    """Дашборд ГИПа /projects/<id>/tasks/dashboard/ (спека 4.4, Этап 6).

    Сводка — task_summary_for_gip (5 карточек), таблица «Требуют
    внимания» — tasks_requiring_attention. Доступ: только ГИП проекта
    или админ (can_view_all_tasks) — прочие участники получают 403,
    пользователи вне компании проекта — 404 (проект не виден через
    get_accessible_projects, как и на остальных задачных вьюхах).
    Метрики определяются сервисами; вьюха только готовит подписи,
    бейджи и переходы на вкладку «Задания».
    """

    template_name = 'storage/task_dashboard.html'

    def get(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user).prefetch_related(
                Prefetch(
                    'memberships',
                    queryset=ProjectMembership.objects.select_related('user'),
                ),
            ),
            pk=project_id,
        )
        if not can_view_all_tasks(request.user, project):
            raise PermissionDenied(
                "Дашборд ГИПа доступен только ГИПу или админу проекта"
            )
        summary = task_summary_for_gip(project)
        attention = tasks_requiring_attention(project)
        for task in attention:
            task.status_badge = TASK_STATUS_BADGES.get(
                task.status, 'text-bg-secondary',
            )
            task.reason_badge = TASK_ATTENTION_BADGES[task.attention_reason]
            task.reason_label = TASK_ATTENTION_LABELS[task.attention_reason]
        rfi_summary = rfi_summary_for_gip(project)
        rfi_attention = rfis_requiring_attention(project)
        for rfi in rfi_attention:
            rfi.reason_badge = RFI_ATTENTION_BADGES[rfi.attention_reason]
            rfi.reason_label = RFI_ATTENTION_LABELS[rfi.attention_reason]
        open_rfi_count = sum(
            rfi_summary[s] for s in ('open', 'sent', 'answered', 'registered', 'escalated')
        )
        context = {
            'project': project,
            'summary': summary,
            'summary_cards': self._summary_cards(summary),
            'status_chips': self._status_chips(summary),
            'attention': attention,
            'rfi_summary': rfi_summary,
            'rfi_attention': rfi_attention,
            'rfi_open_count': open_rfi_count,
            'today': timezone.localdate(),
        }
        return render(request, self.template_name, context)

    @staticmethod
    def _summary_cards(summary):
        """Пять карточек сводки (спека 4.4): Всего / В работе /
        На проверке / Просрочено / На уточнении."""
        by_status = summary['by_status']
        return [
            {
                'key': 'total',
                'label': 'Всего',
                'value': summary['total'],
                'icon': 'bi-list-task',
            },
            {
                'key': 'in_progress',
                'label': 'В работе',
                'value': by_status.get(DesignTask.Status.IN_PROGRESS, 0),
                'icon': 'bi-play',
            },
            {
                'key': 'awaiting_review',
                'label': 'На проверке',
                'value': summary['awaiting_review'],
                'icon': 'bi-eye',
            },
            {
                'key': 'overdue',
                'label': 'Просрочено',
                'value': summary['overdue'],
                'icon': 'bi-exclamation-triangle',
            },
            {
                'key': 'on_hold',
                'label': 'На уточнении',
                'value': summary['on_hold'],
                'icon': 'bi-pause',
            },
        ]

    @staticmethod
    def _status_chips(summary):
        """Чипы по всем 9 статусам (решение D3 плана Этапа 6): клик
        ведёт на вкладку «Задания» с фильтром ?tab=tasks&status=X."""
        by_status = summary['by_status']
        return [
            {
                'value': value,
                'label': label,
                'count': by_status.get(value, 0),
            }
            for value, label in DesignTask.Status.choices
        ]


class TaskDashboardExportView(LoginRequiredMixin, View):
    """Экспорт открытых заданий в Excel (спека 4.4, Этап 6).

    Данные — list_tasks('all') (сервис сам проверяет права ГИП/админ
    и тянет select_related), фильтр не-терминальных статусов
    (_NOT_TERMINAL_TASK_STATUSES, решение D4: DRAFT…RETURNED, включая
    COMPLETED — ожидает проверки). Книга — по образцу реестра
    замечаний: жирная шапка, hyperlink на карточку задания, красный
    шрифт у просрочки, ширины колонок, BytesIO → FileResponse.
    """

    def get(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        if not can_view_all_tasks(request.user, project):
            raise PermissionDenied(
                "Дашборд ГИПа доступен только ГИПу или админу проекта"
            )
        today = timezone.localdate()
        tasks = [
            task for task in list_tasks(project, request.user, 'all')
            if task.status in _NOT_TERMINAL_TASK_STATUSES
        ]
        # Срок по возрастанию (без срока — в конец), затем новые раньше.
        tasks.sort(key=lambda t: (
            t.due_date is None, t.due_date or today,
            -t.created_at.timestamp(),
        ))

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Открытые задания'

        headers = [
            '№', 'Задание', 'Источник', 'Цель', 'Автор', 'Исполнитель',
            'Приоритет', 'Статус', 'Срок', 'Просрочено', 'Создано',
            'Суть (кратко)',
        ]
        sheet.append(headers)

        header_fill = PatternFill(start_color='0056B3', end_color='0056B3', fill_type='solid')
        header_font = Font(bold=True, color='FFFFFF')
        thin_border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin'),
        )
        alt_fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')

        HEADER_COLS = 12
        for col_idx in range(1, HEADER_COLS + 1):
            cell = sheet.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
            cell.border = thin_border

        sheet.auto_filter.ref = f'A1:L{max(1, len(tasks))}'

        for row, task in enumerate(tasks, start=2):
            for col_idx in range(1, HEADER_COLS + 1):
                sheet.cell(row=row, column=col_idx).border = thin_border

            if row % 2 == 0:
                for col_idx in range(1, HEADER_COLS + 1):
                    sheet.cell(row=row, column=col_idx).fill = alt_fill

        for row, task in enumerate(tasks, start=2):
            sheet.cell(row=row, column=1, value=row - 1)

            title_cell = sheet.cell(
                row=row, column=2,
                value=_safe_excel_value(f'{task.title}\n#{task.pk}'),
            )
            title_cell.hyperlink = request.build_absolute_uri(
                reverse('storage:task_detail', args=[project.pk, task.pk])
            )
            title_cell.font = Font(color=EXCEL_LINK, underline='single')
            title_cell.alignment = Alignment(wrap_text=True, vertical='top')

            sheet.cell(
                row=row, column=3,
                value=f'{task.source_section.code} — '
                      f'{task.source_section.name}',
            )
            sheet.cell(
                row=row, column=4,
                value=f'{task.target_section.code} — '
                      f'{task.target_section.name}',
            )
            sheet.cell(
                row=row, column=5,
                value=task.author.get_full_name() or task.author.username,
            )
            sheet.cell(
                row=row, column=6,
                value=(
                    task.assignee.get_full_name()
                    or task.assignee.username
                ) if task.assignee else '',
            )
            sheet.cell(row=row, column=7, value=task.get_priority_display())
            sheet.cell(row=row, column=8, value=task.get_status_display())
            sheet.cell(
                row=row, column=9,
                value=task.due_date.strftime('%d.%m.%Y')
                if task.due_date else '',
            )
            overdue = bool(task.due_date and task.due_date < today)
            overdue_cell = sheet.cell(
                row=row, column=10, value='да' if overdue else '',
            )
            if overdue:
                overdue_cell.font = Font(color=EXCEL_OVERDUE_TEXT, bold=True)
            sheet.cell(
                row=row, column=11,
                value=timezone.localtime(task.created_at).strftime('%d.%m.%Y'),
            )
            essence_cell = sheet.cell(
                row=row, column=12,
                value=_safe_excel_value(task.description[:200]),
            )
            essence_cell.alignment = Alignment(wrap_text=True, vertical='top')

        for column, width in {
            'A': 5, 'B': 40, 'C': 24, 'D': 24, 'E': 24, 'F': 24,
            'G': 14, 'H': 18, 'I': 14, 'J': 14, 'K': 14, 'L': 50,
        }.items():
            sheet.column_dimensions[column].width = width

        buffer = BytesIO()
        workbook.save(buffer)
        buffer.seek(0)

        filename = 'reestr_zadanij_{code}.xlsx'.format(
            code=get_valid_filename(project.code or project.pk),
        )
        return FileResponse(
            buffer,
            as_attachment=True,
            filename=filename,
            content_type=(
                'application/vnd.openxmlformats-officedocument'
                '.spreadsheetml.sheet'
            ),
        )


# ─── M6: экспорт «Матрицы заданий» (XLSX/PDF) и ИИ-сводка ────────────────────
# План :283, решения Координатора 1–5: одна вьюха ?format=xlsx|pdf (без
# дефолта, невалидное значение → 404), гейт как у TaskDashboardExportView,
# один лист/страница — решётка (оси без COMMON, 4 счётчика), итоги
# строк/столбцов, блок сводки (5 показателей matrix_summary), легенда.
# Построчные списки задач по парам не включаются; составы просрочки Р2
# не унифицируются с Сводкой. HTML @media print не делается.


def _matrix_cell_text(cell):
    """Текст ячейки выгрузки: статус + четыре счётчика (К3/Ф3)."""
    label = CELL_STATUS_LABELS.get(cell['status'], cell['status'])
    return (
        f'{label}\n'
        f"всего {cell['total']} · в работе {cell['in_progress']} · "
        f"просрочено {cell['overdue']} · завершено {cell['done']}"
    )


def _matrix_totals_text(totals):
    """Текст итога строки/столбца решётки."""
    return (
        f"всего {totals['total']} · в работе {totals['in_progress']} · "
        f"просрочено {totals['overdue']} · завершено {totals['done']}"
    )


def _matrix_pdf_font():
    """TTF-шрифт с кириллицей для PDF-выгрузки матрицы.

    Порядок поиска — по прецеденту ai_checks/domain/services.py:1035
    (`_register_cyrillic_font`): static/fonts/GolosText-Regular.ttf →
    DejaVuSans.ttf → системный DejaVuSans. Возвращает пару (regular, bold);
    bold может совпадать с regular. Без TTF — RuntimeError (битая
    кириллица в PDF хуже честного сбоя экспорта).
    """
    import sys
    from pathlib import Path

    from django.conf import settings as dj_settings

    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    roots = []
    base_dir = getattr(dj_settings, 'BASE_DIR', None)
    if base_dir is not None:
        roots.append(Path(base_dir))
    roots.append(Path(__file__).resolve().parents[2])

    regular_candidates = []
    bold_candidates = []
    for root in roots:
        fonts_dir = root / 'static' / 'fonts'
        regular_candidates.extend([
            ('GolosText', fonts_dir / 'GolosText-Regular.ttf'),
            ('GolosText', fonts_dir / 'GolosText.ttf'),
            ('DejaVuSans', fonts_dir / 'DejaVuSans.ttf'),
        ])
        bold_candidates.extend([
            ('GolosText-Bold', fonts_dir / 'GolosText-Bold.ttf'),
            ('DejaVuSans-Bold', fonts_dir / 'DejaVuSans-Bold.ttf'),
        ])
    if sys.platform != 'win32':
        system_fonts = Path('/usr/share/fonts/truetype/dejavu')
        regular_candidates.append(
            ('DejaVuSans', system_fonts / 'DejaVuSans.ttf'),
        )
        bold_candidates.append(
            ('DejaVuSans-Bold', system_fonts / 'DejaVuSans-Bold.ttf'),
        )

    for name, path in regular_candidates:
        if not path.exists():
            continue
        pdfmetrics.registerFont(TTFont(name, str(path)))
        bold_name = name
        for bold_name_candidate, bold_path in bold_candidates:
            if bold_path.exists():
                pdfmetrics.registerFont(
                    TTFont(bold_name_candidate, str(bold_path)),
                )
                bold_name = bold_name_candidate
                break
        addMapping(name, 0, 0, name)
        addMapping(name, 1, 0, bold_name)
        return name, bold_name

    searched = '\n'.join(f'  - {path}' for _name, path in regular_candidates)
    raise RuntimeError(
        'Экспорт PDF матрицы недоступен: не найден TTF-шрифт с кириллицей. '
        'Положите GolosText-Regular.ttf или DejaVuSans.ttf в static/fonts/. '
        f'Проверенные пути:\n{searched}'
    )


def _matrix_export_xlsx(project, matrix):
    """XLSX «Матрицы заданий»: один лист — решётка, итоги, сводка, легенда."""
    sections = matrix['sections']
    cells = matrix['cells']
    today = matrix['today']

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Матрица заданий'

    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin'),
    )
    header_fill = PatternFill(start_color='0056B3', end_color='0056B3', fill_type='solid')
    header_font = Font(bold=True, color='FFFFFF')
    alt_fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')

    # Шапка листа (термин «Сводка», Р8: без слова «дашборд»).
    title = (
        f'Матрица заданий — {project.name} '
        f'(сводка на {today.strftime("%d.%m.%Y")})'
    )
    sheet.cell(row=1, column=1, value=title).font = Font(bold=True)

    # Решётка: строки — источники, колонки — цели (оси без COMMON).
    grid_start_row = 3
    grid_start_col = 2
    header_row = grid_start_row
    corner = sheet.cell(
        row=header_row, column=grid_start_col, value='Источник \\ Цель',
    )
    corner.font = header_font
    corner.fill = header_fill
    corner.border = thin_border
    for col_index, target in enumerate(sections, start=grid_start_col + 1):
        head = sheet.cell(
            row=header_row, column=col_index,
            value=_safe_excel_value(f'{target.code} — {target.name}'),
        )
        head.font = header_font
        head.fill = header_fill
        head.border = thin_border
    totals_head_top = sheet.cell(
        row=header_row, column=grid_start_col + len(sections) + 1, value='Итог',
    )
    totals_head_top.font = header_font
    totals_head_top.fill = header_fill
    totals_head_top.border = thin_border

    for row_index, row in enumerate(sections, start=header_row + 1):
        row_cells = []
        source_head = sheet.cell(
            row=row_index, column=grid_start_col,
            value=_safe_excel_value(f'{row.code} — {row.name}'),
        )
        source_head.font = header_font
        source_head.fill = header_fill
        source_head.border = thin_border
        for col_index, target in enumerate(sections, start=grid_start_col + 1):
            cell = sheet.cell(row=row_index, column=col_index)
            cell.border = thin_border
            if row.pk == target.pk:
                cell.value = '—'
                continue
            pair = cells.get((row.pk, target.pk))
            if pair is None:
                cell.value = '—'
                continue
            row_cells.append(pair)
            cell.value = _safe_excel_value(_matrix_cell_text(pair))
            cell.alignment = Alignment(wrap_text=True, vertical='top')
            if (row_index - header_row) % 2 == 0:
                cell.fill = alt_fill
        totals = sheet.cell(
            row=row_index, column=grid_start_col + len(sections) + 1,
            value=_safe_excel_value(_matrix_totals_text(matrix_sum(row_cells))),
        )
        totals.font = Font(bold=True)
        totals.border = thin_border
        totals.alignment = Alignment(wrap_text=True, vertical='top')

    totals_row = header_row + len(sections) + 1
    totals_head = sheet.cell(
        row=totals_row, column=grid_start_col, value='Итог по столбцу',
    )
    totals_head.font = Font(bold=True)
    totals_head.border = thin_border
    for col_index, target in enumerate(sections, start=grid_start_col + 1):
        column_cells = [
            cells.get((source.pk, target.pk))
            for source in sections
            if source.pk != target.pk
        ]
        column_cells = [cell for cell in column_cells if cell is not None]
        cell = sheet.cell(
            row=totals_row, column=col_index,
            value=_safe_excel_value(
                _matrix_totals_text(matrix_sum(column_cells)),
            ),
        )
        cell.font = Font(bold=True)
        cell.border = thin_border
        cell.alignment = Alignment(wrap_text=True, vertical='top')

    # Блок сводки: ровно 5 показателей matrix_summary (решение 4).
    summary_row = totals_row + 2
    sheet.cell(row=summary_row, column=grid_start_col, value='Сводка').font = (
        Font(bold=True)
    )
    summary = matrix_summary(sections, cells)
    summary_lines = [
        f"Всего задач в парах: {summary['total_tasks']}",
        f"Просрочено задач: {summary['overdue_tasks']}",
        f"Пар с просрочкой: {summary['overdue_pairs']}",
        f"Пар в доработке или паузе: {summary['rework_wait_pairs']}",
        f"Завершено задач: {summary['done_tasks']}",
    ]
    for offset, line in enumerate(summary_lines, start=1):
        sheet.cell(row=summary_row + offset, column=grid_start_col, value=line)

    # Легенда под решёткой: 7 статусов — слово + краткое правило (§4.4).
    legend_row = summary_row + len(summary_lines) + 2
    sheet.cell(row=legend_row, column=grid_start_col, value='Легенда').font = (
        Font(bold=True)
    )
    for offset, (status, rule) in enumerate(MATRIX_LEGEND_RULES.items(), start=1):
        label = CELL_STATUS_LABELS.get(status, status)
        sheet.cell(
            row=legend_row + offset, column=grid_start_col,
            value=f'{label} — {rule}',
        )

    sheet.column_dimensions['A'].width = 3
    sheet.column_dimensions['B'].width = 26
    for index in range(len(sections) + 1):
        letter = sheet.cell(
            row=1, column=grid_start_col + 1 + index,
        ).column_letter
        sheet.column_dimensions[letter].width = 30

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = 'matrix_zadanij_{code}.xlsx'.format(
        code=get_valid_filename(project.code or project.pk),
    )
    return FileResponse(
        buffer,
        as_attachment=True,
        filename=filename,
        content_type=(
            'application/vnd.openxmlformats-officedocument'
            '.spreadsheetml.sheet'
        ),
    )


def _matrix_export_pdf(project, matrix):
    """PDF «Матрицы заданий»: та же структура одной страницей (reportlab)."""
    import io

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    font, font_bold = _matrix_pdf_font()
    sections = matrix['sections']
    cells = matrix['cells']
    today = matrix['today']

    styles = {
        'title': ParagraphStyle(
            'matrix-title', fontName=font_bold, fontSize=11, leading=14,
        ),
        'heading': ParagraphStyle(
            'matrix-heading', fontName=font_bold, fontSize=9, leading=11,
        ),
        'cell': ParagraphStyle(
            'matrix-cell', fontName=font, fontSize=6, leading=7.5,
        ),
        'text': ParagraphStyle(
            'matrix-text', fontName=font, fontSize=8, leading=10.5,
        ),
    }

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title='Матрица заданий',
        author='СОД',
    )
    story = [
        Paragraph(
            f'Матрица заданий — {project.name} '
            f'(сводка на {today.strftime("%d.%m.%Y")})',
            styles['title'],
        ),
        Spacer(1, 4 * mm),
    ]

    grid_data = [[
        Paragraph('<b>Источник \\ Цель</b>', styles['cell']),
        *[
            Paragraph(
                f'<b>{section.code} — {section.name}</b>', styles['cell'],
            )
            for section in sections
        ],
        Paragraph('<b>Итог</b>', styles['cell']),
    ]]
    for source in sections:
        row_cells = []
        cells_row = [
            Paragraph(f'<b>{source.code} — {source.name}</b>', styles['cell']),
        ]
        for target in sections:
            if source.pk == target.pk:
                cells_row.append(Paragraph('—', styles['cell']))
                continue
            pair = cells.get((source.pk, target.pk))
            if pair is None:
                cells_row.append(Paragraph('—', styles['cell']))
                continue
            row_cells.append(pair)
            text = _matrix_cell_text(pair).replace('\n', '<br/>')
            cells_row.append(Paragraph(text, styles['cell']))
        totals = matrix_sum(row_cells)
        cells_row.append(Paragraph(
            _matrix_totals_text(totals).replace('\n', '<br/>'),
            styles['cell'],
        ))
        grid_data.append(cells_row)

    column_totals_row = [
        Paragraph('<b>Итог по столбцу</b>', styles['cell']),
    ]
    for target in sections:
        column_cells = [
            cells.get((source.pk, target.pk))
            for source in sections
            if source.pk != target.pk
        ]
        column_cells = [cell for cell in column_cells if cell is not None]
        column_totals_row.append(Paragraph(
            _matrix_totals_text(matrix_sum(column_cells)).replace('\n', '<br/>'),
            styles['cell'],
        ))
    column_totals_row.append(Paragraph('', styles['cell']))
    grid_data.append(column_totals_row)

    grid_style = TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0056B3')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BACKGROUND', (0, 1), (0, -1), colors.HexColor('#0056B3')),
        ('TEXTCOLOR', (0, 1), (0, -1), colors.white),
        ('BACKGROUND', (-1, 1), (-1, -2), colors.HexColor('#F2F2F2')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F2F2F2')),
    ])
    story.append(Table(grid_data, style=grid_style, hAlign='LEFT'))
    story.append(Spacer(1, 5 * mm))

    summary = matrix_summary(sections, cells)
    story.append(Paragraph('Сводка', styles['heading']))
    for line in (
        f"Всего задач в парах: {summary['total_tasks']}",
        f"Просрочено задач: {summary['overdue_tasks']}",
        f"Пар с просрочкой: {summary['overdue_pairs']}",
        f"Пар в доработке или паузе: {summary['rework_wait_pairs']}",
        f"Завершено задач: {summary['done_tasks']}",
    ):
        story.append(Paragraph(line, styles['text']))
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph('Легенда', styles['heading']))
    for status, rule in MATRIX_LEGEND_RULES.items():
        label = CELL_STATUS_LABELS.get(status, status)
        story.append(Paragraph(f'{label} — {rule}', styles['text']))

    doc.build(story)
    buffer.seek(0)
    filename = 'matrix_zadanij_{code}.pdf'.format(
        code=get_valid_filename(project.code or project.pk),
    )
    return FileResponse(
        buffer,
        as_attachment=True,
        filename=filename,
        content_type='application/pdf',
    )


class MatrixExportView(LoginRequiredMixin, View):
    """Выгрузка «Матрицы заданий» в XLSX/PDF (M6, план :283).

    GET /projects/<id>/tasks/matrix/export/?format=xlsx|pdf — одна вьюха;
    format обязателен, невалидное значение → 404 (дефолта нет, решение 3).
    Гейт — как у TaskDashboardExportView: только ГИП/админ проекта (403).
    Данные — tasks_matrix_for_project на лету (без новых SQL и моделей).
    """

    def get(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        if not can_view_all_tasks(request.user, project):
            raise PermissionDenied(
                'Матрица заданий доступна только ГИПу или админу проекта'
            )
        export_format = request.GET.get('format') or ''
        if export_format not in ('xlsx', 'pdf'):
            raise Http404('Параметр format обязателен: xlsx или pdf')
        matrix = tasks_matrix_for_project(project)
        if export_format == 'xlsx':
            return _matrix_export_xlsx(project, matrix)
        return _matrix_export_pdf(project, matrix)


class TaskDashboardApiView(LoginRequiredMixin, View):
    """JSON API сводки по заданиям для ГИП-Ассистента (спека 4.4, Этап 6).

    GET /projects/<id>/tasks/dashboard/api/ → {
        "summary": { "total": N, "overdue": N, "on_hold": N, "awaiting_review": N },
        "tasks_requiring_attention": [ { "id", "title", "reason", ... } ]
    }
    Доступ — только ГИП/админ проекта.
    """

    def get(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        if not can_view_all_tasks(request.user, project):
            return JsonResponse({'error': 'Forbidden'}, status=403)

        summary = task_summary_for_gip(project)
        attention = tasks_requiring_attention(project)
        today = timezone.localdate()

        return JsonResponse({
            'summary': {
                'total': summary['total'],
                'overdue': summary['overdue'],
                'on_hold': summary['on_hold'],
                'awaiting_review': summary['awaiting_review'],
            },
            'tasks_requiring_attention': [
                {
                    'id': t.pk,
                    'title': t.title,
                    'reason': t.attention_reason,
                    'reason_label': TASK_ATTENTION_LABELS.get(
                        t.attention_reason, t.attention_reason,
                    ),
                    'status': t.status,
                    'status_label': t.get_status_display(),
                    'assignee': (
                        t.assignee.get_full_name() or t.assignee.username
                    ) if t.assignee else None,
                    'due_date': (
                        t.due_date.isoformat() if t.due_date else None
                    ),
                    'is_overdue': bool(
                        t.due_date and t.due_date < today
                    ),
                    'overdue_days': (
                        (today - t.due_date).days
                        if t.due_date and t.due_date < today
                        else 0
                    ),
                    'url': request.build_absolute_uri(
                        reverse(
                            'storage:task_detail',
                            args=[project.pk, t.pk],
                        )
                    ),
                }
                for t in attention
            ],
        })


# --- RFI (Request For Information) — Этап R2 ---------------------------------

RFI_STATUS_BADGES = {
    'open': 'text-bg-secondary',
    'sent': 'text-bg-primary',
    'answered': 'text-bg-info',
    'registered': 'text-bg-success',
    'closed': 'text-bg-dark',
    'escalated': 'text-bg-danger',
}

RFI_ATTENTION_BADGES = {
    'overdue_sent': 'text-bg-danger',
    'escalated': 'text-bg-danger',
}

RFI_ATTENTION_LABELS = {
    'overdue_sent': 'Просрочен',
    'escalated': 'Эскалирован',
}

_RFI_OPEN_STATUSES = ('open', 'sent', 'answered', 'registered', 'escalated')


class RfiCreateView(LoginRequiredMixin, View):
    """Форма создания RFI."""

    template_name = 'storage/rfi_form.html'

    def _get_project(self, request, project_id):
        return get_object_or_404(
            get_accessible_projects(request.user), pk=project_id,
        )

    def get(self, request, project_id):
        project = self._get_project(request, project_id)
        if not _rfi_can_create(request.user, project):
            raise PermissionDenied()
        members = project.memberships.select_related('user').order_by(
            'user__last_name', 'user__first_name', 'user__username',
        )
        return render(request, self.template_name, {
            'project': project,
            'assignee_choices': members,
        })

    def post(self, request, project_id):
        project = self._get_project(request, project_id)
        if not _rfi_can_create(request.user, project):
            raise PermissionDenied()
        assignee_pk = request.POST.get('assignee') or None
        assignee = (
            get_user_model().objects.filter(pk=assignee_pk).first()
            if assignee_pk else None
        )
        rfi_due_date = request.POST.get('rfi_due_date') or None
        from datetime import datetime as _dt

        if rfi_due_date:
            try:
                rfi_due_date = _dt.strptime(rfi_due_date, '%Y-%m-%d').date()
            except (ValueError, TypeError):
                rfi_due_date = None
        try:
            rfi = create_rfi(
                request.user, project,
                subject=request.POST.get('subject', ''),
                reason=request.POST.get('reason', ''),
                assignee=assignee,
                rfi_due_date=rfi_due_date,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
            return self.get(request, project_id)
        file = request.FILES.get('document_request')
        if file:
            try:
                upload_rfi_document(request.user, rfi, 'request', file)
            except (PermissionDenied, ValueError) as exc:
                messages.warning(request, f'RFI создан, но файл не загружен: {exc}')
        messages.success(
            request,
            f'Запрос информации RFI-{rfi.number:02d} создан',
        )
        return redirect('storage:rfi_detail', project_id=project.pk, rfi_id=rfi.pk)


class RfiDetailView(LoginRequiredMixin, View):
    """Карточка RFI."""

    template_name = 'storage/rfi_detail.html'

    def get(self, request, project_id, rfi_id):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id,
        )
        rfi = get_object_or_404(RfiTask, pk=rfi_id, project=project)
        status_badge = RFI_STATUS_BADGES.get(rfi.status, 'text-bg-secondary')
        logs = RfiStatusLog.objects.filter(rfi=rfi).select_related('changed_by')
        rfi_folder = Folder.objects.filter(
            project=project, name='Запросы информации (RFI)', is_deleted=False,
        ).first()
        folder_documents = []
        if rfi_folder:
            folder_documents = Document.objects.filter(
                project=project, folder=rfi_folder, is_deleted=False,
            ).exclude(
                pk__in=filter(None, [rfi.document_request_id, rfi.document_response_id]),
            )
        return render(request, self.template_name, {
            'project': project,
            'rfi': rfi,
            'status_badge': status_badge,
            'logs': logs,
            'folder_documents': folder_documents,
            'rfi_actions': self._available_actions(request.user, rfi),
        })

    def _available_actions(self, user, rfi):
        """Список доступных кнопок по матрице переходов и правам."""
        from storage.domain.services import _rfi_check_can_change

        if not _rfi_check_can_change(rfi, user):
            return []
        actions = []
        if rfi.status == 'open':
            actions.append({'action': 'send', 'label': 'Отправить Заказчику', 'requires_file': True})
            actions.append({'action': 'close', 'label': 'Отменить (закрыть)', 'requires_comment': True})
        if rfi.status == 'sent':
            actions.append({'action': 'answer', 'label': 'Ответ получен'})
            actions.append({'action': 'escalate', 'label': 'Эскалировать', 'requires_comment': True})
        if rfi.status == 'escalated':
            actions.append({'action': 'answer', 'label': 'Ответ получен'})
            actions.append({'action': 'close', 'label': 'Закрыть'})
        if rfi.status == 'answered':
            actions.append({'action': 'register', 'label': 'Зарегистрировать ИД', 'requires_file': True})
            actions.append({'action': 'escalate', 'label': 'Эскалировать', 'requires_comment': True})
        if rfi.status == 'registered':
            actions.append({'action': 'close', 'label': 'Закрыть'})
        return actions


class RfiStatusActionView(LoginRequiredMixin, View):
    """POST действие над RFI (send/answer/register/escalate/close)."""

    def post(self, request, project_id, rfi_id):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id,
        )
        rfi = get_object_or_404(RfiTask, pk=rfi_id, project=project)
        action = request.POST.get('action', '')
        comment = request.POST.get('comment', '')
        try:
            if action == 'send':
                result = send_rfi(request.user, rfi, comment)
            elif action == 'answer':
                result = answer_rfi(request.user, rfi, comment)
            elif action == 'register':
                doc_id = request.POST.get('document_id') or ''
                if doc_id:
                    doc = get_object_or_404(Document, pk=doc_id, project=project)
                    result = register_rfi_response(request.user, rfi, doc)
                else:
                    messages.error(request, 'Выберите документ с ответом')
                    return redirect('storage:rfi_detail', project_id=project.pk, rfi_id=rfi.pk)
            elif action == 'escalate':
                result = escalate_rfi(request.user, rfi, comment)
            elif action == 'close':
                result = close_rfi(request.user, rfi, comment)
            else:
                messages.error(request, f'Неизвестное действие: {action}')
                return redirect('storage:rfi_detail', project_id=project.pk, rfi_id=rfi.pk)
            messages.success(request, f'Статус изменён: {result.get_status_display()}')
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect('storage:rfi_detail', project_id=project.pk, rfi_id=rfi.pk)


class RfiDocumentActionView(LoginRequiredMixin, View):
    """Загрузка/привязка документа к RFI."""

    def post(self, request, project_id, rfi_id):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id,
        )
        rfi = get_object_or_404(RfiTask, pk=rfi_id, project=project)
        kind = request.POST.get('kind', '')
        if kind not in ('request', 'response'):
            messages.error(request, 'Неизвестный тип документа')
            return redirect('storage:rfi_detail', project_id=project.pk, rfi_id=rfi.pk)
        file = request.FILES.get('file')
        if file:
            try:
                upload_rfi_document(request.user, rfi, kind, file)
                messages.success(
                    request,
                    f'Документ {"запроса" if kind == "request" else "ответа"} загружен',
                )
            except (PermissionDenied, ValueError) as exc:
                messages.error(request, str(exc))
        else:
            doc_id = request.POST.get('document_id') or ''
            if doc_id:
                doc = get_object_or_404(Document, pk=doc_id, project=project)
                try:
                    attach_rfi_document(request.user, rfi, kind, doc)
                    messages.success(request, 'Документ привязан')
                except (PermissionDenied, ValueError) as exc:
                    messages.error(request, str(exc))
            else:
                messages.error(request, 'Выберите файл или существующий документ')
        return redirect('storage:rfi_detail', project_id=project.pk, rfi_id=rfi.pk)


class TaskStatusActionView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """POST-смена статуса с карточки (спека 4.3, Этап 4).

    Тонкая вьюха над update_task_status: матрица переходов, права,
    обязательный комментарий и требование output-вложения остаются в
    сервисе. Ошибки сервиса показываются пользователю через messages;
    при ошибке статус не меняется. После успеха — redirect на карточку.
    """

    def post(self, request, *args, **kwargs):
        task = self._get_task()
        new_status = (request.POST.get('new_status') or '').strip()
        comment = request.POST.get('comment') or ''
        try:
            update_task_status(request.user, task, new_status, comment)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'Статус задания #{task.pk}: {task.get_status_display()}.',
            )
        return self._redirect_to_task(task)


class TaskAttachmentActionView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """POST-загрузка вложения input/output с карточки (спека 4.3, Этап 4).

    Тонкая вьюха над add_task_attachment: права по kind и статус для
    output проверяет сервис. Вьюха отвечает только за форму запроса:
    с карточки разрешены kind input/output (comment — не форма
    карточки), белый список расширений и лимит размера — те же
    константы, что у версий документов (ALLOWED_UPLOAD_EXTENSIONS /
    MAX_UPLOAD_SIZE). Поле document — опциональный select из
    документов проекта (вьюха проверяет принадлежность документу
    проекта; свободный файл — без привязки).

    HTMX: формы загрузки уходят hx-post'ом — в ответ отдаётся
    обновлённый фрагмент карточки вложений (_task_input_card.html /
    _task_output_card.html) с сообщением результата. Без HTMX —
    классический redirect с messages (прогрессивное улучшение).
    """

    input_fragment = 'storage/_task_input_card.html'
    output_fragment = 'storage/_task_output_card.html'

    def _fragment_response(self, request, task, kind, message, tags):
        """Фрагмент карточки вложений для HTMX-ответа."""
        context = _task_attachments_context(request.user, task)
        context.update(_task_card_flags(request.user, task))
        context['fragment_message'] = message
        context['fragment_message_tags'] = tags
        template = (
            self.input_fragment
            if kind == DesignTaskAttachment.Kind.INPUT
            else self.output_fragment
        )
        return render(request, template, context)

    def _validate_upload_file(self, file):
        """Расширение и размер — та же политика, что у версий документов."""
        filename = getattr(file, 'name', '') or ''
        extension = (
            filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        )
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

    def post(self, request, *args, **kwargs):
        task = self._get_task()
        kind = (request.POST.get('kind') or '').strip()
        is_htmx = bool(request.htmx)

        if kind not in (
            DesignTaskAttachment.Kind.INPUT,
            DesignTaskAttachment.Kind.OUTPUT,
        ):
            error = 'Недопустимый тип вложения для карточки задания.'
            if is_htmx:
                return self._fragment_response(request, task, kind, error, 'error')
            messages.error(request, error)
            return self._redirect_to_task(task)

        file = request.FILES.get('file')
        if file is not None:
            try:
                self._validate_upload_file(file)
            except ValueError as exc:
                if is_htmx:
                    return self._fragment_response(request, task, kind, str(exc), 'error')
                messages.error(request, str(exc))
                return self._redirect_to_task(task)

        document = None
        raw_document = (request.POST.get('document') or '').strip()
        if raw_document:
            document = Document.objects.filter(
                project_id=task.project_id,
                pk=raw_document,
                is_deleted=False,
            ).first() if raw_document.isdigit() else None
            if document is None:
                error = 'Документ не найден в этом проекте.'
                if is_htmx:
                    return self._fragment_response(request, task, kind, error, 'error')
                messages.error(
                    request, error,
                )
                return self._redirect_to_task(task)

        try:
            attachment = add_task_attachment(
                request.user,
                task,
                kind,
                document=document,
                file=file,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            if is_htmx:
                return self._fragment_response(request, task, kind, str(exc), 'error')
            messages.error(request, str(exc))
        else:
            kind_label = attachment.get_kind_display()
            message = f'{kind_label}: вложение добавлено.'
            if is_htmx:
                return self._fragment_response(request, task, kind, message, 'success')
            messages.success(request, message)
        return self._redirect_to_task(task)


class TaskChecklistActionView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """POST-переключение пункта чек-листа с карточки (спека 4.3, Этап 4).

    Тонкая вьюха над toggle_checklist_item: отмечать может только
    исполнитель (или ГИП/админ) — проверяет сервис.

    HTMX: чекбокс — hx-post форма, в ответ отдаётся обновлённый
    фрагмент чек-листа (_task_checklist.html) — мгновенное сохранение
    без перезагрузки страницы. Без HTMX — классический redirect с
    messages (прогрессивное улучшение).
    """

    fragment = 'storage/_task_checklist.html'

    def _fragment_response(self, request, task, message, tags):
        items = list(task.checklist_items.order_by('id'))
        context = {
            'task': task,
            'project': task.project,
            'checklist_items': items,
            'checklist_total': len(items),
            'checklist_done': sum(1 for item in items if item.is_done),
            'fragment_message': message,
            'fragment_message_tags': tags,
        }
        context.update(_task_card_flags(request.user, task))
        return render(request, self.fragment, context)

    def post(self, request, *args, **kwargs):
        task = self._get_task()
        is_htmx = bool(request.htmx)
        raw_item = (request.POST.get('item_id') or '').strip()
        item = None
        if raw_item.isdigit():
            item = DesignTaskChecklistItem.objects.filter(
                task=task, pk=raw_item,
            ).first()
        if item is None:
            error = 'Пункт чек-листа не найден.'
            if is_htmx:
                return self._fragment_response(request, task, error, 'error')
            messages.error(request, error)
            return self._redirect_to_task(task)

        try:
            toggle_checklist_item(request.user, item)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            if is_htmx:
                return self._fragment_response(request, task, str(exc), 'error')
            messages.error(request, str(exc))
        else:
            state = 'отмечен' if item.is_done else 'снят'
            message = f'Пункт «{item.text}» {state}.'
            if is_htmx:
                return self._fragment_response(request, task, message, 'success')
            messages.success(request, message)
        return self._redirect_to_task(task)


def _folder_archive_segments(folder, base_folder=None):
    """Возвращает относительные сегменты пути папки для ZIP."""
    segments = []
    current = folder
    while current is not None:
        if base_folder is not None and current.pk == base_folder.pk:
            break
        segments.append(get_valid_filename(current.name) or f'folder-{current.pk}')
        current = current.parent
    return list(reversed(segments))


def _zip_documents(documents, filename='documents.zip', base_folder=None):
    """Собирает ZIP из текущих версий документов с сохранением папок."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for document in documents:
            version = document.current_version
            if version is None or not version.file:
                continue
            extension = version.file.name.rsplit('.', 1)[-1]
            if extension and len(extension) <= 8:
                extension = f'.{extension}'
            else:
                extension = ''
            document_filename = (
                get_valid_filename(document.code) or f'document-{document.pk}'
            )
            archive_name = '/'.join(
                _folder_archive_segments(document.folder, base_folder)
                + [f'{document_filename}_v{version.version_number}{extension}']
            )
            try:
                with version.file.open('rb') as source:
                    archive.writestr(archive_name, source.read())
            except (FileNotFoundError, OSError):
                continue

    response = HttpResponse(buffer.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def _customer_id_from_post(request):
    """id карточки заказчика из формы; _UNSET, если поле не передано."""
    from storage.domain.services import _UNSET

    if 'customer_id' not in request.POST:
        return _UNSET
    return request.POST.get('customer_id') or None


class ProjectCreateView(LoginRequiredMixin, View):
    def post(self, request):
        if not can_create_project(request.user):
            return HttpResponseForbidden('Нет прав на создание проекта')

        company = get_user_company(request.user)
        if company is None and request.user.is_superuser:
            company = Company.objects.first()
        if company is None:
            messages.error(request, 'Не удалось определить компанию пользователя.')
            return redirect('storage:project_list')

        gip = None
        gip_id = request.POST.get('gip')
        if gip_id:
            gip = get_user_model().objects.filter(pk=gip_id).first()

        try:
            project = create_project_from_template(
                company=company,
                code=request.POST.get('code', '').strip(),
                name=request.POST.get('name', '').strip(),
                customer_id=request.POST.get('customer_id') or None,
                gip=gip,
                created_by=request.user,
                base_code=request.POST.get('base_code', '').strip(),
                object_type=request.POST.get('object_type') or None,
                deploy_scope=request.POST.get('deploy_scope') or 'rd',
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
            return redirect('storage:project_list')

        if getattr(project, '_restored_from_trash', False):
            messages.success(
                request,
                f'Проект «{project.name}» восстановлен из корзины и обновлён.',
            )
        else:
            messages.success(request, f'Проект «{project.name}» создан.')
        return redirect('storage:project_detail', pk=project.pk)


class CustomerListView(LoginRequiredMixin, TemplateView):
    """Карточки организаций-заказчиков компании пользователя."""

    template_name = 'storage/customer_list.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company = get_user_company(self.request.user)
        context['customers'] = list_customers(company) if company else []
        context['can_create_customer'] = company is not None
        return context


class CustomerCreateView(LoginRequiredMixin, View):
    def post(self, request):
        company = get_user_company(request.user)
        if company is None:
            messages.error(request, 'Не удалось определить компанию пользователя.')
            return redirect('storage:customer_list')
        try:
            customer = create_customer(
                request.user,
                company,
                request.POST.get('name', ''),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Организация «{customer.name}» добавлена.')
        return redirect('storage:customer_list')


class ProjectEditView(LoginRequiredMixin, View):
    """Редактирование карточки проекта (админ, ГИП своего проекта, суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        gip = None
        gip_id = (request.POST.get('gip') or '').strip()
        if gip_id:
            gip = get_user_model().objects.filter(pk=gip_id).first()
            if gip is None:
                messages.error(request, 'ГИП не найден.')
                return redirect('storage:project_list')

        try:
            update_project(
                request.user,
                project,
                code=request.POST.get('code', ''),
                name=request.POST.get('name', ''),
                customer_id=_customer_id_from_post(request),
                base_code=request.POST.get('base_code', ''),
                status=request.POST.get('status') or project.status,
                stage=request.POST.get('stage', ''),
                gip=gip,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» обновлён.')
        return redirect('storage:project_list')


class ProjectArchiveView(LoginRequiredMixin, View):
    """Архивирование проекта (только админ/суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            archive_project(request.user, project)
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» перемещён в архив.')
        return redirect('storage:project_list')


class ProjectDeleteView(LoginRequiredMixin, View):
    """Мягкое удаление проекта (только админ/суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            delete_project(request.user, project)
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» удалён.')
        return redirect('storage:project_list')


class ProjectRestoreView(LoginRequiredMixin, View):
    """Восстанавливает проект из корзины (только админ/суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_deleted_projects(request.user),
            pk=project_id,
        )
        try:
            restore_project(request.user, project)
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» восстановлен.')
        return redirect('storage:project_list')


class ProjectResetStructureView(LoginRequiredMixin, View):
    """Пересоздаёт папки проекта по сохранённому шаблону."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            stats = reset_project_structure(request.user, project)
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                'Структура пересоздана: '
                f"папок — {stats['created_folders']}, "
                f"разделов — {stats['created_sections']}.",
            )
        return redirect('storage:project_list')


class SectionCreateView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            order = request.POST.get('order')
            if not order:
                max_order = Section.objects.filter(project=project).aggregate(
                    Max('order')
                )['order__max'] or 0
                order = max_order + 1
            create_section(
                project=project,
                code=request.POST.get('code', ''),
                name=request.POST.get('name', ''),
                order=order,
                user=request.user,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Раздел создан.')
        return redirect('storage:project_detail', pk=project.pk)


class SectionRenameView(LoginRequiredMixin, View):
    def post(self, request, section_id):
        section = get_object_or_404(
            Section.objects.select_related('project'),
            pk=section_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            rename_section(
                request.user,
                section,
                request.POST.get('name', ''),
                request.POST.get('code'),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Раздел переименован.')
        return redirect('storage:project_detail', pk=section.project_id)


class FolderCreateView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        section = None
        section_id = request.POST.get('section')
        if section_id:
            section = Section.objects.filter(project=project, pk=section_id).first()
            if section is None:
                messages.error(request, 'Раздел не найден.')
                return redirect('storage:project_detail', pk=project.pk)
        parent = None
        parent_id = request.POST.get('parent')
        if parent_id:
            parent = Folder.objects.filter(project=project, pk=parent_id).first()
            if parent is None:
                messages.error(request, 'Родительская папка не найдена.')
                return redirect('storage:project_detail', pk=project.pk)

        try:
            create_folder(
                user=request.user,
                project=project,
                name=request.POST.get('name', ''),
                section=section,
                parent=parent,
                code=request.POST.get('code', ''),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Папка создана.')
        return redirect('storage:project_detail', pk=project.pk)


class FolderCreateFormView(LoginRequiredMixin, TemplateView):
    """HTML-фрагмент формы создания папки для Bootstrap modal (HTMX)."""

    template_name = 'storage/_folder_create_form.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = get_object_or_404(
            get_accessible_projects(self.request.user),
            pk=self.kwargs['project_id'],
        )
        if not can_manage_project_participants(self.request.user, project):
            raise PermissionDenied("Недостаточно прав для создания папки")

        parent = None
        parent_id = (self.request.GET.get('parent') or '').strip()
        if parent_id.isdigit():
            parent = Folder.objects.filter(
                project=project,
                pk=int(parent_id),
                is_deleted=False,
            ).select_related('section').first()

        section = parent.section if parent is not None else None
        section_id = (self.request.GET.get('section') or '').strip()
        if section is None and section_id.isdigit():
            section = Section.objects.filter(
                project=project,
                pk=int(section_id),
            ).first()

        suggestion = _folder_suggestion(project, parent, section)
        context.update({
            'project': project,
            'parent': parent,
            'section': section,
            'suggested_code': suggestion['suggested_code'],
            'suggested_name': suggestion['suggested_name'],
        })
        return context


_RE_PART_PREFIX = re.compile(r'^Раздел\s+\d+\.\s*')
_RE_SUB_PREFIX = re.compile(r'^Подраздел\s+\d+\.\d+\.\s*')


def _first_free_number(used_codes: set[str], make_code, start: int = 1) -> int:
    """Первый свободный номер K, для которого make_code(K) не занят."""
    k = start
    while make_code(k) in used_codes:
        k += 1
    return k


def _folder_suggestion(project: Project, parent, section) -> dict:
    """Предзаполнение «Новая папка» по родителю (МИКРО-4).

    a) родитель — ИОС-подраздел (код пуст, имя «Подраздел N.M. …»):
       код {base}-ИОС{M}.{K}, имя «Часть {K}. {имя без префикса}».
       База {base}-ИОС{M} берётся из номера в имени подраздела (5.M),
       а не из его кода: подраздел имеет code=''. Занятость — по кодам томов.
    б) родитель — раздел ПД (код пуст, имя «Раздел N. …»):
       код {base}-{шифр раздела}{K}, имя «Часть {K}. {имя без префикса}».
    в) родитель — дисциплина РД (код пуст, section совпадает с родителем):
       код {base}-{mark}{K}, имя = имя дисциплины.
    г) иные родители / без родителя — пустые значения.
    """
    empty = {'suggested_code': '', 'suggested_name': ''}
    if parent is None or parent.is_deleted:
        return empty
    base = (project.base_code or '').strip()
    prefix = f'{base}-' if base else ''
    name = (parent.name or '').strip()
    siblings = Folder.objects.filter(
        project=project, parent=parent, is_deleted=False,
    ).values_list('code', 'name')
    used_codes = {code for code, _ in siblings if code}

    # а) ИОС-подраздел
    if parent.section and parent.section.code == 'ИОС' and _RE_SUB_PREFIX.match(name):
        sub_match = re.match(r'^Подраздел\s+\d+\.(\d+)\.\s*(.*)$', name)
        if sub_match is None:
            return empty
        sub_name = sub_match.group(2).strip()
        sub_number = sub_match.group(1)
        # Схема (решение владельца): подраздел 5.N → {base}-ИОС{N}, том → {base}-ИОС{N}.K.
        sub_code = f'{prefix}ИОС{sub_number}'
        make = lambda k: f'{sub_code}.{k}'  # noqa: E731
        k = _first_free_number(used_codes, make, start=1)
        return {'suggested_code': make(k), 'suggested_name': f'Часть {k}. {sub_name}'}

    # б) раздел ПД
    if parent.section and not parent.code and _RE_PART_PREFIX.match(name) and parent.parent is not None and parent.parent.name.startswith('ПД'):
        mark = parent.section.code
        make = lambda k: f'{prefix}{mark}{k}'  # noqa: E731
        k = _first_free_number(used_codes, make, start=1)
        return {'suggested_code': make(k), 'suggested_name': pd_volume_name(k, name)}

    # в) дисциплина РД
    if parent.section and not parent.code and parent.parent is not None and parent.parent.name.startswith('РД'):
        mark = parent.section.code
        make = lambda k: f'{prefix}{mark}{k}'  # noqa: E731
        k = _first_free_number(used_codes, make, start=1)
        return {'suggested_code': make(k), 'suggested_name': f'Комплект {mark}{k}'}

    return empty


class FolderSuggestView(LoginRequiredMixin, View):
    """JSON: предзаполнение «Новая папка» по родителю (МИКРО-4)."""

    def get(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        if not can_manage_project_participants(request.user, project):
            raise PermissionDenied("Недостаточно прав для создания папки")
        parent = None
        parent_id = (request.GET.get('parent') or '').strip()
        if parent_id.isdigit():
            parent = Folder.objects.filter(
                project=project, pk=int(parent_id), is_deleted=False,
            ).select_related('section', 'parent').first()
        return JsonResponse(_folder_suggestion(project, parent, None))


class FolderRenameFormView(LoginRequiredMixin, TemplateView):
    """HTML-фрагмент формы переименования папки для Bootstrap modal (HTMX)."""

    template_name = 'storage/_folder_rename_form.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        folder = get_object_or_404(
            Folder.objects.select_related('project', 'section', 'parent'),
            pk=self.kwargs['folder_id'],
            project__in=get_accessible_projects(self.request.user),
        )
        if not can_manage_project_participants(self.request.user, folder.project):
            raise PermissionDenied("Недостаточно прав для переименования папки")
        context.update({'folder': folder, 'project': folder.project})
        return context


class FolderRenameView(LoginRequiredMixin, View):
    def post(self, request, folder_id):
        folder = get_object_or_404(
            Folder,
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            rename_folder(
                request.user,
                folder,
                request.POST.get('name', ''),
                request.POST.get('code'),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Папка переименована.')
        return redirect('storage:project_detail', pk=folder.project_id)


class FolderDeleteView(LoginRequiredMixin, View):
    def post(self, request, folder_id):
        folder = get_object_or_404(
            Folder,
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            delete_folder(request.user, folder)
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Папка перемещена в корзину.')
        return redirect('storage:project_detail', pk=folder.project_id)


class FolderDownloadView(LoginRequiredMixin, View):
    def get(self, request, folder_id):
        folder = get_object_or_404(
            Folder,
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            documents = list(get_folder_documents(request.user, folder))
        except (PermissionDenied, ValueError) as exc:
            return HttpResponseForbidden(str(exc))
        return _zip_documents(documents, 'folder.zip', base_folder=folder)


class DocumentShareLinkView(LoginRequiredMixin, View):
    """Создаёт/продлевает публичную ссылку. Только POST с CSRF."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        try:
            token = generate_share_link(request.user, document)
        except (PermissionDenied, ValueError) as exc:
            return JsonResponse({'error': str(exc)}, status=403)
        url = request.build_absolute_uri(
            reverse('storage:document_detail', args=[document.pk])
        )
        return JsonResponse({
            'token': token,
            'url': f'{url}?share={token}',
            'expires_at': (
                document.public_link_expires_at.isoformat()
                if document.public_link_expires_at else None
            ),
        })


class DocumentShareRevokeView(LoginRequiredMixin, View):
    """Отзывает публичную ссылку. Только POST с CSRF."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        try:
            revoke_share_link(request.user, document)
        except (PermissionDenied, ValueError) as exc:
            return JsonResponse({'status': 'error', 'error': str(exc)}, status=403)
        return JsonResponse({'status': 'ok'})


class DocumentMoveView(LoginRequiredMixin, View):
    """AJAX-перемещение документа при drag-and-drop на папку или раздел."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        folder_id = (request.POST.get('folder_id') or '').strip()
        section_id = (request.POST.get('section_id') or '').strip()
        allow_section_change = request.POST.get('allow_section_change') in (
            '1', 'true', 'on',
        )

        try:
            if folder_id:
                folder = Folder.objects.filter(
                    project=document.project,
                    pk=folder_id,
                    is_deleted=False,
                ).first()
                if folder is None:
                    raise ValueError('Папка не найдена.')
                move_document(
                    request.user,
                    document,
                    folder,
                    allow_section_change=allow_section_change,
                )
            elif section_id:
                section = get_object_or_404(
                    get_accessible_sections(request.user, document.project),
                    pk=section_id,
                )
                # Спринт 7: сброс в корень СВОЕГО раздела (жест «вынести из
                # папки») разрешён без явного подтверждения — марка не меняется.
                # Кросс-разделный перенос требует allow_section_change=1
                # (кнопка «Сменить раздел» или confirm в JS при DnD).
                if section.pk != document.section_id and not allow_section_change:
                    raise ValueError(
                        "Смена раздела через обычное перемещение запрещена"
                    )
                move_document_to_section(request.user, document, section)
            else:
                move_document(
                    request.user,
                    document,
                    None,
                    allow_section_change=allow_section_change,
                )
        except PermissionDenied as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=403,
            )
        except ValidationError as exc:
            return JsonResponse(
                {'status': 'error', 'error': ' '.join(exc.messages)},
                status=400,
            )
        except ValueError as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=400,
            )

        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
            'folder_id': document.folder_id,
            'section_id': document.section_id,
        })


def _workflow_actions_payload(user, document):
    actions = document_actions(user, document)
    for action in actions:
        if action.get('kind') == 'internal':
            action['url'] = reverse(
                'storage:document_internal_status_update',
                args=[document.pk],
            )
        else:
            action['url'] = reverse(
                'storage:document_workflow',
                args=[document.pk],
            )
    return actions


class DocumentWorkflowView(LoginRequiredMixin, View):
    """Workflow зон ISO 19650 (Волна 3): «Подать на согласование» и т.д.

    POST action=submit_review|return_wip|publish|archive.
    Возвращает JSON с новой зоной/статусом и списком доступных действий —
    строка таблицы обновляется точечно, без перезагрузки.
    """

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        action = (request.POST.get('action') or '').strip()
        # Обоснование передаётся только если поле есть в форме: пустая
        # строка — явная попытка переопределения без обоснования (ValueError).
        override_justification = request.POST.get('override_justification')
        change_permission_id = (
            request.POST.get('change_permission_id') or ''
        ).strip() or None
        if change_permission_id is not None and not str(
            change_permission_id
        ).isdigit():
            return JsonResponse(
                {'status': 'error', 'error': 'Неверное основание (РВИ)'},
                status=400,
            )
        try:
            transition_document_zone(
                request.user,
                document,
                action,
                override_justification=override_justification,
                change_permission=(
                    int(change_permission_id)
                    if change_permission_id is not None else None
                ),
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=403,
            )
        except ValidationError as exc:
            return JsonResponse(
                {'status': 'error', 'error': ' '.join(exc.messages)},
                status=400,
            )
        except ValueError as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=400,
            )

        effective_zone = _effective_zone(document)
        zone_name = dict(Folder.ZONE_CHOICES).get(effective_zone, effective_zone)
        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
            'zone_code': effective_zone,
            'zone_name': zone_name,
            'status_code': document.status,
            'status_display': document.get_status_display(),
            'suitability_code': document.suitability_code,
            'suitability_display': document.get_suitability_code_display(),
            'internal_status': document.internal_status,
            'internal_display': document.get_internal_status_display(),
            'open_issues': _open_issues_count(document),
            'message': '{} — {}'.format(document.code, zone_name),
            'actions': _workflow_actions_payload(request.user, document),
        })


class DocumentInternalStatusView(LoginRequiredMixin, View):
    """Выполнение внутреннего workflow-действия WIP-документа."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        action = (request.POST.get('action') or '').strip()
        override_justification = request.POST.get('override_justification')
        try:
            update_internal_status(
                request.user,
                document,
                action,
                override_justification=override_justification,
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=403,
            )
        except ValidationError as exc:
            return JsonResponse(
                {'status': 'error', 'error': ' '.join(exc.messages)},
                status=400,
            )
        except ValueError as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=400,
            )

        effective_zone = _effective_zone(document)
        zone_name = dict(Folder.ZONE_CHOICES).get(effective_zone, effective_zone)
        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
            'zone_code': effective_zone,
            'zone_name': zone_name,
            'status_code': document.status,
            'status_display': document.get_status_display(),
            'suitability_code': document.suitability_code,
            'suitability_display': document.get_suitability_code_display(),
            'internal_status': document.internal_status,
            'internal_display': document.get_internal_status_display(),
            'open_issues': _open_issues_count(document),
            'message': '{} — {}'.format(document.code, zone_name),
            'actions': _workflow_actions_payload(request.user, document),
        })


class PaletteSearchView(LoginRequiredMixin, View):
    """Командная палитра (Волна 3): JSON-поиск по Ctrl+K.

    Ищет по проектам, документам и замечаниям, доступным пользователю.
    """

    def get(self, request):
        query = (request.GET.get('q') or '').strip()
        if len(query) < 2:
            return JsonResponse(
                {'projects': [], 'documents': [], 'issues': []}
            )

        projects = (
            get_accessible_projects(request.user)
            .filter(Q(code__icontains=query) | Q(name__icontains=query))
            .order_by('code')[:5]
        )
        documents = (
            get_readable_documents(request.user)
            .filter(Q(code__icontains=query) | Q(name__icontains=query))
            .select_related('project')
            .order_by('code')[:6]
        )
        issues = (
            Issue.objects.filter(
                document__in=get_readable_documents(request.user),
                document__is_deleted=False,
            )
            .filter(
                Q(description__icontains=query)
                | Q(document__code__icontains=query)
            )
            .select_related('document')[:6]
        )

        def _doc_url(document):
            return reverse('storage:document_detail', args=[document.pk])

        return JsonResponse({
            'projects': [
                {
                    'title': '{} — {}'.format(p.code, p.name),
                    'url': reverse('storage:project_detail', args=[p.pk]),
                }
                for p in projects
            ],
            'documents': [
                {
                    'title': '{} — {}'.format(d.code, d.name),
                    'meta': d.project.code,
                    'url': _doc_url(d),
                }
                for d in documents
            ],
            'issues': [
                {
                    'title': 'Замечание №{}: {}'.format(
                        i.pk, (i.description or '')[:80]
                    ),
                    'meta': i.document.code,
                    'url': _doc_url(i.document),
                }
                for i in issues
            ],
        })


class ServiceWorkerView(View):
    """Отдаёт sw.js из корня сайта — PWA для площадки (Волна 3).

    Scope сервис-воркера определяется расположением файла, поэтому
    маршрут обязан жить на ``/sw.js``, а не в ``/static/js/``.

    Спринт 3 (P2): в отдаёмый файл подставляется версия кэша, собранная
    из хэша содержимого пре-кэшируемых файлов. Поменялась статика —
    изменился текст sw.js — браузер сам переустановит воркер и соберёт
    свежий кэш; ручной бамп CACHE_NAME не нужен.
    """

    #: маркер в static/js/sw.js, заменяемый на версию кэша
    VERSION_MARKER = '__CACHE_VERSION__'

    def get(self, request):
        sw_path = finders.find('js/sw.js')
        if sw_path is None:
            raise Http404('sw.js не найден в static')
        with open(sw_path, encoding='utf-8') as handle:
            source = handle.read()
        if self.VERSION_MARKER in source:
            source = source.replace(
                self.VERSION_MARKER, self._cache_version(sw_path, source),
            )
        response = HttpResponse(source, content_type='application/javascript')
        response['Service-Worker-Allowed'] = '/'
        return response

    @classmethod
    def _cache_version(cls, sw_path, sw_source):
        """MD5-хэш пре-кэша: содержимое файлов из PRECACHE_URLS + шаблон /offline/.

        Считается один раз на процесс (статика меняется только при выкатке);
        файлы, не найденные через staticfiles, пропускаются — install
        всё равно делает allSettled.
        """
        cached = getattr(cls, '_cache_version_value', None)
        if cached:
            return cached

        digest = hashlib.md5()
        url_list = re.search(
            r'const PRECACHE_URLS = \[(.*?)\]', sw_source, re.S,
        )
        urls = re.findall(r"'([^']+)'", url_list.group(1)) if url_list else []
        for url in urls:
            if not url.startswith('/static/'):
                continue
            static_path = finders.find(url.removeprefix('/static/'))
            if not static_path:
                continue
            digest.update(url.encode('utf-8'))
            try:
                with open(static_path, 'rb') as handle:
                    digest.update(handle.read())
            except OSError:
                continue
        try:
            template = get_template('storage/offline.html')
            digest.update(template.template.source.encode('utf-8'))
        except Exception:
            pass

        version = digest.hexdigest()[:10]
        cls._cache_version_value = version
        return version


class OfflineView(TemplateView):
    """Офлайн-заглушка для PWA (кэшируется service worker)."""

    template_name = 'storage/offline.html'


class DocumentDeleteView(LoginRequiredMixin, View):
    """AJAX-отправка документа в корзину из контекстного меню."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        try:
            delete_document(request.user, document)
        except PermissionDenied as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=403,
            )
        except ValueError as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=400,
            )
        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
        })


class FolderMoveView(LoginRequiredMixin, View):
    """AJAX-перемещение папки в другую папку или раздел."""

    def post(self, request, folder_id):
        folder = get_object_or_404(
            Folder.objects.select_related('project', 'section', 'parent'),
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
            is_deleted=False,
        )
        parent_id = (request.POST.get('parent_id') or '').strip()
        section_id = (request.POST.get('section_id') or '').strip()
        allow_section_change = request.POST.get('allow_section_change') in (
            '1', 'true', 'on',
        )
        parent = None
        section = None

        try:
            if parent_id:
                parent = Folder.objects.filter(
                    project=folder.project,
                    pk=parent_id,
                    is_deleted=False,
                ).first()
                if parent is None:
                    raise ValueError('Целевая папка не найдена.')
            elif section_id:
                section = Section.objects.filter(
                    project=folder.project,
                    pk=section_id,
                ).first()
                if section is None:
                    raise ValueError('Целевой раздел не найден.')

            move_folder(
                request.user,
                folder,
                parent=parent,
                section=section,
                to_project_root=not parent_id and not section_id,
                allow_section_change=allow_section_change,
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=403,
            )
        except ValueError as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=400,
            )

        return JsonResponse({
            'status': 'ok',
            'folder_id': folder.pk,
            'parent_id': folder.parent_id,
            'section_id': folder.section_id,
        })


class FolderReorderView(LoginRequiredMixin, View):
    """AJAX-переупорядочивание папок в дереве."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            updated = reorder_folders(
                request.user,
                project,
                request.POST.getlist('ids'),
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {'status': 'error', 'error': str(exc)},
                status=403,
            )
        return JsonResponse({'status': 'ok', 'updated': updated})


class DocumentBulkActionView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        document_ids = request.POST.getlist('document_ids')
        documents = list(
            get_accessible_documents(request.user).filter(
                project=project,
                pk__in=document_ids,
                is_deleted=False,
            )
        )
        if not documents:
            messages.error(request, 'Не выбраны документы.')
            return redirect('storage:project_detail', pk=project.pk)

        action = request.POST.get('action')
        try:
            if action == 'download':
                return _zip_documents(documents)
            if action == 'move':
                folder = None
                folder_id = request.POST.get('folder')
                if folder_id:
                    folder = Folder.objects.filter(
                        project=project,
                        pk=folder_id,
                        is_deleted=False,
                    ).first()
                    if folder is None:
                        raise ValueError('Папка не найдена.')
                move_documents(request.user, documents, folder)
                messages.success(request, f'Перемещено документов: {len(documents)}.')
            elif action == 'delete':
                delete_documents(request.user, documents)
                messages.success(request, f'В корзину отправлено: {len(documents)}.')
            else:
                messages.error(request, 'Неизвестное действие.')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))

        return redirect('storage:project_detail', pk=project.pk)


class TrashRestoreView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        item_type = request.POST.get('item_type')
        item_id = request.POST.get('item_id')
        try:
            if item_type == 'document':
                document = get_object_or_404(
                    Document,
                    pk=item_id,
                    project=project,
                    is_deleted=True,
                )
                restore_document(request.user, document)
            elif item_type == 'folder':
                folder = get_object_or_404(
                    Folder,
                    pk=item_id,
                    project=project,
                    is_deleted=True,
                )
                restore_folder(request.user, folder)
            else:
                raise ValueError('Неизвестный тип элемента корзины')
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Элемент восстановлен.')
        return redirect(f"{reverse('storage:project_detail', args=[project.pk])}?tab=trash")


class TrashClearView(LoginRequiredMixin, View):
    """Безвозвратная очистка корзины проекта (только администратор)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            result = empty_trash(request.user, project, LocalFileStorage())
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                'Корзина очищена: удалено документов — '
                f"{result['documents']}, папок — {result['folders']}.",
            )
        return redirect(f"{reverse('storage:project_detail', args=[project.pk])}?tab=trash")


class DocumentViewSaveView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )

        raw_widths = (request.POST.get('widths') or '').strip()
        widths = {}
        if raw_widths:
            try:
                widths = json.loads(raw_widths)
            except (TypeError, ValueError):
                messages.error(request, 'Некорректные ширины столбцов.')
                return redirect('storage:project_detail', pk=project.pk)

        config = {
            'columns': request.POST.getlist('columns'),
            'widths': widths,
            'filters': {
                'section': request.POST.get('section', ''),
                'doc_type': request.POST.get('doc_type', ''),
                'status': request.POST.get('status', ''),
            },
            'sort': request.POST.get('sort', ''),
        }

        try:
            view = save_document_view(
                user=request.user,
                project=project,
                name=request.POST.get('name', ''),
                config=config,
                is_shared=request.POST.get('is_shared') == 'on',
            )
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect('storage:project_detail', pk=project.pk)

        messages.success(request, f'Вид «{view.name}» сохранён.')
        project_url = reverse('storage:project_detail', args=[project.pk])
        return redirect(f'{project_url}?view={view.pk}')


class MembershipRoleUpdateView(LoginRequiredMixin, View):
    def post(self, request, project_id, membership_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            membership = get_project_membership(
                request.user,
                project,
                membership_id,
            )
            if membership is None:
                raise Http404("Участник проекта не найден")

            update_project_member_role(
                request.user,
                membership,
                request.POST.get('role', ''),
            )
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
            project_url = reverse('storage:project_detail', args=[project.pk])
            return redirect(f'{project_url}?tab=participants')

        messages.success(
            request,
            f'Роль участника {membership.user.get_full_name() or membership.user.username} обновлена.',
        )
        project_url = reverse('storage:project_detail', args=[project.pk])
        return redirect(f'{project_url}?tab=participants')


class SearchView(LoginRequiredMixin, TemplateView):
    template_name = 'storage/search.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        project = get_object_or_404(
            get_accessible_projects(user),
            pk=self.kwargs['project_id'],
        )
        sections = get_accessible_sections(user, project)

        query = (self.request.GET.get('q') or '').strip()

        selected_section = None
        section_id = (self.request.GET.get('section') or '').strip()
        if section_id:
            try:
                selected_section = sections.filter(pk=int(section_id)).first()
            except (TypeError, ValueError):
                selected_section = None

        doc_type_choices = Document.DOC_TYPE_CHOICES
        doc_type = (self.request.GET.get('doc_type') or '').strip()
        if doc_type not in dict(doc_type_choices):
            doc_type = ''

        status_choices = Document.STATUS_CHOICES
        status = (self.request.GET.get('status') or '').strip()
        if status not in dict(status_choices):
            status = ''

        documents = search_documents(
            user=user,
            project=project,
            query=query,
            section=selected_section,
            doc_type=doc_type or None,
            status=status or None,
        )

        # Спринт 7: «Недавние» показываем только в пустом поиске —
        # там это отправная точка, а не шум над таблицей проекта.
        recent_documents = (
            _recent_documents(self.request, user, project)
            if not query
            else []
        )

        context.update({
            'project': project,
            'documents': documents,
            'query': query,
            'sections': sections,
            'selected_section': selected_section,
            'selected_doc_type': doc_type,
            'selected_status': status,
            'doc_type_choices': doc_type_choices,
            'status_choices': status_choices,
            'recent_documents': recent_documents,
        })
        return context


def _issue_payload(issue):
    document_url = reverse(
        'storage:document_detail', args=[issue.document_id]
    )
    return {
        'id': issue.pk,
        'page_number': issue.page_number,
        'x_ratio': issue.x_ratio,
        'y_ratio': issue.y_ratio,
        'x1_ratio': issue.x1_ratio,
        'y1_ratio': issue.y1_ratio,
        'x2_ratio': issue.x2_ratio,
        'y2_ratio': issue.y2_ratio,
        'status': issue.status,
        'status_label': issue.get_status_display(),
        'is_blocking': bool(issue.is_blocking),
        'description': issue.description,
        'author': issue.author.get_full_name() or issue.author.username,
        'assignee': (
            issue.assignee.get_full_name() or issue.assignee.username
            if issue.assignee else ''
        ),
        'version': issue.version.version_number if issue.version else None,
        'department': issue.department,
        'project_organization': issue.project_organization,
        'due_date': issue.due_date.isoformat() if issue.due_date else '',
        'actual_fix_date': (
            issue.actual_fix_date.isoformat() if issue.actual_fix_date else ''
        ),
        'revision': issue.revision,
        'answer_text': issue.answer_text,
        'crop_image_url': issue.crop_image.url if issue.crop_image else '',
        'document_url': document_url,
        'status_options': [],
    }


class DocumentDetailView(LoginRequiredMixin, DetailView):
    model = Document
    template_name = 'storage/document_detail.html'
    context_object_name = 'document'

    def dispatch(self, request, *args, **kwargs):
        share_token = request.GET.get('share')
        if share_token:
            try:
                token = uuid.UUID(str(share_token))
            except (TypeError, ValueError, AttributeError):
                raise Http404
            document = (
                Document.objects.filter(
                    pk=kwargs['pk'],
                    public_link_token=token,
                    is_deleted=False,
                )
                .select_related(
                    'project',
                    'section',
                    'current_version',
                    'current_version__uploaded_by',
                )
                .first()
            )
            if document is None:
                raise Http404
            if (
                document.public_link_expires_at is None
                or document.public_link_expires_at <= timezone.now()
            ):
                return HttpResponseGone('Срок действия ссылки истек')
            self.object = document
            self.public_view = True
            _remember_document(request, document.pk)
            context = self.get_context_data(object=document)
            context['public_view'] = True
            return self.render_to_response(context)
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return get_accessible_documents(self.request.user).select_related(
            'project',
            'section',
            'current_version',
            'current_version__uploaded_by',
        )

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not check_read_permission(request.user, self.object):
            return HttpResponseForbidden('Нет прав на просмотр документа')
        _remember_document(request, self.object.pk)
        context = self.get_context_data(object=self.object)
        return self.render_to_response(context)

    def _resolve_selected_version(self):
        """Версия для просмотра с учётом ?version=<id>."""
        document = self.object
        if getattr(self, 'public_view', False):
            return document.current_version, True

        if 'version' not in self.request.GET:
            return document.current_version, True

        raw_version = self.request.GET.get('version', '')
        try:
            version_id = int(raw_version)
        except (TypeError, ValueError):
            raise Http404

        try:
            version = get_document_version_for_view(
                self.request.user, document, version_id
            )
        except (DocumentVersion.DoesNotExist, PermissionDenied, ValueError):
            raise Http404
        return version, version.pk == document.current_version_id

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        selected_version, is_current_version = self._resolve_selected_version()

        if getattr(self, 'public_view', False):
            versions = self.object.versions.select_related('uploaded_by').order_by(
                '-version_number'
            )
        else:
            versions = get_document_versions(self.request.user, self.object)

        if selected_version is not None:
            pdf_url = reverse(
                'storage:document_download', args=[selected_version.pk]
            )
        else:
            pdf_url = ''

        if is_current_version or self.object.current_version_id is None:
            pdf_url_current = ''
        else:
            pdf_url_current = reverse(
                'storage:document_download',
                args=[self.object.current_version_id],
            )

        share_query = ''
        if getattr(self, 'public_view', False):
            share_token = self.request.GET.get('share')
            if share_token:
                share_query = '?' + urlencode({'share': share_token})
        if share_query:
            if pdf_url:
                pdf_url += share_query
            if pdf_url_current:
                pdf_url_current += share_query

        params = self.request.GET.copy()
        params.pop('version', None)
        current_version_url = self.request.path
        if params:
            current_version_url += '?' + params.urlencode()

        context['breadcrumbs'] = _document_breadcrumbs(self.object)
        context['versions'] = versions
        context['selected_version'] = selected_version
        # SPEC 2.0, волна 0, п. 8: журнал изменений по всем версиям документа.
        if getattr(self, 'public_view', False):
            context['changeset_entries'] = []
        else:
            context['changeset_entries'] = (
                ChangeSetEntry.objects
                .filter(version__document=self.object)
                .select_related('version', 'created_by', 'version__content_type')
                .order_by('-version__version_number', 'created_at')
            )
        context['is_current_version'] = is_current_version
        context['pdf_url'] = pdf_url
        context['pdf_url_current'] = pdf_url_current
        context['current_version_url'] = current_version_url

        # Спринт 8: сравнение доступно из ЛЮБОЙ версии — цель сравнения
        # выбирается в выпадающем меню (текущая версия по умолчанию).
        pdf_urls = {}
        for version_item in versions:
            url = reverse(
                'storage:document_download', args=[version_item.pk],
            )
            if share_query:
                url += share_query
            pdf_urls[str(version_item.pk)] = url
        context['pdf_urls_json'] = json.dumps(pdf_urls)
        context['selected_version_pk'] = (
            selected_version.pk if selected_version else None
        )
        context['open_issues_count'] = 0
        context['issues_registry_url'] = ''
        issues = list(get_issues_for_version(self.object))

        # Спринт 5: по публичной share-ссылке аноним не должен получать
        # тексты, статусы, авторов и ответы замечаний — отдаём пустые
        # списки и пропускаем ролевые вычисления по каждому замечанию.
        if getattr(self, 'public_view', False):
            context['issues'] = []
            context['issues_json'] = []
            context['issue_assignees'] = []
            # Этап 4 (спека 7): задания по документу анониму не отдаём.
            context['related_tasks'] = []
        else:
            # Этап 4 (спека 7): блок «Связанные задания» в карточке
            # документа — задания, у которых input/output-вложение
            # ссылается на этот документ. Один запрос с select_related
            # (без N+1); бейдж статуса — тот же TASK_STATUS_BADGES.
            related_tasks = list(
                DesignTask.objects.filter(
                    attachments__document=self.object,
                )
                .distinct()
                .select_related('project', 'assignee')
                .order_by('-updated_at')
            )
            for related in related_tasks:
                related.status_badge = TASK_STATUS_BADGES.get(
                    related.status, 'text-bg-secondary',
                )
            context['related_tasks'] = related_tasks
            status_labels = dict(Issue.STATUS_CHOICES)
            for issue in issues:
                issue.allowed_status_options = [
                    (code, status_labels[code])
                    for code in allowed_issue_statuses(self.request.user, issue)
                ]
                issue.allowed_status_json = json.dumps(
                    [
                        {'code': code, 'label': label}
                        for code, label in issue.allowed_status_options
                    ],
                    ensure_ascii=False,
                )
            context['issues'] = issues
            payloads = []
            for issue in issues:
                payload = _issue_payload(issue)
                payload['status_options'] = [
                    {'code': code, 'label': label}
                    for code, label in issue.allowed_status_options
                ]
                payloads.append(payload)
            context['issues_json'] = payloads
            context['issue_assignees'] = get_issue_assignees(
                self.request.user, self.object
            )
            open_issues = _open_issues_count(self.object)
            context['open_issues_count'] = open_issues
            # Грамматика заголовка кнопки для 1/2–4/5+ (см. title в
            # document_detail.html; бэта-тест 2026-11-08: «4 открытых
            # замечаний» — неверно). Джанговский pluralize трёх форм
            # не поддерживает, поэтому считаем здесь.
            context['open_issues_phrase'] = (
                f'{open_issues} '
                + ru_plural(
                    open_issues,
                    'открытое замечание', 'открытых замечания',
                    'открытых замечаний',
                )
            )
            context['issues_registry_url'] = '{}?{}'.format(
                reverse('issues:issue_registry', args=[self.object.project_id]),
                urlencode({'q': self.object.code}),
            )
        context['can_create_issue'] = check_issue_permission(
            self.request.user, self.object
        )
        # SPEC 2.0 w0 п. 6: итог согласования A/B/C — вычисляемый.
        outcome = approval_outcome(self.object)
        override_action = approval_override_action(self.object)
        context['approval_outcome'] = outcome
        context['blocking_issues'] = (
            list(blocking_issues_for_document(self.object))
            if outcome == 'C' else []
        )
        context['can_override_outcome'] = can_override_outcome(
            self.request.user, self.object,
        )
        context['override_action'] = override_action
        if override_action == 'approve_internal':
            context['override_action_url'] = reverse(
                'storage:document_internal_status_update',
                args=[self.object.pk],
            )
        elif override_action:
            context['override_action_url'] = reverse(
                'storage:document_workflow', args=[self.object.pk],
            )
        else:
            context['override_action_url'] = ''
        context['workflow_actions'] = _workflow_actions_payload(
            self.request.user, self.object
        )
        # UI-аудит (треб. 1.3/2.3): панель свойств документа — пояснение
        # статуса, состояние текстом и право править шифр (admin/gip).
        context['suitability_hint'] = Document.SUITABILITY_DESCRIPTIONS.get(
            self.object.suitability_code, '',
        )
        context['zone_label'] = dict(Folder.ZONE_CHOICES).get(
            _effective_zone(self.object), '',
        )
        context['can_edit_code'] = _document_code_edit_allowed(
            self.request.user, self.object,
        )
        context['code_updated'] = self.request.GET.get('code') == 'saved'

        # W5-2: учёт движения документов — статус копии и регистрационный
        # журнал выдач (кому, кем, когда, РВИ, возврат). Кнопка «Выдать
        # копию» видна только Руководителю организации.
        copy_issues = list(
            DocumentCopyIssue.objects
            .filter(document=self.object)
            .select_related('change_permission', 'issued_to', 'issued_by')
            .order_by('-issued_at', '-pk')
        )
        open_copy_issue = next(
            (issue for issue in copy_issues if issue.returned_at is None),
            None,
        )
        context['copy_issues'] = copy_issues
        context['open_copy_issue'] = open_copy_issue
        context['copy_issue_status_text'] = (
            f'выдана копия по РВИ №{open_copy_issue.change_permission.code or open_copy_issue.change_permission_id}'
            if open_copy_issue is not None
            else 'в Архиве'
        )
        context['can_issue_document_copy'] = (
            self.object.state == Document.STATE_ARCHIVED
            and self.object.change_permission_links.filter(
                permission__status=ChangePermission.STATUS_APPROVED,
            ).exists()
            and can_issue_document_copy(
                self.request.user,
                self.object.change_permission_links.filter(
                    permission__status=ChangePermission.STATUS_APPROVED,
                ).first().permission,
            )
        )
        context['issue_copy_modal_url'] = reverse(
            'storage:document_copy_issue_modal',
            args=[self.object.pk],
        )
        context['issue_copy_partial_url'] = reverse(
            'storage:document_copy_issues_partial',
            args=[self.object.pk],
        )
        return context


class DocumentCopyIssuePartialView(LoginRequiredMixin, DetailView):
    """HTMX-фрагмент регистрационного журнала выдач копий документа (W5-2).

    Отдаёт только таблицу журнала для ``hx-get`` из карточки документа.
    """
    model = Document
    template_name = 'storage/_document_copy_issues.html'
    context_object_name = 'document'

    def get_queryset(self):
        return get_accessible_documents(self.request.user).select_related(
            'project', 'section',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['copy_issues'] = list(
            DocumentCopyIssue.objects
            .filter(document=self.object)
            .select_related('change_permission', 'issued_to', 'issued_by')
            .order_by('-issued_at', '-pk')
        )
        context['can_issue_document_copy'] = (
            self.object.state == Document.STATE_ARCHIVED
            and self.object.change_permission_links.filter(
                permission__status=ChangePermission.STATUS_APPROVED,
            ).exists()
            and can_issue_document_copy(
                self.request.user,
                self.object.change_permission_links.filter(
                    permission__status=ChangePermission.STATUS_APPROVED,
                ).first().permission,
            )
        )
        context['issue_copy_modal_url'] = reverse(
            'storage:document_copy_issue_modal',
            args=[self.object.pk],
        )
        return context


class DocumentCopyIssueCreateView(LoginRequiredMixin, View):
    def post(self, request, document_id: int):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related('project', 'section'),
            pk=document_id,
            is_deleted=False,
        )
        approved_link = (
            document.change_permission_links
            .filter(permission__status=ChangePermission.STATUS_APPROVED)
            .select_related('permission')
            .first()
        )
        if approved_link is None:
            return HttpResponseForbidden('Нет утверждённого РВИ по документу')
        if not can_issue_document_copy(request.user, approved_link.permission):
            return HttpResponseForbidden(
                'Выдавать копию может только Руководитель организации'
            )

        issued_to_id = request.POST.get('issued_to')
        basis = (request.POST.get('basis') or '').strip()
        if not issued_to_id or not basis:
            return HttpResponseBadRequest('Получатель и основание обязательны')
        issued_to = get_object_or_404(User, pk=issued_to_id)

        try:
            issue = issue_document_copy(
                request.user,
                approved_link.permission,
                document,
                issued_to,
                basis=basis,
            )
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return HttpResponseBadRequest(str(exc))

        response = HttpResponse(status=204)
        response['HX-Trigger'] = 'copyIssueChanged'
        return response


class DocumentCopyIssueModalView(LoginRequiredMixin, DetailView):
    """HTMX-модалка «Выдать копию» (W5-2): получатель + основание (ссылка на РВИ).

    Видна только Руководителю организации (``can_issue_document_copy``).
    """
    model = Document
    template_name = 'storage/_document_copy_issue_modal.html'
    context_object_name = 'document'

    def get_queryset(self):
        return get_accessible_documents(self.request.user).select_related(
            'project', 'section',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        approved_link = (
            self.object.change_permission_links
            .filter(permission__status=ChangePermission.STATUS_APPROVED)
            .select_related('permission')
            .first()
        )
        context['can_issue_document_copy'] = (
            self.object.state == Document.STATE_ARCHIVED
            and approved_link is not None
            and can_issue_document_copy(self.request.user, approved_link.permission)
        )
        context['approved_change_permission'] = (
            approved_link.permission if approved_link is not None else None
        )
        return context


class DocumentCopyIssueCreateView(LoginRequiredMixin, View):
    """Создание записи выдачи электронной копии (W5-2).

    POST из модалки; после успеха — HTMX-обновление журнала и статуса
    (``HX-Trigger: copyIssueChanged``), модалка закрывается на клиенте.
    """

    def post(self, request, document_id: int):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related('project', 'section'),
            pk=document_id,
            is_deleted=False,
        )
        approved_link = (
            document.change_permission_links
            .filter(permission__status=ChangePermission.STATUS_APPROVED)
            .select_related('permission')
            .first()
        )
        if approved_link is None:
            return HttpResponseForbidden('Нет утверждённого РВИ по документу')
        if not can_issue_document_copy(request.user, approved_link.permission):
            return HttpResponseForbidden(
                'Выдавать копию может только Руководитель организации'
            )

        issued_to_id = request.POST.get('issued_to')
        basis = (request.POST.get('basis') or '').strip()
        if not issued_to_id or not basis:
            return HttpResponseBadRequest('Получатель и основание обязательны')
        issued_to = get_object_or_404(User, pk=issued_to_id)

        try:
            issue = issue_document_copy(
                request.user,
                approved_link.permission,
                document,
                issued_to,
                basis=basis,
            )
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return HttpResponseBadRequest(str(exc))

        response = HttpResponse(status=204)
        response['HX-Trigger'] = 'copyIssueChanged'
        return response


def _document_code_edit_allowed(user, document: Document) -> bool:
    """Право править шифр (треб. 2.3): только admin/gip."""
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role in ('admin', 'gip'):
        return True
    return document.project.memberships.filter(user=user, role_in_project='gip').exists()


class DocumentCodeUpdateView(LoginRequiredMixin, View):
    """Правка шифра документа (треб. 2.3) — только admin/gip."""

    def post(self, request, document_id: int):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related('project'),
            pk=document_id,
            is_deleted=False,
        )
        if not _document_code_edit_allowed(request.user, document):
            return HttpResponseForbidden('Шифр могут менять только администратор или ГИП')

        new_code = (request.POST.get('code') or '').strip()
        if not new_code:
            return redirect(
                'storage:document_detail', document.pk,
            )  # пустое значение — просто без изменений
        if len(new_code) > 100:
            return redirect(
                f'{reverse("storage:document_detail", args=[document.pk])}?code=toolong',
            )
        duplicate = Document.objects.filter(
            project=document.project,
            section=document.section,
            code=new_code,
        ).exclude(pk=document.pk).exists()
        if duplicate:
            return redirect(
                f'{reverse("storage:document_detail", args=[document.pk])}?code=duplicate',
            )
        document.code = new_code
        # Обход FSM-охраны не нужен: поля статуса не меняются.
        document.save(update_fields=['code', 'updated_at'])
        return redirect(
            f'{reverse("storage:document_detail", args=[document.pk])}?code=saved',
        )


def _gip_projects(user):
    """Проекты, где пользователь ГИП (для создания РВИ)."""
    return (
        Project.objects
        .filter(
            memberships__user=user,
            memberships__role_in_project='gip',
        )
        .distinct()
        .order_by('code')
    )


def _get_visible_change_permission_or_404(user, permission_id):
    return get_object_or_404(
        get_visible_change_permissions(user),
        pk=permission_id,
    )


def _forbidden(message):
    return HttpResponseForbidden(str(message))


class ChangePermissionListView(LoginRequiredMixin, TemplateView):
    """Раздел «РВИ»: список разрешений на внесение изменений."""

    template_name = 'storage/change_permission_list.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        queryset = get_visible_change_permissions(self.request.user)
        profile = getattr(self.request.user, 'userprofile', None)
        role = getattr(profile, 'role', '')
        if not self.request.user.is_superuser:
            if role == 'viewer':
                raise PermissionDenied("Нет доступа к разделу РВИ")
            if profile is None or profile.company_id is None:
                raise PermissionDenied("Нет доступа к разделу РВИ")
            if role not in ('manager', 'admin', 'gip'):
                if not ProjectMembership.objects.filter(
                    user=self.request.user,
                ).exists():
                    raise PermissionDenied("Нет доступа к разделу РВИ")

        project_id = (self.request.GET.get('project') or '').strip()
        status = (self.request.GET.get('status') or '').strip()
        if project_id.isdigit():
            queryset = queryset.filter(project_id=int(project_id))
        if status in dict(ChangePermission.STATUS_CHOICES):
            queryset = queryset.filter(status=status)

        queryset = queryset.prefetch_related(
            'document_links__document',
        ).order_by('code', '-created_at', '-pk')
        context.update({
            'permissions': queryset,
            'status_choices': ChangePermission.STATUS_CHOICES,
            'project_choices': (
                Project.objects
                .filter(change_permissions__in=queryset)
                .distinct()
                .order_by('code')
            ),
            'selected_project': project_id,
            'selected_status': status,
            'reason_choices': CHANGE_PERMISSION_REASON_CHOICES,
            'can_create': _gip_projects(self.request.user).exists(),
        })
        return context


class ChangePermissionDetailView(LoginRequiredMixin, TemplateView):
    """Карточка РВИ: формы 9/9а, документы, история статусов."""

    template_name = 'storage/change_permission_detail.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        permission = _get_visible_change_permission_or_404(
            self.request.user, self.kwargs['permission_id'],
        )
        links = (
            permission.document_links
            .select_related('document')
            .order_by('document__code', 'change_number')
        )
        available_documents = (
            Document.objects
            .filter(
                project=permission.project,
                is_deleted=False,
                annulled_at__isnull=True,
            )
            .exclude(change_permission_links__permission=permission)
            .select_related('section')
            .order_by('code')
        )
        context.update({
            'permission': permission,
            'document_links': links,
            'status_logs': permission.status_logs.select_related(
                'changed_by',
            ),
            'reason_choices': CHANGE_PERMISSION_REASON_CHOICES,
            'status_choices': ChangePermission.STATUS_CHOICES,
            'available_documents': available_documents,
            'is_draft': permission.status == ChangePermission.STATUS_DRAFT,
            'can_edit': (
                permission.status == ChangePermission.STATUS_DRAFT
                and can_create_change_permission(
                    self.request.user, permission.project
                )
            ),
            'can_approve': can_approve_change_permission(
                self.request.user, permission,
            ),
            'can_annul': can_annul_change_permission(
                self.request.user, permission,
            ),
        })
        return context


class ChangePermissionCreateView(LoginRequiredMixin, View):
    """Создание черновика РВИ ГИПом проекта."""

    template_name = 'storage/change_permission_form.html'

    def get(self, request):
        projects = _gip_projects(request.user)
        if not projects.exists() and not request.user.is_superuser:
            raise PermissionDenied(
                "Создавать РВИ может ГИП проекта"
            )
        selected_project = (request.GET.get('project') or '').strip()
        context = {
            'projects': projects,
            'selected_project': selected_project,
            'reason_choices': CHANGE_PERMISSION_REASON_CHOICES,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        project_id = (request.POST.get('project') or '').strip()
        if not project_id.isdigit():
            messages.error(request, 'Выберите проект')
            return self.get(request)
        project = get_accessible_projects(request.user).filter(
            pk=int(project_id),
        ).first()
        if project is None:
            raise PermissionDenied("Проект недоступен")
        if not can_create_change_permission(request.user, project):
            raise PermissionDenied(
                "Создавать РВИ может ГИП проекта"
            )
        try:
            permission = create_change_permission_draft(
                request.user,
                project,
                content=(request.POST.get('content') or '').strip(),
                reason_code=(request.POST.get('reason_code') or '').strip(),
                note=(request.POST.get('note') or '').strip(),
            )
        except (ValueError, ValidationError, PermissionDenied) as exc:
            messages.error(request, str(exc))
            return self.get(request)
        messages.success(
            request,
            'Черновик РВИ создан. Добавьте документы и утвердите разрешение.',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionEditView(LoginRequiredMixin, View):
    """Редактирование черновика РВИ. Утверждённое РВИ неизменяемо."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        try:
            update_change_permission_draft(
                request.user,
                permission,
                content=(request.POST.get('content') or '').strip(),
                reason_code=(request.POST.get('reason_code') or '').strip(),
                note=(request.POST.get('note') or '').strip(),
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(request, 'Черновик РВИ обновлён')
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionDocumentAddView(LoginRequiredMixin, View):
    """Добавление документа в черновик РВИ (номер изменения — авто)."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        document_id = (request.POST.get('document_id') or '').strip()
        if not document_id.isdigit():
            return _forbidden('Выберите документ')
        document = (
            Document.objects
            .filter(
                pk=int(document_id),
                project=permission.project,
                is_deleted=False,
                annulled_at__isnull=True,
            )
            .first()
        )
        if document is None:
            return _forbidden('Документ не найден в проекте')
        try:
            add_change_permission_document(
                request.user,
                permission,
                document,
                sheets=(request.POST.get('sheets') or '').strip(),
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(
            request,
            f'Документ {document.code} добавлен в РВИ',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionDocumentRemoveView(LoginRequiredMixin, View):
    """Удаление документа из черновика РВИ."""

    def post(self, request, permission_id, document_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        document = Document.objects.filter(pk=document_id).first()
        if document is None:
            return _forbidden('Документ не найден')
        try:
            remove_change_permission_document(
                request.user, permission, document,
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(request, 'Документ исключён из РВИ')
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionApproveView(LoginRequiredMixin, View):
    """Утверждение РВИ (Руководитель всегда; ГИП — по матрице W4-1)."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        try:
            approve_change_permission(request.user, permission)
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(
            request, 'РВИ утверждено — обозначение присвоено',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionAnnulView(LoginRequiredMixin, View):
    """Аннулирование РВИ (черновик — автор/Руководитель, утверждённое —
    Руководитель или ГИП по правилу архива). POST с подтверждением."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        try:
            annul_change_permission(
                request.user,
                permission,
                comment=(request.POST.get('comment') or '').strip(),
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(
            request,
            'РВИ аннулировано. Обозначение осталось занятым в журнале.',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionPrintView(LoginRequiredMixin, TemplateView):
    """Печатная форма 9/9а (HTML): первый лист — форма 9, далее 9а."""

    template_name = 'storage/change_permission_print.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        permission = _get_visible_change_permission_or_404(
            self.request.user, self.kwargs['permission_id'],
        )
        data = get_change_permission_print_rows(permission)
        pages = build_change_permission_pages(data)
        context.update({
            'permission': permission,
            'print_data': data,
            'pages': pages,
            'first_sheet_label': first_sheet_label(len(pages)),
        })
        return context


class ChangePermissionPrintPdfView(LoginRequiredMixin, View):
    """Экспорт печатной формы 9/9а в PDF (reportlab)."""

    def get(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        data = get_change_permission_print_rows(permission)
        buffer = build_change_permission_pdf(data)
        filename = 'rvi_{code}.pdf'.format(
            code=get_valid_filename(permission.code or permission.pk),
        )
        return FileResponse(
            buffer,
            as_attachment=True,
            filename=filename,
            content_type='application/pdf',
        )


class DocumentChangeTablePrintView(LoginRequiredMixin, View):
    """Форма 10 (приложение М): таблица регистрации изменений документа."""

    template_name = 'storage/document_change_table.html'

    def _get_document(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related(
                'project', 'section',
            ),
            pk=document_id,
        )
        if not check_read_permission(request.user, document):
            raise PermissionDenied('Нет прав на просмотр документа')
        return document

    def get(self, request, document_id):
        document = self._get_document(request, document_id)
        rows = get_document_change_registration_rows(document)
        return render(request, self.template_name, {
            'document': document,
            'rows': rows,
        })


class DocumentChangeTablePdfView(DocumentChangeTablePrintView):
    """Экспорт формы 10 в PDF (reportlab)."""

    def get(self, request, document_id):
        document = self._get_document(request, document_id)
        rows = get_document_change_registration_rows(document)
        buffer = build_document_change_table_pdf(document, rows)
        filename = 'izmeneniya_{code}.pdf'.format(
            code=get_valid_filename(document.code or document.pk),
        )
        return FileResponse(
            buffer,
            as_attachment=True,
            filename=filename,
            content_type='application/pdf',
        )


class DocumentUploadAjaxView(LoginRequiredMixin, View):
    def handle_no_permission(self):
        return JsonResponse({'error': 'Требуется авторизация'}, status=403)

    def post(self, request, project_id):
        project = get_accessible_projects(request.user).filter(pk=project_id).first()
        if project is None:
            return JsonResponse({'error': 'Проект не найден'}, status=404)

        section_id = request.POST.get('section_id')
        folder_id = request.POST.get('folder_id')
        file = request.FILES.get('file')
        if file is None:
            return JsonResponse({'error': 'Файл не выбран'}, status=400)

        folder = None
        if folder_id:
            folder = Folder.objects.filter(
                project=project,
                pk=folder_id,
                is_deleted=False,
            ).first()
            if folder is None:
                return JsonResponse({'error': 'Папка не найдена'}, status=400)

        if folder is not None and folder.section_id is not None:
            section = folder.section
            if section_id and str(section.pk) != str(section_id):
                return JsonResponse(
                    {'error': 'Раздел не совпадает с разделом папки'},
                    status=400,
                )
        else:
            if not section_id:
                return JsonResponse({'error': 'Не выбран раздел'}, status=400)
            try:
                section = Section.objects.get(
                    pk=section_id,
                    project__company=project.company,
                )
            except (Section.DoesNotExist, ValueError, TypeError):
                return JsonResponse({'error': 'Раздел не найден'}, status=400)

        if folder is not None and folder.project_id != project.pk:
            return JsonResponse({'error': 'Папка не найдена'}, status=400)

        code = (request.POST.get('code') or '').strip()
        name = (request.POST.get('name') or file.name).strip()
        # UI-аудит (треб. 2.1/3.1): пустые code/doc_type разрешены —
        # upload_document сгенерирует шифр по ГОСТ Р 21.101 и определит
        # тип по расширению файла.
        doc_type = (request.POST.get('doc_type') or '').strip()

        # SPEC 2.0, волна 0, п. 5: причина версии из формы. Источник
        # передаётся строкой «<тип>:<id>» и проверяется на принадлежность
        # проекту (issue — через документ), чтобы нельзя было сослаться
        # на чужой объект.
        reason_type = (request.POST.get('reason_type') or 'other').strip()
        reason_text = (request.POST.get('reason_text') or '').strip()
        affected_sheets = (request.POST.get('affected_sheets') or '').strip()
        change_permission = None
        raw_change_permission = (
            request.POST.get('change_permission_id') or ''
        ).strip()
        if raw_change_permission:
            if not raw_change_permission.isdigit():
                return JsonResponse(
                    {'error': 'Неверное основание изменения (РВИ)'},
                    status=400,
                )
            change_permission = (
                ChangePermission.objects
                .filter(pk=raw_change_permission, project=project)
                .first()
            )
            if change_permission is None:
                return JsonResponse(
                    {'error': 'Основание изменения (РВИ) не найдено'},
                    status=400,
                )
        reason_object = None
        raw_reason_object = (request.POST.get('reason_object') or '').strip()
        if raw_reason_object:
            source_type, _, source_id = raw_reason_object.partition(':')
            if not source_id.isdigit():
                return JsonResponse({'error': 'Неверный источник причины'}, status=400)
            source_querysets = {
                'issue': Issue.objects.filter(
                    document__project=project,
                    document__is_deleted=False,
                ),
                'task': DesignTask.objects.filter(project=project),
                'rfi': RfiTask.objects.filter(project=project),
            }
            source_queryset = source_querysets.get(source_type)
            if source_queryset is None:
                return JsonResponse({'error': 'Неверный источник причины'}, status=400)
            reason_object = source_queryset.filter(pk=int(source_id)).first()
            if reason_object is None:
                return JsonResponse({'error': 'Источник причины не найден'}, status=400)
            if source_type != reason_type:
                return JsonResponse(
                    {'error': 'Источник причины не соответствует типу'},
                    status=400,
                )

        try:
            version = upload_document(
                user=request.user,
                project=project,
                section=section,
                code=code,
                name=name,
                doc_type=doc_type,
                file=file,
                comment=request.POST.get('comment', ''),
                folder=folder,
                reason_type=reason_type,
                reason_object=reason_object,
                reason_text=reason_text,
                affected_sheets=affected_sheets,
                change_permission=change_permission,
            )
        except ValidationError as exc:
            return JsonResponse(
                {'error': ' '.join(exc.messages)},
                status=400,
            )
        except (PermissionDenied, ValueError) as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        response = JsonResponse({
            'status': 'ok',
            'version': version.version_number,
        })
        response['X-Document-Id'] = str(version.document_id)
        return response


class DocumentDownloadView(View):
    def get(self, request, version_id):
        share_token = (request.GET.get('share') or '').strip()
        versions = DocumentVersion.objects.select_related('document__project').filter(
            document__is_deleted=False,
        )

        if share_token:
            try:
                token = uuid.UUID(share_token)
            except (TypeError, ValueError, AttributeError):
                raise Http404
            version = versions.filter(
                pk=version_id,
                document__public_link_token=token,
            ).first()
            if version is None:
                raise Http404
            # Аудит 6.0: share-ссылка публикует согласованную версию —
            # токен действует только на текущую версию документа, иначе
            # по ссылке утекали WIP-версии (/download/<любой version_id>/).
            if version.document.current_version_id != version.pk:
                raise Http404
            expires_at = version.document.public_link_expires_at
            if expires_at is None or expires_at <= timezone.now():
                return HttpResponseGone('Срок действия ссылки истек')
        else:
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if not request.user.is_superuser:
                company = get_user_company(request.user)
                if company is None:
                    return HttpResponseForbidden('Нет прав на скачивание файла')
                versions = versions.filter(document__project__company=company)

            version = get_object_or_404(versions, pk=version_id)
            if not check_read_permission(request.user, version.document):
                return HttpResponseForbidden('Нет прав на скачивание файла')

        _remember_document(request, version.document_id)

        if not version.file:
            return HttpResponseNotFound('Файл не найден')

        try:
            file_handle = version.file.open('rb')
        except FileNotFoundError:
            return HttpResponseNotFound('Файл не найден')

        filename = version.file.name.rsplit('/', 1)[-1]
        # Спринт 5: отдаём файл под осмысленным именем из шифра документа;
        # get_valid_filename обезвреживает кавычки/переносы строк из кода.
        extension = filename.rsplit('.', 1)[-1] if '.' in filename else 'pdf'
        download_name = get_valid_filename(
            f'{version.document.code}.{extension}'
        )
        return FileResponse(file_handle, as_attachment=True, filename=download_name)


@login_required
def document_pdf_with_issues(request, document_id):
    document = get_object_or_404(
        get_accessible_documents(request.user).select_related('current_version'),
        pk=document_id,
    )
    try:
        pdf_bytes = export_pdf_with_issues(request.user, document)
    except PermissionDenied as exc:
        return HttpResponseForbidden(str(exc))
    except (ValueError, FileNotFoundError) as exc:
        return HttpResponseNotFound(str(exc))

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="{get_valid_filename(document.code)}.pdf"'
    )
    return response


class ExportVedomostView(LoginRequiredMixin, View):
    def get(self, request, project_id):
        project = get_object_or_404(get_accessible_projects(request.user), pk=project_id)

        documents = get_accessible_documents(request.user).filter(project=project).select_related(
            'section',
            'current_version',
            'current_version__uploaded_by',
        ).order_by('section__order', 'code')

        section_id = request.GET.get('section_id')
        if section_id:
            try:
                documents = documents.filter(section_id=int(section_id))
            except (TypeError, ValueError):
                return HttpResponseBadRequest('Неверный идентификатор раздела')

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Ведомость'

        sheet.append(['Шифр', 'Название', 'Тип', 'Версия', 'Дата', 'Автор'])
        for cell in sheet[1]:
            cell.font = Font(bold=True)

        for row, document in enumerate(documents, start=2):
            version = document.current_version

            sheet.cell(row=row, column=1, value=document.code)

            name_cell = sheet.cell(row=row, column=2, value=document.name)
            if version is not None:
                download_url = request.build_absolute_uri(
                    reverse('storage:document_download', args=[version.pk])
                )
                name_cell.hyperlink = download_url
                name_cell.font = Font(color='0563C1', underline='single')

            sheet.cell(row=row, column=3, value=document.get_doc_type_display())
            sheet.cell(row=row, column=4, value=version.version_number if version else '-')
            sheet.cell(
                row=row,
                column=5,
                value=self._format_datetime(version.uploaded_at if version else None),
            )
            sheet.cell(row=row, column=6, value=self._format_author(version))

        for column, width in {'A': 18, 'B': 40, 'C': 22, 'D': 10, 'E': 18, 'F': 24}.items():
            sheet.column_dimensions[column].width = width

        buffer = BytesIO()
        workbook.save(buffer)
        buffer.seek(0)

        return FileResponse(
            buffer,
            as_attachment=True,
            filename='vedomost.xlsx',
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

    @staticmethod
    def _format_datetime(value):
        if value is None:
            return ''
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime('%d.%m.%Y %H:%M')

    @staticmethod
    def _format_author(version):
        if version is None:
            return ''
        return version.uploaded_by.get_full_name() or version.uploaded_by.username


class SimulateMailImportView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(get_accessible_projects(request.user), pk=project_id)

        rule = MailRule.objects.filter(project=project).order_by('pk').first()
        if rule is None:
            messages.error(request, 'Для проекта не настроены правила импорта из почты.')
            return redirect('storage:project_detail', pk=project.pk)

        filename = 'Исходные_данные_из_почты.pdf'
        fake_file = SimpleUploadedFile(
            filename,
            b'%PDF-1.4 simulated mail attachment',
            content_type='application/pdf',
        )

        try:
            upload_document(
                user=request.user,
                project=project,
                section=rule.section,
                code='ИЗ-ПОЧТЫ-ИД',
                name='Исходные данные из почты',
                doc_type=rule.doc_type,
                file=fake_file,
                comment='Импортировано из почты (симуляция)',
                reason_text='Загружено из почты (симуляция импорта)',
            )
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
            return redirect('storage:project_detail', pk=project.pk)
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
            return redirect('storage:project_detail', pk=project.pk)

        messages.success(request, 'Письмо обработано, файл добавлен.')
        return redirect('storage:project_detail', pk=project.pk)


class EditMemberForm(forms.ModelForm):
    email = forms.EmailField(label='Email', required=False)
    projects = forms.ModelMultipleChoiceField(
        queryset=Project.objects.none(),
        required=False,
        label='Проекты',
    )
    allowed_sections = forms.ModelMultipleChoiceField(
        queryset=Section.objects.none(),
        required=False,
        label='Разделы',
    )

    class Meta:
        model = UserProfile
        fields = ('role', 'company', 'phone')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('email', 'phone'):
            self.fields[name].widget.attrs['class'] = 'form-control form-control-sm'
        self.fields['role'].widget.attrs['class'] = 'form-select form-select-sm'
        self.fields['company'].widget.attrs['class'] = 'form-select form-select-sm'
        self.fields['projects'].widget.attrs.update({
            'class': 'form-select form-select-sm',
            'size': '5',
        })
        self.fields['allowed_sections'].widget.attrs.update({
            'class': 'form-select form-select-sm',
            'size': '5',
        })

        company = self.instance.company if self.instance else None
        if self.is_bound:
            selected_company = self.data.get('company')
            if selected_company:
                company = (
                    Company.objects.filter(pk=selected_company).first()
                    or company
                )
        if company is not None:
            self.fields['projects'].queryset = Project.objects.filter(
                company=company
            ).order_by('code')
            self.fields['allowed_sections'].queryset = Section.objects.filter(
                project__company=company
            ).exclude(code='COMMON').select_related(
                'project'
            ).order_by('project__code', 'order')
            if self.instance.user_id:
                self.fields['projects'].initial = list(
                    ProjectMembership.objects.filter(
                        user=self.instance.user,
                        project__company=company,
                    ).values_list('project_id', flat=True)
                )
                self.fields['allowed_sections'].initial = list(
                    self.instance.allowed_sections.values_list('pk', flat=True)
                )

        if self.instance and self.instance.user_id:
            self.fields['email'].initial = self.instance.user.email

    def save(self, commit=True):
        profile = super().save(commit=False)
        user = profile.user
        user.email = self.cleaned_data.get('email', '')
        user.save()
        if commit:
            profile.save()
            profile.allowed_sections.set(
                self.cleaned_data.get('allowed_sections') or []
            )
            if profile.company_id:
                selected_projects = self.cleaned_data.get('projects') or []
                ProjectMembership.objects.filter(
                    user=user,
                    project__company=profile.company,
                ).exclude(project__in=selected_projects).delete()
                project_role = (
                    profile.role
                    if profile.role in dict(
                        ProjectMembership.ROLE_IN_PROJECT_CHOICES
                    )
                    else 'gip'
                )
                for project in selected_projects:
                    ProjectMembership.objects.update_or_create(
                        user=user,
                        project=project,
                        defaults={'role_in_project': project_role},
                    )
        return profile


class EditMemberView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    model = UserProfile
    form_class = EditMemberForm
    template_name = 'storage/edit_member.html'
    success_url = reverse_lazy('storage:dashboard')

    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, 'userprofile', None)
        return profile is not None and profile.role in ('admin', 'gip')

    def get_queryset(self):
        queryset = UserProfile.objects.select_related('user', 'company')
        actor = self.request.user
        if actor.is_superuser:
            return queryset
        actor_profile = getattr(actor, 'userprofile', None)
        if actor_profile is None:
            return queryset.none()
        queryset = queryset.filter(company=actor_profile.company)
        if actor_profile.role != 'admin':
            queryset = queryset.exclude(role='admin')
        return queryset

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        actor = self.request.user
        actor_profile = getattr(actor, 'userprofile', None)
        if not actor.is_superuser:
            form.fields['company'].queryset = Company.objects.filter(
                pk=actor_profile.company_id
            )
            form.fields['company'].disabled = True
            if actor_profile.role != 'admin':
                form.fields['role'].choices = [
                    choice
                    for choice in form.fields['role'].choices
                    if choice[0] != 'admin'
                ]
        return form

    def form_valid(self, form):
        actor = self.request.user
        if not actor.is_superuser:
            actor_profile = getattr(actor, 'userprofile', None)
            if (
                self.object.role == 'admin'
                or form.cleaned_data.get('role') == 'admin'
            ) and actor_profile.role != 'admin':
                raise PermissionDenied(
                    'Только администратор может изменять администраторов'
                )
            form.instance.company = actor_profile.company
        return super().form_valid(form)


class DeleteMemberView(LoginRequiredMixin, UserPassesTestMixin, View):
    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, 'userprofile', None)
        return profile is not None and profile.role == 'admin'

    def post(self, request, pk):
        queryset = UserProfile.objects.select_related('user', 'company')
        if not request.user.is_superuser:
            actor_profile = getattr(request.user, 'userprofile', None)
            queryset = queryset.filter(company=actor_profile.company)
        profile = get_object_or_404(queryset, pk=pk)
        remove_company_member(
            request.user,
            profile.company,
            profile.user,
        )
        messages.success(request, 'Участник удалён из компании.')
        return redirect('storage:dashboard')


class DashboardView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    template_name = 'storage/dashboard.html'

    def test_func(self):
        user = self.request.user
        if user.is_superuser:
            return True
        profile = getattr(user, 'userprofile', None)
        return profile is not None and profile.role in ('admin', 'gip')

    def get_company(self):
        company = get_user_company(self.request.user)
        if company is None and self.request.user.is_superuser:
            company = Company.objects.first()
        return company

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company = self.get_company()
        context['company'] = company
        context['members'] = (
            get_company_members(company)
            if company is not None
            else UserProfile.objects.none()
        )
        context['role_choices'] = UserProfile.ROLE_CHOICES
        context['available_users'] = (
            get_user_model()
            .objects.filter(
                Q(userprofile__isnull=True)
                | Q(userprofile__company__isnull=True)
            )
            .order_by('last_name', 'username')
            if company is not None
            else get_user_model().objects.none()
        )
        context['available_sections'] = (
            Section.objects.filter(project__company=company)
            .select_related('project')
            .order_by('project__code', 'order')
            if company is not None
            else Section.objects.none()
        )
        context['all_companies'] = (
            Company.objects.order_by('name')
            if self.request.user.is_superuser
            else Company.objects.none()
        )
        context['projects'] = (
            Project.objects.filter(company=company).order_by('code')
            if company is not None
            else Project.objects.none()
        )
        return context

    def post(self, request):
        company = self.get_company()
        if company is None:
            messages.error(request, 'Компания не найдена.')
            return redirect('storage:dashboard')

        action = request.POST.get('action')
        try:
            if action == 'update_company':
                update_company_info(
                    company,
                    name=request.POST.get('name', '').strip(),
                    logo=request.FILES.get('logo'),
                    is_private=request.POST.get('is_private') == 'on',
                )
                messages.success(request, 'Информация о компании обновлена.')
            elif action == 'add_member':
                username = request.POST.get('username', '').strip()
                user = None
                if username:
                    user = get_user_model().objects.filter(
                        username=username
                    ).first()
                    if user is None:
                        password = request.POST.get('password', '')
                        if not password:
                            raise ValueError(
                                'Для нового пользователя укажите пароль'
                            )
                        # Спринт 5: create_user обходит AUTH_PASSWORD_VALIDATORS —
                        # валидируем вручную, чтобы «123» не прошёл.
                        from django.contrib.auth.password_validation import (
                            validate_password,
                        )
                        from django.core.exceptions import ValidationError as _ValidationError

                        try:
                            validate_password(password)
                        except _ValidationError as exc:
                            raise ValueError('; '.join(exc.messages))
                        user = get_user_model().objects.create_user(
                            username=username,
                            password=password,
                        )
                else:
                    user = get_user_model().objects.filter(
                        pk=request.POST.get('user_id')
                    ).first()

                if user is None:
                    raise ValueError('Пользователь не найден')

                selected_company = company
                company_id = request.POST.get('company_id')
                if request.user.is_superuser and company_id:
                    selected_company = (
                        Company.objects.filter(pk=company_id).first()
                        or company
                    )

                allowed_sections = [
                    int(pk)
                    for pk in request.POST.getlist('allowed_sections')
                    if str(pk).isdigit()
                ]
                role = request.POST.get('role', '')
                profile = add_company_member(
                    request.user,
                    selected_company,
                    user,
                    role,
                    allowed_sections,
                )

                profile.phone = request.POST.get('phone', '').strip()
                profile.save(update_fields=['phone'])

                full_name = request.POST.get('full_name', '').strip()
                if full_name:
                    parts = full_name.split()
                    user.first_name = parts[0]
                    user.last_name = ' '.join(parts[1:])
                email = request.POST.get('email', '').strip()
                if email:
                    user.email = email
                user.save()

                project_id = request.POST.get('project_id')
                if project_id:
                    project = Project.objects.filter(
                        pk=project_id,
                        company=selected_company,
                    ).first()
                    if project is not None:
                        project_role = (
                            role
                            if role in dict(
                                ProjectMembership.ROLE_IN_PROJECT_CHOICES
                            )
                            else 'gip'
                        )
                        ProjectMembership.objects.update_or_create(
                            project=project,
                            user=user,
                            defaults={'role_in_project': project_role},
                        )

                messages.success(request, 'Участник добавлен.')
            elif action == 'remove_member':
                user = get_user_model().objects.filter(
                    pk=request.POST.get('user_id')
                ).first()
                if user is not None:
                    remove_company_member(request.user, company, user)
                    messages.success(request, 'Участник удалён из компании.')
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))

        return redirect('storage:dashboard')


class AttachCompanyView(LoginRequiredMixin, View):
    """Спринт 8, задача 7: «Моя компания» — привязка пользователя к компании.

    POST company_id (+ опционально role) из Панели управления:
    - superuser может привязать себя к любой компании и сменить её;
    - админ компании может привязывать пользователей к своей компании;
    - остальные получают PermissionDenied (сообщение в messages).
    """

    def post(self, request):
        company = Company.objects.filter(
            pk=request.POST.get('company_id')
        ).first()
        if company is None:
            messages.error(request, 'Выберите компанию из списка.')
            return redirect('storage:dashboard')

        role = request.POST.get('role', 'admin')
        try:
            attach_user_to_company(
                request.user,
                company,
                role=role,
                actor=request.user,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
            return redirect('storage:dashboard')

        messages.success(
            request, f'Вы привязаны к компании «{company.name}».'
        )
        return redirect('storage:dashboard')


FEEDBACK_STATUS_BADGE = {
    "NEW": "cde-badge--new",
    "IN_PROGRESS": "cde-badge--in_progress",
    "RESOLVED": "cde-badge--done",
    "REJECTED": "cde-badge--rejected",
}

FEEDBACK_CATEGORY_BADGE = {
    "BUG": "cde-badge--attention",
    "UX": "cde-badge--review",
    "IDEA": "cde-badge--wait",
    "OTHER": "cde-badge--closed",
}


class SubmitFeedbackView(LoginRequiredMixin, View):
    """Принимает обратную связь из модалки через fetch/POST."""

    def post(self, request):
        company = get_user_company(request.user)

        try:
            feedback = submit_feedback(
                request.user,
                company,
                request.POST.get("message", ""),
                category=request.POST.get("category") or Feedback.Category.BUG,
                page_url=request.POST.get("page_url", ""),
                contact_email=request.POST.get("contact_email", ""),
                screenshot=request.FILES.get("screenshot"),
                file_storage=LocalFileStorage(),
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {
                    "ok": False,
                    "errors": {"non_field_errors": [str(exc)]},
                },
                status=403,
            )
        except FeedbackRateLimited as exc:
            response = JsonResponse(
                {
                    "ok": False,
                    "errors": {"non_field_errors": [str(exc)]},
                },
                status=429,
            )
            response["Retry-After"] = str(exc.retry_after)
            return response
        except ValidationError as exc:
            if getattr(exc, "error_dict", None):
                errors = exc.message_dict
            else:
                errors = {"non_field_errors": exc.messages}
            return JsonResponse({"ok": False, "errors": errors}, status=400)

        return JsonResponse({"ok": True, "id": feedback.pk})


class FeedbackListView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Список обратной связи компании для администратора."""

    raise_exception = True
    paginate_by = 50

    def test_func(self):
        user = self.request.user
        return user.is_superuser or getattr(
            getattr(user, "userprofile", None), "role", None
        ) == "admin"

    def get(self, request):
        is_superuser = request.user.is_superuser
        companies = None

        if is_superuser:
            companies = Company.objects.order_by("name")
            company = None
            raw_company = (request.GET.get("company") or "").strip()
            if raw_company:
                try:
                    company = companies.filter(pk=int(raw_company)).first()
                except (TypeError, ValueError):
                    company = None
                if company is None:
                    return HttpResponseBadRequest("Компания не найдена")
            if company is None:
                company = get_user_company(request.user) or companies.first()
        else:
            company = get_user_company(request.user)

        if company is None:
            return HttpResponseBadRequest("Не указана компания")

        status = (request.GET.get("status") or "").strip() or None
        category = (request.GET.get("category") or "").strip() or None

        try:
            queryset = list_feedback(
                request.user,
                company,
                status=status,
                category=category,
            )
        except ValidationError as exc:
            return HttpResponseBadRequest(str(exc))

        paginator = Paginator(queryset, self.paginate_by)
        page_obj = paginator.get_page(request.GET.get("page"))

        feedback_items = list(page_obj.object_list)
        for item in feedback_items:
            item.status_badge_class = FEEDBACK_STATUS_BADGE.get(
                item.status, "cde-badge--closed"
            )
            item.category_badge_class = FEEDBACK_CATEGORY_BADGE.get(
                item.category, "cde-badge--closed"
            )

        return render(
            request,
            "feedback_list.html",
            {
                "page_obj": page_obj,
                "feedback_items": feedback_items,
                "status_choices": Feedback.Status.choices,
                "category_choices": Feedback.Category.choices,
                "current_status": status or "",
                "current_category": category or "",
                "companies": companies,
                "selected_company_id": company.pk,
            },
        )


class FeedbackStatusUpdateView(LoginRequiredMixin, View):
    """AJAX-смена статуса/комментария обратной связи."""

    def post(self, request, feedback_id):
        feedback = get_object_or_404(Feedback, pk=feedback_id)
        try:
            updated = update_feedback_status(
                request.user,
                feedback,
                request.POST.get("status") or feedback.status,
                request.POST.get("admin_comment"),
            )
        except PermissionDenied as exc:
            return JsonResponse(
                {
                    "ok": False,
                    "errors": {"non_field_errors": [str(exc)]},
                },
                status=403,
            )
        except ValidationError as exc:
            if getattr(exc, "error_dict", None):
                errors = exc.message_dict
            else:
                errors = {"non_field_errors": exc.messages}
            return JsonResponse({"ok": False, "errors": errors}, status=400)

        return JsonResponse(
            {
                "ok": True,
                "id": updated.pk,
                "status": updated.status,
                "status_display": updated.get_status_display(),
                "status_class": FEEDBACK_STATUS_BADGE.get(
                    updated.status, "cde-badge--closed"
                ),
            }
        )
