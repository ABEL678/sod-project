"""Проект: реестр проектов и карточка проекта (CottonTableView).

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils.safestring import mark_safe
from django.views.generic import ListView
from django_scotty.views import CottonTableView

from storage.adapters.filters import DocumentFilter
from storage.adapters.tables import DocumentTable
from storage.domain.models import (
    Document,
    Folder,
    Project,
    ProjectMembership,
    Section,
)
from storage.domain.stages import STAGE_CODES
from storage.domain.services import (
    can_archive_project,
    can_create_project,
    list_customers,
    can_delete_project,
    can_edit_project,
    can_restore_project,
    get_accessible_projects,
    get_accessible_sections,
    get_deleted_projects,
    get_document_view,
    get_flat_folders,
    get_project_documents_queryset,
    get_user_company,
    list_document_views,
    normalize_document_view_config,
)

from .common import (
    ALWAYS_VISIBLE_TABLE_COLUMNS,
    DOCUMENT_SORT_COLUMN_MAP,
    DOCUMENT_TABLE_COLUMN_MAP,
    FILTER_CHIP_FIELDS,
    FILTER_QUERY_KEYS,
    _overlay_request_filters,
)
from .project_context import _ProjectContextMixin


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
        # Канонические коды стадий — для ветки «значение вне перечня» в форме
        # редактирования (M3 аудита С15): строка с legacy-значением (например,
        # `P` до применения миграции 0057) показывает его выбранным, иначе
        # браузер показал бы «Не указана», а сохранение карточки обнулило бы
        # стадию (`ProjectEditView` передаёт stage всегда).
        context['stage_codes'] = STAGE_CODES
        context['object_type_choices'] = Project.OBJECT_TYPE_CHOICES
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


class ProjectDetailView(LoginRequiredMixin, _ProjectContextMixin, CottonTableView):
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
                    'ai-search', 'ai-report', 'ai-kb', 'vor', 'tasks', 'matrix',
                    'cycles',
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
