"""Журнал возврата замечаний предъявления: API и страница (R8-часть 2).

Вьюхи тонкие: разбирают запрос, зовут доменный сервис
(:mod:`waves.domain.presentation_returns`) и переводят доменные исключения в
ответы. Прав, правил возврата и отбора замечаний здесь нет.

Эндпоинты:

* ``GET  projects/<id>/remarks-returns/`` — страница журнала возврата проекта
  с формой возврата по протоколу;
* ``GET  projects/<id>/remarks-returns/api/`` — журнал проекта + предложение
  следующего цикла по протоколам с основанием возврата;
* ``POST projects/<id>/presentations/<record_id>/returns/`` — выполнить возврат
  (JSON: ``issue_ids`` **или** явный ``all_issues: true``, ``target_wave_id``,
  ``comment``; без выбора замечаний — 400, а не возврат всех).

Почему отдельное действие, а не автоматика в ``record_outcome``: какие
замечания возвращать и в какой цикл — решение человека (записка
``_analysis/sod_r8_remarks.md`` §3).
"""

import json
import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views import View

from storage.domain.models import Project

from waves.adapters.common import htmx_redirect, project_or_404
from waves.domain import presentation_returns
from waves.domain.increments import can_manage_increments
from waves.domain.models import Wave
from waves.domain.presentation_models import (
    PresentationOutcome,
    PresentationRecord,
)

logger = logging.getLogger(__name__)


# =====================================================================
# Разбор запроса
# =====================================================================


def _json_body(request):
    """Тело JSON-запроса: ``(payload, error_response)``."""
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JsonResponse(
            {'error': 'тело запроса: ожидался JSON'}, status=400,
        )
    if not isinstance(payload, dict):
        return None, JsonResponse(
            {'error': 'тело запроса: ожидался объект'}, status=400,
        )
    return payload, None


def _record_or_404(project: Project, record_id) -> PresentationRecord:
    return get_object_or_404(
        PresentationRecord.objects.select_related('wave', 'project'),
        project=project, pk=record_id,
    )


def _target_wave(project: Project, raw):
    """Цикл возврата из тела запроса; ``None`` — «предложи следующий».

    Проверку «позже цикла протокола» здесь не дублируем: она доменная и
    живёт в ``presentation_returns._resolve_target_wave``. Вьюха проверяет
    только принадлежность проекта — чтобы «чужой цикл» не выглядел как ошибка
    правила возврата.
    """
    if raw is None or raw == '':
        return None
    try:
        wave_id = int(raw)
    except (TypeError, ValueError):
        raise ValueError('Цикл возврата не найден') from None
    wave = Wave.objects.filter(project=project, pk=wave_id).first()
    if wave is None:
        raise ValueError('Цикл возврата не найден')
    return wave


# =====================================================================
# Представление журнала
# =====================================================================


def _basis_label(basis) -> str:
    return dict(PresentationOutcome.Outcome.choices).get(basis, basis)


def _records_payload(project: Project) -> list:
    """Протоколы с основанием возврата и предложенным циклом.

    Отдаются только протоколы, у которых основание есть и есть замечания:
    «возврата нет» (``accepted`` или протокол без исходов) не должен выглядеть
    как доступное действие.
    """
    rows = []
    records = (
        PresentationRecord.objects.filter(project=project)
        .select_related('wave')
        .order_by('number')
    )
    for record in records:
        basis = presentation_returns.return_basis(record)
        if basis is None:
            continue
        returned = presentation_returns.returned_issue_ids(record)
        issues = [
            {
                'id': issue.pk,
                'document_code': issue.document.code,
                'description': issue.description,
                'status': issue.status,
                'is_returned': issue.pk in returned,
            }
            for issue in presentation_returns.returnable_issues(record)
        ]
        if not issues:
            continue
        suggested = presentation_returns.next_cycle(record.wave)
        rows.append({
            'record_id': record.pk,
            'record_number': record.number,
            'record_external_id': record.external_id,
            'source_wave_id': record.wave_id,
            'source_wave_number': record.wave.number,
            'basis': basis,
            'basis_label': _basis_label(basis),
            'suggested_target_wave_id': (
                None if suggested is None else suggested.pk
            ),
            'suggested_target_wave_number': (
                None if suggested is None else suggested.number
            ),
            'issues': issues,
        })
    return rows


def _journal_payload(project: Project) -> dict:
    returns = list(presentation_returns.remark_returns(project))
    return {
        'project_id': project.pk,
        'records': _records_payload(project),
        'returns': [row.as_dict() for row in returns],
    }


# =====================================================================
# Вьюхи
# =====================================================================


class RemarksReturnsApiView(LoginRequiredMixin, View):
    """JSON-API журнала возврата проекта.

    Записи читают все, у кого есть доступ к проекту (как и замечания);
    оформляет возврат только ГИП или администратор — это показывает
    ``can_manage``.
    """

    def get(self, request, project_id):
        project = project_or_404(request.user, project_id)
        payload = _journal_payload(project)
        payload['can_manage'] = can_manage_increments(request.user, project)
        return JsonResponse(payload)


class PresentationReturnApiView(LoginRequiredMixin, View):
    """Выполнить возврат замечаний протокола (JSON)."""

    def post(self, request, project_id, record_id):
        project = project_or_404(request.user, project_id)
        record = _record_or_404(project, record_id)
        payload, error = _json_body(request)
        if error is not None:
            return error

        issue_ids = payload.get('issue_ids')
        if issue_ids is not None and not isinstance(issue_ids, list):
            return JsonResponse(
                {'error': 'issue_ids: ожидался список идентификаторов'},
                status=400,
            )
        all_issues = payload.get('all_issues', False)
        if not isinstance(all_issues, bool):
            return JsonResponse(
                {'error': 'all_issues: ожидалось true/false'},
                status=400,
            )
        if issue_ids is None and not all_issues:
            # Отсутствие выбора — не «вернуть всё»: массовый возврат только
            # явным флагом ``all_issues`` (аудит R8-части 2, I-1).
            return JsonResponse(
                {'error': presentation_returns.NO_SELECTION_ERROR},
                status=400,
            )
        try:
            target_wave = _target_wave(project, payload.get('target_wave_id'))
            rows = presentation_returns.return_remarks(
                user=request.user,
                record=record,
                target_wave=target_wave,
                issue_ids=issue_ids,
                comment=payload.get('comment', ''),
                all_issues=all_issues,
            )
        except PermissionDenied:
            return JsonResponse(
                {'error': 'нет прав на возврат замечаний проекта'}, status=403,
            )
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        return JsonResponse({
            'record_id': record.pk,
            'returns': [row.as_dict() for row in rows],
            'journal': _journal_payload(project)['returns'],
        })


class RemarksReturnsView(LoginRequiredMixin, View):
    """Страница журнала возврата: таблица записей и форма возврата.

    Пометка «возвращено» берётся из журнала, а не из поля замечания: модель
    ``Issue`` по ТЗ (R8) не меняется.
    """

    def get(self, request, project_id):
        project = project_or_404(request.user, project_id)
        journal = _journal_payload(project)
        return render(request, 'waves/remark_returns.html', {
            'project': project,
            'records': journal['records'],
            'returns': journal['returns'],
            'can_manage': can_manage_increments(request.user, project),
            # Только циклы, в которые возврат осмыслен: закрытый цикл не
            # предлагается и не принимается (аудит R8-части 2, I-2).
            'waves': Wave.objects.filter(
                project=project,
                status__in=presentation_returns.RETURN_CYCLE_STATUSES,
            ).order_by('number'),
        })

    def post(self, request, project_id):
        project = project_or_404(request.user, project_id)
        record = get_object_or_404(
            PresentationRecord.objects.select_related('wave', 'project'),
            project=project, pk=request.POST.get('record_id'),
        )
        try:
            target_wave = _target_wave(
                project, request.POST.get('target_wave_id'),
            )
            presentation_returns.return_remarks(
                user=request.user,
                record=record,
                target_wave=target_wave,
                # Всегда список: пустой отбор — отказ, а не «вернуть всё»
                # (``getlist`` никогда не возвращает ``None``; аудит I-1).
                issue_ids=request.POST.getlist('issue_ids'),
                comment=request.POST.get('comment', ''),
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return htmx_redirect(request, _journal_url(project))

        messages.success(
            request,
            f'Замечания протокола №{record.number} возвращены в состав работ '
            f'следующего цикла.',
        )
        return htmx_redirect(request, _journal_url(project))


def _journal_url(project: Project) -> str:
    return reverse('waves:remark_returns', args=[project.pk])
