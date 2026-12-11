"""Вьюхи руководителя группы: назначения на разделы и приёмка работ.

Спека 4.0, §2.2 п. 5 (R22-часть 2): блок «Руководители разделов» на
странице «Участники проекта» (назначение/снятие через сервисы Ф0.1
``assign_section_leader`` / ``remove_section_leader``), кнопки «Принять
работу» и «Назначить исполнителя» в карточке задания.

Права — только сервисы: назначения проверяет ``can_manage_cycles``
(ГИП/админ проекта), приёмку — ``can_accept_section_work``, назначение
исполнителя — ``can_assign_task_assignee``. Вьюхи лишь разбирают ввод и
показывают отказ текстом.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View

from storage.domain.models import DesignTask, Section

from waves.adapters.common import project_or_404
from waves.domain import section_work
from waves.domain.services import (
    GAP_SECTION_CODE,
    assign_section_leader,
    can_manage_cycles,
    list_section_leaders,
    remove_section_leader,
)


def participants_url(project):
    """Возврат на вкладку «Участники проекта» после назначения."""
    return reverse('storage:project_detail', args=[project.pk]) + (
        '?tab=participants'
    )


def _user_by_id(raw):
    """Пользователь по id из формы (членство в проекте проверит сервис)."""
    if not (raw or '').isdigit():
        return None
    return get_user_model().objects.filter(pk=int(raw)).first()


def section_leaders_context(user, project) -> dict:
    """Контекст блока «Руководители разделов» вкладки «Участники».

    Таблица раздел × руководитель × «подпись ГАП» и выбор участника для
    назначения. Права назначения — ``can_manage_cycles`` (ГИП/админ
    проекта); остальным блок не рендерится вовсе.
    """
    if not can_manage_cycles(user, project):
        return {'can_manage_section_leaders': False}

    assignments = list(list_section_leaders(project))
    assigned_section_ids = {item.section_id for item in assignments}
    sections = list(
        Section.objects.filter(project=project).exclude(
            code='COMMON',
        ).order_by('order', 'code')
    )
    members = []
    seen = set()
    for membership in project.memberships.select_related('user').order_by(
        'user__last_name', 'user__first_name', 'user__username',
    ):
        if membership.user_id in seen:
            continue
        seen.add(membership.user_id)
        members.append(membership.user)
    if project.gip_id and project.gip_id not in seen:
        members.append(project.gip)

    return {
        'can_manage_section_leaders': True,
        'section_leaders': assignments,
        'leaders_count': len(assignments),
        'leader_free_sections': [
            section for section in sections
            if section.pk not in assigned_section_ids
        ],
        'leader_candidates': members,
        'gap_section_code': GAP_SECTION_CODE,
    }


class SectionLeaderAssignView(LoginRequiredMixin, View):
    """Назначение руководителя группы на раздел проекта (POST)."""

    def post(self, request, project_id):
        project = project_or_404(request.user, project_id)
        if not can_manage_cycles(request.user, project):
            raise PermissionDenied(
                'Назначать руководителей разделов может ГИП проекта '
                'или администратор'
            )
        raw_section = (request.POST.get('section') or '').strip()
        section = (
            Section.objects.filter(project=project, pk=int(raw_section)).first()
            if raw_section.isdigit() else None
        )
        target = _user_by_id((request.POST.get('user') or '').strip())
        if section is None:
            messages.error(request, 'Выберите раздел проекта.')
            return redirect(participants_url(project))
        try:
            assign_section_leader(
                request.user,
                project,
                section,
                target,
                is_gap=bool(request.POST.get('is_gap')),
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'Руководитель раздела {section.code} назначен: '
                f'{target.get_full_name() or target.username}.',
            )
        return redirect(participants_url(project))


class SectionLeaderRemoveView(LoginRequiredMixin, View):
    """Снятие назначения руководителя группы с раздела (POST)."""

    def post(self, request, project_id, section_id):
        project = project_or_404(request.user, project_id)
        if not can_manage_cycles(request.user, project):
            raise PermissionDenied(
                'Снимать руководителей разделов может ГИП проекта '
                'или администратор'
            )
        section = get_object_or_404(
            Section.objects.filter(project=project), pk=section_id,
        )
        try:
            removed = remove_section_leader(
                request.user, project, section,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            if removed:
                messages.success(
                    request,
                    f'Назначение на раздел {section.code} снято.',
                )
            else:
                messages.warning(
                    request,
                    f'На раздел {section.code} никто не назначен.',
                )
        return redirect(participants_url(project))


class TaskAcceptWorkView(LoginRequiredMixin, View):
    """Кнопка «Принять работу» в карточке задания (раздел-цель)."""

    def post(self, request, project_id, task_id):
        project = project_or_404(request.user, project_id)
        task = get_object_or_404(
            DesignTask.objects.filter(project=project), pk=task_id,
        )
        task_url = reverse(
            'storage:task_detail', args=[project.pk, task.pk],
        )
        try:
            section_work.accept_section_work(request.user, task)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'Работа по заданию #{task.pk} принята: '
                f'{task.get_status_display()}.',
            )
        return redirect(task_url)


class TaskAssigneeView(LoginRequiredMixin, View):
    """Кнопка «Назначить исполнителя» в карточке задания (POST)."""

    def post(self, request, project_id, task_id):
        project = project_or_404(request.user, project_id)
        task = get_object_or_404(
            DesignTask.objects.filter(project=project), pk=task_id,
        )
        task_url = reverse(
            'storage:task_detail', args=[project.pk, task.pk],
        )
        raw_assignee = (request.POST.get('assignee') or '').strip()
        clear = raw_assignee in ('', '0')
        assignee = _user_by_id(raw_assignee) if not clear else None
        if not clear and assignee is None:
            messages.error(request, 'Выберите исполнителя из участников проекта.')
            return redirect(task_url)
        try:
            section_work.assign_task_assignee(
                request.user, task, assignee,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            if assignee is None:
                messages.success(request, 'Исполнитель снят с задания.')
            else:
                messages.success(
                    request,
                    f'Исполнитель задания #{task.pk}: '
                    f'{assignee.get_full_name() or assignee.username}.',
                )
        return redirect(task_url)


def task_section_work_context(user, task) -> dict:
    """Контекст блока «Приёмка работы» карточки задания (Ф0.2).

    Кнопка «Принять работу» — по праву ``can_accept_section_work`` и
    статусу («Выполнено»/«На проверке»); «Назначить исполнителя» — по
    праву ``can_assign_task_assignee``. Обе проверки дублируются
    сервисами на POST (вторая линия защиты).
    """
    can_accept = section_work.can_accept_section_work(user, task)
    can_assign = section_work.can_assign_task_assignee(user, task)
    return {
        'can_accept_work': (
            can_accept
            and task.status in section_work.ACCEPT_ALLOWED_STATUSES
        ),
        'can_assign_task_assignee': can_assign,
        'task_assignee_choices': (
            section_work.task_assignee_choices(task) if can_assign else []
        ),
        'my_sections': list(section_work.my_sections(user, task.project)),
    }
