"""Тонкие вьюхи контура циклов (веха Ф0, пакет Ф0.1).

Права, инварианты и переходы статусов — в ``waves.domain.services``;
здесь только доступ к объектам, разбор ввода и сообщения. Вкладка
«Циклы» рендерится в карточке проекта (storage.ProjectDetailView), её
контекст собирает ``waves.adapters.tab``.

Пакет Ф0.2: карточка цикла показывает реальный блок «Комплекты»
(список комплектов цикла с прогрессом гейта) — вьюхи комплекта живут в
``waves.adapters.increment_views``, шаблонов — в
``waves.adapters.dod_views``, руководителя группы — в
``waves.adapters.section_views``.
"""

from datetime import date

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from storage.domain.models import DesignTask

from waves.adapters.common import (
    form_error_status,
    htmx_redirect,
    parse_date,
    project_or_404,
)
from waves.domain import dod, increments
from waves.domain.models import Wave
from waves.domain.services import (
    WAVE_STATUS_BADGES,
    assign_task,
    can_manage_cycles,
    can_view_cycles,
    close_cycle,
    create_wave,
    move_cycle_to_review,
    remove_planned_cycle,
    start_cycle,
)


# Действия карточки цикла: имя → (сервис, подпись, Bootstrap-класс).
WAVE_ACTIONS = {
    'start': ('start', 'Запустить', 'btn-primary'),
    'review': ('review', 'Объявить на ревью', 'btn-primary'),
    'close': ('close', 'Завершить цикл', 'btn-success'),
    'remove': ('remove', 'Снять с планирования', 'btn-outline-danger'),
}

# Какие действия доступны из текущего статуса (матрица UI; сами переходы
# проверяет сервис — вьюха лишь не показывает заведомо невозможные кнопки).
WAVE_ACTIONS_BY_STATUS = {
    Wave.Status.PLANNED: ('start', 'remove'),
    Wave.Status.IN_PROGRESS: ('review',),
    Wave.Status.REVIEW: ('close',),
    Wave.Status.CLOSED: (),
}


class WaveCreateView(LoginRequiredMixin, View):
    """HTMX-форма «Новый цикл» (GET — фрагмент, POST — создание).

    Цель — одна фраза, обязательна (счётчик 500 в шаблоне); даты —
    календарь. Создание — только ГИП/админ проекта; проверка и
    инварианты — ``create_wave``.
    """

    template_name = 'waves/_wave_form.html'

    def _context(self, request, project, form_data=None, errors=None):
        return {
            'project': project,
            'form_data': form_data or {
                'goal': '',
                'start_date': '',
                'end_date': '',
            },
            'errors': errors or [],
            'today': date.today().isoformat(),
        }

    def get(self, request, project_id):
        project = project_or_404(request.user, project_id)
        if not can_view_cycles(request.user, project):
            raise PermissionDenied('Циклы проекта вам недоступны')
        if not can_manage_cycles(request.user, project):
            raise PermissionDenied(
                'Создавать циклы может ГИП проекта или администратор'
            )
        return render(
            request, self.template_name, self._context(request, project),
        )

    def post(self, request, project_id):
        project = project_or_404(request.user, project_id)
        if not can_view_cycles(request.user, project):
            raise PermissionDenied('Циклы проекта вам недоступны')
        if not can_manage_cycles(request.user, project):
            raise PermissionDenied(
                'Создавать циклы может ГИП проекта или администратор'
            )

        form_data = {
            'goal': request.POST.get('goal', ''),
            'start_date': request.POST.get('start_date', ''),
            'end_date': request.POST.get('end_date', ''),
        }
        errors = []
        start_date = end_date = None
        try:
            start_date = parse_date(form_data['start_date'], 'дату начала')
            end_date = parse_date(form_data['end_date'], 'дату окончания')
        except ValueError as exc:
            errors.append(str(exc))

        wave = None
        if not errors:
            try:
                wave = create_wave(
                    request.user,
                    project,
                    form_data['goal'],
                    start_date,
                    end_date,
                )
            except (PermissionDenied, ValueError, ValidationError) as exc:
                errors.append(str(exc))

        if errors:
            return render(
                request,
                self.template_name,
                self._context(
                    request, project, form_data=form_data, errors=errors,
                ),
                status=form_error_status(request),
            )

        messages.success(
            request,
            f'Цикл №{wave.number} создан: {wave.goal}',
        )
        notice = getattr(wave, 'date_overlap_notice', None)
        if notice:
            messages.warning(request, notice)
        return htmx_redirect(
            request,
            reverse('storage:project_detail', args=[project.pk])
            + '?tab=cycles',
        )


class WaveDetailView(LoginRequiredMixin, View):
    """Карточка цикла: цель, даты, статус, «Комплект работ», «Комплекты».

    Пакет Ф0.2: блок «Комплекты» — реальный список комплектов цикла
    (статус-чип, имя, прогресс гейта «3/7») с кнопкой «Новый комплект».
    Блок «Протоколы» остаётся заглушкой Ф0.3. Заказчик карточку не
    видит (403).
    """

    template_name = 'waves/wave_detail.html'

    def get(self, request, pk):
        wave = get_object_or_404(
            Wave.objects.select_related('project', 'created_by'), pk=pk,
        )
        if not can_view_cycles(request.user, wave.project):
            raise PermissionDenied('Циклы проекта вам недоступны')

        tasks = list(
            wave.design_tasks.select_related(
                'source_section', 'target_section', 'assignee', 'author',
            ).order_by('due_date', 'pk')
        )
        # Статус-бейджи заданий — те же Bootstrap-классы, что во вкладке
        # «Задания» (единый источник оформления, новый CSS не вводится).
        from storage.adapters.views.common import TASK_STATUS_BADGES

        for task in tasks:
            task.status_badge = TASK_STATUS_BADGES.get(
                task.status, 'text-bg-secondary',
            )
        status_logs = list(wave.status_logs.select_related('changed_by'))
        status_labels = dict(Wave.Status.choices)
        for log in status_logs:
            log.old_label = status_labels.get(log.old_status, log.old_status)
            log.new_label = status_labels.get(log.new_status, log.new_status)
            log.old_badge = WAVE_STATUS_BADGES.get(
                log.old_status, 'text-bg-secondary',
            )
            log.new_badge = WAVE_STATUS_BADGES.get(
                log.new_status, 'text-bg-secondary',
            )

        can_manage = can_manage_cycles(request.user, wave.project)
        actions = [
            {
                'action': action,
                'label': WAVE_ACTIONS[action][1],
                'css': WAVE_ACTIONS[action][2],
            }
            for action in WAVE_ACTIONS_BY_STATUS.get(wave.status, ())
        ] if can_manage else []

        return render(request, self.template_name, {
            'wave': wave,
            'project': wave.project,
            'tasks': tasks,
            'status_logs': status_logs,
            'status_badge': WAVE_STATUS_BADGES.get(
                wave.status, 'text-bg-secondary',
            ),
            'can_manage_wave': can_manage,
            'wave_actions': actions,
            # Ф0.2: блок «Комплекты» (прогресс гейта — аннотациями, без N+1).
            'increments': list(increments.list_wave_increments(wave)),
            'can_manage_increments': increments.can_manage_increments(
                request.user, wave.project,
            ),
            'can_create_increment': (
                increments.can_manage_increments(request.user, wave.project)
                and wave.status in (
                    Wave.Status.PLANNED, Wave.Status.IN_PROGRESS,
                )
            ),
            'can_manage_dod_templates': dod.can_manage_dod_templates(
                request.user,
            ),
        })


class WaveStatusActionView(LoginRequiredMixin, View):
    """POST-переходы статусной машины цикла (start/review/close/remove)."""

    def post(self, request, wave_id):
        wave = get_object_or_404(
            Wave.objects.select_related('project'), pk=wave_id,
        )
        if not can_view_cycles(request.user, wave.project):
            raise PermissionDenied('Циклы проекта вам недоступны')

        action = (request.POST.get('action') or '').strip()
        comment = (request.POST.get('comment') or '').strip()
        project_url = reverse(
            'storage:project_detail', args=[wave.project_id],
        ) + '?tab=cycles'

        try:
            if action == 'start':
                start_cycle(request.user, wave)
                messages.success(request, f'Цикл №{wave.number} запущен.')
            elif action == 'review':
                move_cycle_to_review(request.user, wave)
                messages.success(
                    request,
                    f'Цикл №{wave.number} объявлен на ревью.',
                )
            elif action == 'close':
                open_tasks = close_cycle(request.user, wave, comment=comment)
                if open_tasks:
                    messages.warning(
                        request,
                        f'Цикл №{wave.number} завершён. Незакрытых '
                        f'заданий: {len(open_tasks)} — зафиксированы '
                        'фактом в комментарии.',
                    )
                else:
                    messages.success(
                        request, f'Цикл №{wave.number} завершён.',
                    )
            elif action == 'remove':
                data = remove_planned_cycle(request.user, wave)
                messages.success(
                    request,
                    f'Цикл №{data["number"]} снят с планирования; '
                    f'откреплено заданий: {data["detached_tasks"]}.',
                )
                return redirect(project_url)
            else:
                messages.error(request, 'Неизвестное действие цикла.')
                return redirect(project_url)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
            return redirect(project_url)

        return redirect('waves:wave_detail', wave.pk)


class TaskWaveAssignView(LoginRequiredMixin, View):
    """Привязка задания к циклу из карточки задания (поле «Цикл»).

    wave_id пустой / 0 — открепление. Права и границы проекта проверяет
    ``assign_task``.
    """

    def post(self, request, project_id, task_id):
        project = project_or_404(request.user, project_id)
        task = get_object_or_404(
            DesignTask.objects.filter(project=project), pk=task_id,
        )
        task_url = reverse(
            'storage:task_detail', args=[project.pk, task.pk],
        )

        if not can_view_cycles(request.user, project):
            raise PermissionDenied('Циклы проекта вам недоступны')

        raw_wave = (request.POST.get('wave') or '').strip()
        wave = None
        if raw_wave and raw_wave != '0':
            if not raw_wave.isdigit():
                messages.error(request, 'Некорректный цикл задания.')
                return redirect(task_url)
            wave = Wave.objects.filter(
                pk=int(raw_wave), project=project,
            ).first()
            if wave is None:
                messages.error(request, 'Цикл не найден в этом проекте.')
                return redirect(task_url)

        try:
            assign_task(request.user, task, wave)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            if wave is None:
                messages.success(request, 'Задание откреплено от цикла.')
            else:
                messages.success(
                    request,
                    f'Задание привязано к циклу №{wave.number}.',
                )
        return redirect(task_url)
