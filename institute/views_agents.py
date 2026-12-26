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

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from institute.domain import access
from institute.domain import agent_skills as matrix
from institute.domain.services import agent_catalog
from institute.views import _gated

__all__ = ['agent_catalog_list', 'agent_catalog_detail']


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


def _manage_links(request, position_pk=None) -> dict:
    """Ссылки на существующие страницы выдачи/аттестации — только персоналу."""
    user = request.user
    if not (user.is_staff and access.can_manage_attestation(user)):
        return {'can_manage': False, 'manage_urls': {}}
    urls = {
        'grants': reverse('admin:institute_skillgrant_changelist'),
        'attestation_cycles': reverse('admin:institute_attestationcycle_changelist'),
        'skills': reverse('admin:institute_skill_changelist'),
    }
    if position_pk is not None:
        urls['position'] = reverse('admin:institute_position_change', args=[position_pk])
    return {'can_manage': True, 'manage_urls': urls}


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
    context = {
        **detail,
        **_manage_links(request, detail['position_pk']),
    }
    return render(request, 'institute/agent_detail.html', context)
