"""Контекст карточки проекта: вкладки «Матрица», «Задания», «Замечания» (миксин ProjectDetailView).

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

import json
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from storage.domain.models import (
    ChangePermission,
    ChangePermissionDocument,
    DesignTask,
    Document,
    Folder,
    ProjectMembership,
    RfiTask,
    Section,
    VERSION_REASON_CHOICES_UI,
)
from storage.domain.design_colors import ISSUE_STATUS_HEX
from storage.domain.services import (
    ACTIVE_ISSUE_STATUSES,
    can_manage_estimates,
    can_manage_project_participants,
    can_view_all_tasks,
    can_purge_trash,
    check_write_permission,
    check_zone_permission,
    cycle_choices,
    estimates_by_task,
    backlog_choices as estimate_backlog_choices,
    get_accessible_documents,
    get_flat_folders,
    get_folder_mark_id,
    get_folder_tree,
    get_project_documents_for_view,
    get_sections_with_counts,
    get_trash,
    get_zone_counts,
    list_tasks,
    parse_cycle_filter,
    cycle_filter_value,
    filter_tasks_by_cycle,
    tasks_matrix_for_project,
    list_rfis,
    rfi_summary_for_gip,
    _rfi_can_create,
    list_project_participants,
)

from issues.models import Issue
from storage.domain.project_templates import ROOT_SUPERFOLDER_NAMES
from storage.domain.tasks_matrix import matrix_sum, matrix_summary

from .common import (
    HIGHLIGHT_ROW_SECONDS,
    MATRIX_CELL_STATUS_META,
    MATRIX_LEGEND_RULES,
    TASK_STATUS_BADGES,
    ZONE_WORKFLOW_ICONS,
    _document_column_defs,
    _project_breadcrumbs,
)
from .rfi import RFI_STATUS_BADGES, _RFI_OPEN_STATUSES
from .tasks import _can_issue_task


class _ProjectContextMixin:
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
        # Ф0.1 (ТЗ 4.0, R1): вкладка «Циклы» — участникам проекта, кроме
        # заказчика (заказчик не видит вкладку и карточки вовсе).
        from waves.domain.services import can_view_cycles

        can_view_cycles_flag = can_view_cycles(user, project)
        allowed_tabs = ('tasks', 'rfi', 'issues')
        if can_view_cycles_flag:
            allowed_tabs += ('cycles',)
        if can_view_matrix:
            allowed_tabs += ('matrix',)
        if can_manage_participants:
            allowed_tabs += (
                'participants', 'trash', 'ai-search', 'ai-report', 'ai-kb',
                'conveyor',
            )
        # Вкладка «Сгенерировать ВОР» (Вор-билдер) — всем участникам проекта,
        # если интеграция настроена (тот же гейт, что у слота панели).
        from django.conf import settings as _settings

        vor_builder_configured = bool(
            (getattr(_settings, 'VOR_BUILDER_API_URL', '') or '').strip()
            and (getattr(_settings, 'VOR_BUILDER_API_TOKEN', '') or '').strip()
        )
        if vor_builder_configured:
            allowed_tabs += ('vor',)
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
            # Бейдж вкладки «Конвейер» (шаг 3.2): задачи, ждущие человека, по
            # проекту — MVP-оповещение об эскалациях (без нового канала).
            from agent_builder.views_conveyor import conveyor_awaiting_human_count

            context['conveyor_awaiting_human_count'] = conveyor_awaiting_human_count(
                project,
            )
            context['participants'] = list_project_participants(user, project)
            context['membership_role_choices'] = ProjectMembership.ROLE_IN_PROJECT_CHOICES
            # Ф0.2 (спека 4.0 §2.2 п. 5): блок «Руководители разделов» на
            # странице «Участники проекта» — таблица раздел × руководитель ×
            # «подпись ГАП» и форма назначения (сервисы Ф0.1). Права —
            # can_manage_cycles (ГИП/админ проекта); вкладка и так только
            # для них, но блок перепроверяет право сам.
            from waves.adapters.section_views import section_leaders_context

            context.update(section_leaders_context(user, project))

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

        # Ф0.1: контекст вкладки «Циклы» — список с аннотированными
        # счётчиками заданий (без N+1), права создания — сервис.
        if active_tab == 'cycles':
            from waves.adapters.tab import cycles_tab_context

            context.update(cycles_tab_context(user, project))
        context['can_view_cycles'] = can_view_cycles_flag

        # Конвейер ИИ-задач (change agent-task-conveyor, шаг 2.2): контекст
        # панели вкладки строит agent_builder; в storage — только включение.
        if active_tab == 'conveyor' and can_manage_participants:
            from agent_builder.views_conveyor import conveyor_tab_context

            context.update(conveyor_tab_context(user, project))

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

        # Ф0.2 (спека 4.0 §2.2 п. 5): фильтр «задания моего раздела» —
        # задания, где раздел пользователя участвует как источник или цель
        # (руководитель группы ведёт работы своего раздела в обе стороны).
        # Основа — сервис section_tasks: он сам ограничивает выборку
        # назначенными разделами и проектом. Пересечение с list_tasks не
        # годится: руководитель группы не ГИП, и list_tasks отдаёт ему
        # только назначенные лично задания (role_filter='incoming').
        from waves.domain import section_work

        has_my_sections = section_work.has_section_assignments(user, project)
        mine_filter = self.request.GET.get('mine') == '1' and has_my_sections
        if mine_filter:
            tasks = list(section_work.section_tasks(user, project))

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

        # Ф2.1 (R4), шаг 1: фильтр «по циклам». Отбор — доменный
        # (``filter_tasks_by_cycle``), тот же, что в JSON-API
        # (``?cycle=`` у TaskListApiView): все циклы / конкретный / без цикла.
        task_cycle = parse_cycle_filter(self.request.GET.get('cycle'))
        tasks = filter_tasks_by_cycle(tasks, task_cycle)
        project_cycle_choices = cycle_choices(project)

        # Декор строк для шаблона: бейдж статуса, просрочка, доступность
        # кнопки «Выдать» (черновик + автор/ГИП/админ; сама проверка прав
        # выполняется в issue_task — здесь только подсказка UI).
        can_manage = can_manage_project_participants(user, project)
        can_edit_estimates = can_manage_estimates(user, project)
        # Оценки — одним запросом на список (без N+1 в таблице заданий).
        task_estimates_map = estimates_by_task([task.pk for task in tasks])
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
            estimate = task_estimates_map.get(task.pk)
            task.estimate = estimate
            task.estimate_norm_hours = None if estimate is None else estimate.norm_hours
            task.estimate_previous = (
                None if estimate is None else estimate.previous_norm_hours
            )
            task.estimate_gip = None if estimate is None else estimate.gip_norm_hours
            task.estimate_author = None if estimate is None else estimate.author
            task.estimate_source = '' if estimate is None else estimate.source
            task.estimate_is_local = bool(
                estimate is not None and estimate.is_local_adjustment
            )
            task.estimate_updated_at = (
                None if estimate is None else estimate.updated_at
            )
            task.estimate_backlog_external_id = (
                '' if estimate is None else estimate.backlog_external_id
            )
            task.can_edit_estimate = can_edit_estimates
            # Ф2.1, шаг 2: ручное разрешение расхождения со снимком ГИП.
            # Пометка видима всем, кто видит оценку; кнопки решения — только
            # тем, кто вправе править оценки (права проверяет сервис).
            task.estimate_has_open_discrepancy = bool(
                estimate is not None and estimate.has_open_discrepancy
            )
            task.estimate_gip_decision = (
                '' if estimate is None else estimate.gip_decision
            )
            task.estimate_gip_decision_label = (
                '' if estimate is None else estimate.get_gip_decision_display()
            )
            task.estimate_gip_decision_by = (
                None if estimate is None else estimate.gip_decision_by
            )
            task.estimate_gip_decision_at = (
                None if estimate is None else estimate.gip_decision_at
            )
            task.estimate_gip_decision_comment = (
                '' if estimate is None else estimate.gip_decision_comment
            )

        # I-5 аудита Ф2.1: через интерфейс привязку к элементу состава работ
        # ГИП задать было нельзя (скрытое поле брало значение только из уже
        # существующей оценки, у нового задания оно пустое). Даём выбор
        # элемента принятого состава работ проекта (К1) в форме оценки.
        backlog_choices = estimate_backlog_choices(project)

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
            # Ф0.2: фильтр «задания моего раздела» для руководителя группы.
            'has_section_assignments': has_my_sections,
            'task_mine_filter': mine_filter,
            'my_leader_sections': list(section_work.my_sections(user, project)),
            # Ф2.1 (R4), шаг 1: фильтр «по циклам» и оценки в нормо-часах.
            'task_cycle_filter': task_cycle,
            'task_cycle_filter_value': cycle_filter_value(task_cycle),
            'cycle_choices': project_cycle_choices,
            'can_manage_estimates': can_edit_estimates,
            # Выбор элемента состава работ ГИП для привязки оценки (I-5).
            'backlog_choices': backlog_choices,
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
