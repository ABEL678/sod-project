"""Плановый объём работ в чел-часах по разделам: интерфейс и JSON-API.

Решение владельца (дословно): «объем работ в чел-часах вводят Руководители
разделов по результату своей оценки».

Вьюхи тонкие: разбирают запрос, зовут сервис
:mod:`storage.domain.services.plan_volume` и переводят доменные исключения в
ответы. Ни прав, ни правил значений здесь нет — они в сервисе.

Эндпоинты:

* ``GET  /projects/<id>/plan-volumes/`` — страница «Плановый объём по
  разделам»: план, факт, отклонение и форма ввода для своих разделов;
* ``POST /projects/<id>/plan-volumes/`` — форма ввода (руководитель своего
  раздела или админ компании);
* ``GET  /projects/<id>/plan-volumes/api/`` — тот же агрегат в JSON (разделы,
  проект, циклы, этапы) с маркерами достоверности;
* ``POST /projects/<id>/plan-volumes/api/`` — ввод значения из API.
"""

import json
import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from storage.domain.models import Section
from storage.domain.services import (
    PlanVolumeAccessDenied,
    PlanVolumeInputInvalid,
    get_accessible_projects,
    history_for_volume,
    managed_section_ids,
    plan_volume_for_section,
    plan_volume_report,
    plan_volumes_by_section,
    set_section_plan_volume,
)

logger = logging.getLogger(__name__)

PAGE_TEMPLATE = 'storage/section_plan_volumes.html'


def _project_or_404(request, project_id):
    return get_object_or_404(get_accessible_projects(request.user), pk=project_id)


def _page_url(project) -> str:
    return reverse('storage:section_plan_volumes', args=[project.pk])


def _safe_next(request, project) -> str:
    """Куда вернуться после формы: только локальный путь."""
    candidate = (request.POST.get('next') or '').strip()
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return _page_url(project)


def _json_body(request):
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JsonResponse({'error': 'тело запроса: ожидался JSON'}, status=400)
    if not isinstance(payload, dict):
        return None, JsonResponse({'error': 'тело запроса: ожидался объект'}, status=400)
    return payload, None


def _section_from_payload(request, project, raw_section_id):
    """Раздел проекта по идентификатору из запроса: ``(section, error)``."""
    if isinstance(raw_section_id, str) and raw_section_id.strip().isdigit():
        raw_section_id = int(raw_section_id.strip())
    if not isinstance(raw_section_id, int) or isinstance(raw_section_id, bool):
        return None, JsonResponse(
            {'error': 'section_id: ожидался идентификатор раздела'}, status=400,
        )
    section = Section.objects.filter(project=project, pk=raw_section_id).first()
    if section is None:
        return None, JsonResponse(
            {'error': 'section_id: раздел не найден в проекте'}, status=400,
        )
    return section, None


def _annotated_report(request, project) -> dict:
    """Отчёт плюс права: какие разделы пользователь вправе править.

    История изменений отдаётся только по **своим** разделам руководителя:
    это рабочий журнал правок, а не публичный список по всему проекту.
    """
    report = plan_volume_report(project)
    managed = managed_section_ids(request.user, project)
    volumes = plan_volumes_by_section(project)
    rows = []
    for row in report['sections']:
        history = []
        if row['section_id'] in managed:
            volume = volumes.get(row['section_id'])
            if volume is not None:
                history = [
                    change.as_dict() for change in history_for_volume(volume)
                ]
        rows.append(row | {
            'can_manage': row['section_id'] in managed,
            'history': history,
        })
    report['can_manage_section_ids'] = sorted(managed)
    report['sections'] = rows
    return report


class SectionPlanVolumesView(LoginRequiredMixin, View):
    """Страница «Плановый объём по разделам»: план, факт, отклонение."""

    def get(self, request, project_id):
        project = _project_or_404(request, project_id)
        report = _annotated_report(request, project)
        return render(request, PAGE_TEMPLATE, {
            'project': project,
            'report': report,
            'rows': report['sections'],
            'project_block': report['project'],
            'cycles': report['cycles'],
            'stages': report['stages'],
            'managed_section_ids': report['can_manage_section_ids'],
            'can_manage_any': bool(report['can_manage_section_ids']),
        })


class SectionPlanVolumeSetView(LoginRequiredMixin, View):
    """Форма ввода планового объёма раздела (руководитель своего раздела)."""

    def post(self, request, project_id):
        project = _project_or_404(request, project_id)
        section, error = _section_from_payload(
            request, project, request.POST.get('section_id'),
        )
        if error is not None:
            messages.error(request, 'раздел: не найден в проекте')
            return redirect(_safe_next(request, project))

        try:
            volume = set_section_plan_volume(
                actor=request.user,
                project=project,
                section=section,
                plan_hours=request.POST.get('plan_hours'),
                comment=request.POST.get('comment', ''),
            )
        except PlanVolumeAccessDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except PlanVolumeInputInvalid as exc:
            messages.error(request, str(exc))
            return redirect(_safe_next(request, project))

        messages.success(
            request,
            f'Плановый объём раздела {section.code}: {volume.plan_hours} '
            'чел-часов.',
        )
        return redirect(_safe_next(request, project))


class SectionPlanVolumesApiView(LoginRequiredMixin, View):
    """JSON-API планового объёма: чтение агрегата и ввод значения."""

    def get(self, request, project_id):
        project = _project_or_404(request, project_id)
        report = _annotated_report(request, project)
        report['project_id'] = project.pk
        return JsonResponse(report)

    def post(self, request, project_id):
        project = _project_or_404(request, project_id)
        payload, error = _json_body(request)
        if error is not None:
            return error

        section, error = _section_from_payload(
            request, project, payload.get('section_id'),
        )
        if error is not None:
            return error

        try:
            volume = set_section_plan_volume(
                actor=request.user,
                project=project,
                section=section,
                plan_hours=payload.get('plan_hours'),
                comment=payload.get('comment', ''),
            )
        except PlanVolumeAccessDenied:
            return JsonResponse(
                {'error': 'плановый объём вводит руководитель своего раздела'},
                status=403,
            )
        except PlanVolumeInputInvalid as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        return JsonResponse({
            'volume': volume.as_dict(),
            'history': [
                change.as_dict()
                for change in history_for_volume(volume)
            ],
        })
