"""Страницы каталога «Агенты института» (волна 2): витрина и карточка должности.

Тонкие вьюхи только читают: данные собирает сервис
``institute.domain.services.agent_catalog`` (матрица v2 + реестр БД). Доступ —
как у страниц панели института: гейт ``AI_CHECKS_ENABLED`` (``_gated`` → 404),
``login_required`` (аноним → 302 на вход), затем ``access.ensure_panel_access``
(пользователь привязан к компании или superuser; иначе 403). Никаких записей:
выдача/аттестация — только человеком через существующие страницы админки
(ссылка видна администратору). Неизвестный код должности → 404.
"""

from __future__ import annotations

import uuid

from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from institute.domain import access
from institute.domain import agent_skills as matrix
from institute.domain.position_aliases import find_position
from institute.domain.services import agent_catalog
from institute.domain.services import agent_position_runs as launch_service
from institute.views import _gated

__all__ = ['agent_catalog_list', 'agent_catalog_detail', 'agent_position_launch']


def _filter_choices() -> dict:
    return {
        'stages': [
            {'code': code, 'label': matrix.STAGE_LABELS[code]}
            for code in matrix.STAGES
        ],
        'disciplines': [
            {'code': item.code, 'title': item.title}
            for item in matrix.DISCIPLINES
        ],
    }


def _manage_links(request, position_code=None) -> dict:
    """Нативные страницы выдачи/аттестации института — только администратору.

    Право то же, что и раньше у ссылок в карточке: staff + право управления
    аттестацией (``access.can_manage_skill_registry``). Ведём на собственный
    интерфейс института, а не в Django-админку.
    """
    if not access.can_manage_skill_registry(request.user):
        return {'can_manage': False, 'manage_urls': {}}
    grants_url = reverse('institute:skill_grant_list')
    if position_code:
        grants_url = f'{grants_url}?{urlencode({"position": position_code})}'
    return {
        'can_manage': True,
        'manage_urls': {
            'grants': grants_url,
            'skills': reverse('institute:skill_list'),
        },
    }


@_gated
@require_GET
def agent_catalog_list(request):
    """``GET /institute/agents/`` — витрина 28 должностей института (волна 2)."""
    access.ensure_panel_access(request.user)
    catalog = agent_catalog.build_catalog(request.GET)
    context = {
        'catalog': catalog,
        'filters': catalog['filters'],
        'rows': catalog['rows'],
        'has_filters': catalog['has_filters'],
        **_filter_choices(),
    }
    return render(request, 'institute/agent_catalog.html', context)


@_gated
@require_GET
def agent_catalog_detail(request, code: str):
    """``GET /institute/agents/<code>/`` — карточка должности каталога."""
    access.ensure_panel_access(request.user)
    detail = agent_catalog.build_detail(code)
    if detail is None:
        raise Http404('Должность института не найдена.')
    company = getattr(getattr(request.user, 'userprofile', None), 'company', None)
    position = (
        find_position(detail['position']['code'])
        if detail['position']['in_registry'] else None
    )
    bound = (
        launch_service.bound_graph(position, company)
        if position is not None and company is not None else None
    )
    context = {
        **detail,
        **_manage_links(request, detail['position']['code']),
        'bound_graph': bound,
        'launch_url': reverse('institute:agent_launch', args=[code]),
    }
    return render(request, 'institute/agent_detail.html', context)


def _launch_projects(user) -> list[dict]:
    """Проекты пользователя для формы запуска: стадия и активные разделы."""
    rows = []
    for project in access.accessible_projects(user)[:200]:
        try:
            stage = matrix.normalize_stage(project.stage)
            stage_label = matrix.STAGE_LABELS[stage]
        except ValueError:
            stage, stage_label = '', 'стадия не задана'
        sections = [
            {'code': section.code, 'name': section.name}
            for section in project.sections.filter(state='active').order_by('order', 'code')
        ]
        rows.append({
            'id': project.pk, 'code': project.code, 'name': project.name,
            'stage': stage, 'stage_label': stage_label, 'sections': sections,
        })
    return rows


@_gated
@require_http_methods(['GET', 'POST'])
def agent_position_launch(request, code: str):
    """``/institute/agents/<code>/run/`` — форма запуска агента должности (волна 3).

    GET — форма (проект, раздел — необязательное сужение, входные данные);
    POST — запуск через ``agent_position_runs.launch_position_run``
    (резолв контекста, отказ без навыков с диагностикой, идемпотентность по
    скрытому ключу формы, граф привязан к должности). Успех — PRG-редирект
    на страницу запуска ``agent_builder:run-detail``.
    """
    access.ensure_panel_access(request.user)
    detail = agent_catalog.build_detail(code)
    if detail is None:
        raise Http404('Должность института не найдена.')
    error = ''
    error_code = ''
    status_code = 200
    form = {'project': '', 'section_code': '', 'query': '', 'idempotency_key': uuid.uuid4().hex}
    if request.method == 'POST':
        form = {
            'project': (request.POST.get('project') or '').strip(),
            'section_code': (request.POST.get('section_code') or '').strip(),
            'query': (request.POST.get('query') or '').strip()[:4000],
            'idempotency_key': (
                (request.POST.get('idempotency_key') or '').strip()[:128]
                or uuid.uuid4().hex
            ),
        }
        try:
            run = launch_service.launch_position_run(
                code, form['project'], user=request.user,
                section_code=form['section_code'] or None,
                input={'query': form['query']},
                idempotency_key=form['idempotency_key'],
            )
        except launch_service.PositionRunError as exc:
            error, error_code, status_code = exc.message, exc.code, exc.http_status
        else:
            return redirect('agent_builder:run-detail', run_id=run.pk)
    context = {
        'position': detail['position'],
        'projects': _launch_projects(request.user),
        'form': form,
        'error': error,
        'error_code': error_code,
        'can_launch': bool(detail['position']['in_registry']),
        'back_url': reverse('institute:agent_detail', args=[code]),
    }
    return render(request, 'institute/agent_run_form.html', context, status=status_code)
