"""Оценки заданий в нормо-часах: JSON-API и форма вкладки «Задания» (R4).

Вьюхи тонкие: разбирают запрос, зовут сервисы
(:mod:`storage.domain.services.task_estimates`) и переводят доменные
исключения в ответы. Ни прав, ни правил значений здесь нет.

Эндпоинты:

* ``GET  /projects/<id>/estimates/api/`` — оценки проекта, фильтр ``?cycle=``;
* ``POST /projects/<id>/estimates/api/`` — задать/скорректировать оценку;
* ``GET  /projects/<id>/tasks/api/`` — список заданий с фильтром ``?cycle=``;
* ``POST /projects/<id>/tasks/<task_id>/estimate/`` — форма вкладки заданий.
"""

import json
import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View

from storage.domain.models import DesignTask
from storage.domain.services import (
    get_accessible_projects,
    list_tasks,
    task_estimates,
    task_cycle_filter,
)

logger = logging.getLogger(__name__)


def _project_or_404(request, project_id):
    return get_object_or_404(get_accessible_projects(request.user), pk=project_id)


def _estimates_tab_url(project) -> str:
    return (
        reverse('storage:project_detail', args=[project.pk])
        + '?tab=tasks'
    )


def _safe_next(request, project) -> str:
    """Куда вернуться после формы: только локальный путь проекта."""
    candidate = (request.POST.get('next') or '').strip()
    if candidate.startswith('/') and not candidate.startswith('//'):
        return candidate
    return _estimates_tab_url(project)


def _json_body(request):
    """Тело JSON-запроса: ``(payload, error_response)``."""
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JsonResponse({'error': 'тело запроса: ожидался JSON'}, status=400)
    if not isinstance(payload, dict):
        return None, JsonResponse({'error': 'тело запроса: ожидался объект'}, status=400)
    return payload, None


def _task_payload(task, estimate) -> dict:
    wave = task.wave
    return {
        'id': task.pk,
        'title': task.title,
        'status': task.status,
        'status_label': task.get_status_display(),
        'cycle': None if wave is None else {
            'id': wave.pk,
            'number': wave.number,
            'status': wave.status,
        },
        'estimate': None if estimate is None else estimate.as_dict(),
    }


class TaskEstimatesApiView(LoginRequiredMixin, View):
    """JSON-API оценок: чтение по проекту/циклу и запись значения."""

    def get(self, request, project_id):
        project = _project_or_404(request, project_id)
        cycle = task_cycle_filter.parse_cycle_filter(request.GET.get('cycle'))
        choices = task_cycle_filter.cycle_choices(project)
        rows = list(task_estimates.estimates_for_project(project, cycle))
        total = sum((row.norm_hours for row in rows), start=0)

        payload = {
            'project_id': project.pk,
            'cycle_filter': task_cycle_filter.cycle_filter_value(cycle),
            'cycle_filter_label': task_cycle_filter.cycle_filter_label(
                cycle, choices,
            ),
            'cycle_choices': choices,
            'can_manage': task_estimates.can_manage_estimates(request.user, project),
            'total_norm_hours': str(total),
            'estimates': [
                {
                    **row.as_dict(),
                    'task_title': row.task.title,
                    'cycle_id': row.task.wave_id,
                }
                for row in rows
            ],
            'totals_by_cycle': task_estimates.norm_hours_totals_by_cycle(project),
        }
        return JsonResponse(payload)

    def post(self, request, project_id):
        project = _project_or_404(request, project_id)
        payload, error = _json_body(request)
        if error is not None:
            return error

        raw_task_id = payload.get('task_id')
        if not isinstance(raw_task_id, int) or isinstance(raw_task_id, bool):
            return JsonResponse(
                {'error': 'task_id: ожидался идентификатор задания'},
                status=400,
            )
        task = DesignTask.objects.filter(project=project, pk=raw_task_id).first()
        if task is None:
            return JsonResponse(
                {'error': 'task_id: задание не найдено в проекте'}, status=400,
            )

        try:
            estimate = task_estimates.set_estimate(
                actor=request.user,
                project=project,
                task=task,
                norm_hours=payload.get('norm_hours'),
                backlog_external_id=payload.get('backlog_external_id', ''),
                comment=payload.get('comment', ''),
            )
        except task_estimates.EstimateAccessDenied:
            return JsonResponse(
                {'error': 'нет прав на изменение оценок проекта'}, status=403,
            )
        except task_estimates.EstimateInputInvalid as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        return JsonResponse({
            'estimate': estimate.as_dict() | {'task_title': task.title},
            'history': [
                change.as_dict()
                for change in task_estimates.history_for_estimate(estimate)
            ],
        })


class TaskListApiView(LoginRequiredMixin, View):
    """JSON-список заданий проекта с фильтром «по циклам» (R4).

    Фильтр — тот же доменный отбор, что на вкладке «Задания»: одно правило
    для интерфейса и API.
    """

    def get(self, request, project_id):
        project = _project_or_404(request, project_id)
        cycle = task_cycle_filter.parse_cycle_filter(request.GET.get('cycle'))
        choices = task_cycle_filter.cycle_choices(project)
        role_filter = request.GET.get('role_filter') or ''
        if role_filter not in ('incoming', 'outgoing', 'all'):
            role_filter = 'all' if task_estimates.can_manage_estimates(
                request.user, project,
            ) else 'incoming'

        tasks = task_cycle_filter.filter_tasks_by_cycle(
            list_tasks(project, request.user, role_filter), cycle,
        )
        estimates = task_estimates.estimates_by_task([task.pk for task in tasks])

        return JsonResponse({
            'project_id': project.pk,
            'role_filter': role_filter,
            'cycle_filter': task_cycle_filter.cycle_filter_value(cycle),
            'cycle_filter_label': task_cycle_filter.cycle_filter_label(
                cycle, choices,
            ),
            'cycle_choices': choices,
            'tasks_count': len(tasks),
            'total_norm_hours': str(sum(
                (estimates[task.pk].norm_hours
                 for task in tasks if task.pk in estimates),
                start=0,
            )),
            'tasks': [
                _task_payload(task, estimates.get(task.pk)) for task in tasks
            ],
        })


class TaskEstimateSetView(LoginRequiredMixin, View):
    """Форма вкладки «Задания»: задать или скорректировать оценку."""

    def post(self, request, project_id, task_id):
        project = _project_or_404(request, project_id)
        task = get_object_or_404(DesignTask, project=project, pk=task_id)

        try:
            estimate = task_estimates.set_estimate(
                actor=request.user,
                project=project,
                task=task,
                norm_hours=request.POST.get('norm_hours'),
                backlog_external_id=request.POST.get('backlog_external_id', ''),
                comment=request.POST.get('comment', ''),
            )
        except task_estimates.EstimateAccessDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except task_estimates.EstimateInputInvalid as exc:
            messages.error(request, str(exc))
            return redirect(_safe_next(request, project))

        messages.success(
            request,
            f'Оценка задания #{task.pk}: {estimate.norm_hours} нормо-часов.',
        )
        return redirect(_safe_next(request, project))
