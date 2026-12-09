"""Дашборд ГИПа и API обновления сводки заданий.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from io import BytesIO

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views import View
from openpyxl import Workbook
from openpyxl.styles import (
    Alignment,
    Border,
    Font,
    PatternFill,
    Side,
)

from storage.domain.models import DesignTask, ProjectMembership
from storage.domain.design_colors import EXCEL_LINK, EXCEL_OVERDUE_TEXT
from storage.domain.services import (
    _NOT_TERMINAL_TASK_STATUSES,
    can_view_all_tasks,
    get_accessible_projects,
    list_tasks,
    task_summary_for_gip,
    tasks_requiring_attention,
    rfi_summary_for_gip,
    rfis_requiring_attention,
)

from .common import TASK_STATUS_BADGES
from .rfi import RFI_ATTENTION_BADGES, RFI_ATTENTION_LABELS
from .tasks import TASK_ATTENTION_BADGES, TASK_ATTENTION_LABELS, _safe_excel_value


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
