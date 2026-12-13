"""Оценки заданий в нормо-часах: JSON-API и форма вкладки «Задания» (R4).

Вьюхи тонкие: разбирают запрос, зовут сервисы
(:mod:`storage.domain.services.task_estimates`) и переводят доменные
исключения в ответы. Ни прав, ни правил значений здесь нет.

Эндпоинты:

* ``GET  /projects/<id>/estimates/api/`` — оценки проекта, фильтр ``?cycle=``;
* ``POST /projects/<id>/estimates/api/`` — задать/скорректировать оценку;
* ``GET  /projects/<id>/tasks/api/`` — список заданий с фильтром ``?cycle=``;
* ``POST /projects/<id>/tasks/<task_id>/estimate/`` — форма вкладки заданий;
* ``GET  /projects/<id>/tasks/<task_id>/estimate/history/`` — история оценок
  задания (R4: читаемый путь к полной истории).

Суммы в API названы по разным понятиям (I-7), чтобы «одно имя» не означало
два разных числа:

* ``total_norm_hours_project`` — сумма оценок проекта с фильтром по циклу;
* ``total_norm_hours_filtered`` — сумма по списку заданий после
  ``role_filter`` и фильтра цикла (может отличаться от проектной);
* ``totals_by_cycle_all`` — «сырая» сумма по всем оценкам цикла;
* ``totals_by_cycle_accepted`` — сумма по циклам в статусе «завершён»
  (``Wave.Status.CLOSED``), то есть агрегат **исторического** определения
  «цикл принят». В скорость К4 он с шага 2 **не входит**: там другое
  определение принятости — статус **комплекта**
  (``storage.domain.services.cycle_speed``, поле
  ``norm_hours_cycles_with_acceptance``). Имена разные, потому что понятия
  разные: закрытый цикл ≠ принятый комплект.
"""

import json
import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from storage.domain.models import DesignTask
from storage.domain.services import (
    cycle_speed,
    get_accessible_projects,
    list_tasks,
    speed_payload,
    task_estimates,
    task_cycle_filter,
)
from waves.domain.cycle_panel import cycle_panel, panel_payload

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
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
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
            # Проектная сумма: все оценки проекта после фильтра по циклу
            # (без role_filter и статусов) — I-7: имя не должно совпадать с
            # суммой отфильтрованного списка заданий.
            'total_norm_hours_project': str(total),
            'estimates': [
                {
                    **row.as_dict(),
                    'task_title': row.task.title,
                    'cycle_id': row.task.wave_id,
                }
                for row in rows
            ],
            # Два разных понятия — два разных имени (I-6): «все оценки цикла»
            # и «оценки принятых циклов» (вход в скорость К4).
            'totals_by_cycle_all': task_estimates.norm_hours_totals_by_cycle_all(
                project,
            ),
            'totals_by_cycle_accepted': (
                task_estimates.norm_hours_totals_by_cycle_accepted(project)
            ),
            # Ф2.1, шаг 2: расхождения с ГИП — сколько всего и сколько ещё
            # ждёт решения человека (пометка должна быть видимой).
            'discrepancy_counts': task_estimates.discrepancy_counts(project),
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
                # B-1: ключа нет в запросе — привязку и снимок ГИП не меняем;
                # явное `""` в теле — осознанное открепление с записью в
                # историю.
                backlog_external_id=payload.get(
                    'backlog_external_id', task_estimates.UNSET_BINDING,
                ),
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
            # Сумма по отфильтрованному списку заданий (role_filter + цикл);
            # проектная сумма — `total_norm_hours_project` в estimates api (I-7).
            'total_norm_hours_filtered': str(sum(
                (estimates[task.pk].norm_hours
                 for task in tasks if task.pk in estimates),
                start=0,
            )),
            'tasks': [
                _task_payload(task, estimates.get(task.pk)) for task in tasks
            ],
        })


class TaskEstimateHistoryApiView(LoginRequiredMixin, View):
    """История оценок задания (R4: путь к полной истории, S-1).

    Читают все, у кого есть доступ к проекту (как и оценки в списке
    заданий); запись идёт только через POST оценки и приём К1.
    """

    def get(self, request, project_id, task_id):
        project = _project_or_404(request, project_id)
        task = get_object_or_404(DesignTask, project=project, pk=task_id)
        estimate = task_estimates.estimate_for_task(task)
        return JsonResponse({
            'project_id': project.pk,
            'task_id': task.pk,
            'task_title': task.title,
            'can_manage': task_estimates.can_manage_estimates(request.user, project),
            'estimate': None if estimate is None else estimate.as_dict(),
            'history': (
                [] if estimate is None else [
                    change.as_dict()
                    for change in task_estimates.history_for_estimate(estimate)
                ]
            ),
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
                # Форма всегда отправляет поле выбора: пустое значение —
                # осознанное открепление от элемента состава работ, а
                # отсутствие ключа — «привязку не менять» (B-1).
                backlog_external_id=request.POST.get(
                    'backlog_external_id', task_estimates.UNSET_BINDING,
                ),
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


class CycleSpeedApiView(LoginRequiredMixin, View):
    """JSON-API скорости цикла из оценок принятых комплектов (К4, шаг 2).

    Скорость — величина проектная, поэтому читают её все, у кого есть доступ
    к проекту (как и оценки в списке заданий). Расхождений с ГИП это не
    касается: там решения принимает человек, и права проверяет сервис.
    """

    def get(self, request, project_id):
        project = _project_or_404(request, project_id)
        payload = speed_payload(cycle_speed(project))
        panel = panel_payload(cycle_panel(project))
        payload.update({
            'project_id': project.pk,
            'can_manage': task_estimates.can_manage_estimates(
                request.user, project,
            ),
            'discrepancy_counts': task_estimates.discrepancy_counts(project),
            # Ф2.2 (R5-часть 2): burn-up по разделам, отклонение от плана и
            # прогноз даты приёмки — со своими маркерами достоверности
            # (``approximation`` / ``insufficient_data`` / ``basis``).
            'burn_up': panel['burn_up'],
            'forecast': panel['forecast'],
            'plan_deviation': panel['plan_deviation'],
            'not_available': panel['not_available'],
            # Что по-прежнему не выразимо — перечислено явно, чтобы
            # «не реализовано» было отличимо от «всё хорошо».
            # ``task_level_acceptance`` — признак приближения скорости: связи
            # «задание ↔ комплект» нет (см. ``cycle_speed``).
            'not_implemented': ['task_level_acceptance'],
        })
        return JsonResponse(payload)


class TaskEstimateGipDecisionView(LoginRequiredMixin, View):
    """Ручное разрешение расхождения оценки со снимком ГИП (шаг 2).

    Два явных действия — ``accept_gip`` (заменить локальное значение
    присланным ГИП) и ``keep_local`` (оставить своё, отклонив снимок).
    Автоматики нет: снимок ГИП локальное значение не перетирает, решение
    принимает человек — с записью в историю (кто/когда/что/почему).
    """

    DECISIONS = {'accept_gip', 'keep_local'}

    def post(self, request, project_id, task_id):
        project = _project_or_404(request, project_id)
        task = get_object_or_404(DesignTask, project=project, pk=task_id)

        decision = (request.POST.get('decision') or '').strip()
        if decision not in self.DECISIONS:
            # Неизвестное действие — ошибка вызывающего, а не пользователя:
            # молча «ничего не делать» нельзя, иначе решение выглядело бы
            # принятым.
            return JsonResponse(
                {'error': 'decision: ожидалось accept_gip или keep_local'},
                status=400,
            )

        action = (
            task_estimates.accept_gip_estimate
            if decision == 'accept_gip'
            else task_estimates.keep_local_estimate
        )
        try:
            estimate = action(
                actor=request.user,
                project=project,
                task=task,
                comment=request.POST.get('comment', ''),
            )
        except task_estimates.EstimateAccessDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except task_estimates.EstimateInputInvalid as exc:
            messages.error(request, str(exc))
            return redirect(_safe_next(request, project))

        if decision == 'accept_gip':
            messages.success(
                request,
                f'Задание #{task.pk}: принято значение ГИП '
                f'{estimate.norm_hours} нормо-часов.',
            )
        else:
            messages.success(
                request,
                f'Задание #{task.pk}: оставлено локальное значение '
                f'{estimate.norm_hours} нормо-часов.',
            )
        return redirect(_safe_next(request, project))
