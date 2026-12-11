"""Общие помощники вьюх контура циклов (веха Ф0, пакеты Ф0.1–Ф0.2).

Здесь только разбор запроса и ответа: доступ к объектам, ответ HTMX и
статус ответа формы с ошибками. Права, инварианты и переходы статусов
живут в домене (``waves.domain.*``) — вьюхи их не дублируют.
"""

from datetime import date

from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect

from storage.domain.services import get_accessible_projects


def project_or_404(user, project_id):
    """Проект только из доступных пользователю (чужая компания → 404)."""
    return get_object_or_404(get_accessible_projects(user), pk=project_id)


def htmx_redirect(request, url):
    """После успешного POST: HTMX получает 204 + HX-Redirect (без modal)."""
    if getattr(request, 'htmx', False):
        response = HttpResponse(status=204)
        response['HX-Redirect'] = url
        return response
    return redirect(url)


def parse_date(raw, field_label):
    """Дата из поля формы; пусто и мусор — ``ValueError`` с текстом для UI."""
    raw = (raw or '').strip()
    if not raw:
        raise ValueError(f'Укажите {field_label}')
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError(f'Некорректная дата: {field_label}') from None


def form_error_status(request):
    """Статус ответа формы с ошибками: 200 для HTMX-фрагмента, иначе 400.

    Иначе htmx не подменит фрагмент формы (прецедент Ф0.1,
    ``WaveCreateView``).
    """
    return 200 if getattr(request, 'htmx', False) else 400
