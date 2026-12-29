"""Вьюхи интеграции с Вор-билдером: действие «Сгенерировать ВОР», health-индикатор.

СОД → Вор-билдер: выбор СО документа проекта → передача через API →
показ результата (метрики, ошибки валидации, текстовая ссылка на ВОР).
При недоступности сервиса — понятная ошибка без записи об успешной ВОР.
"""

from __future__ import annotations

import re

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views import View

from storage.domain.models import Document, Project
from storage.domain.services import (
    check_read_permission,
    get_accessible_projects,
)
from vor_builder.adapters import client
from vor_builder.errors import (
    VorBuilderConfigError,
    VorBuilderError,
    VorBuilderTimeoutError,
)

# Типы документов-спецификаций оборудования (СО) — фильтр по коду.
# Нет типового кода «СО» в DOC_TYPE_CHOICES — показываем все документы
# проекта с расширением .xlsx/.xls в названии; матчим по наименованию/шифру.
_SPEC_HINT_RE = re.compile(r'(СО|специф|spec)', re.IGNORECASE)


def _is_spec_like(document: Document) -> bool:
    """Эвристика: документ похож на СО (xlsx или в названии/шифре «СО»)."""
    name = document.name or ''
    code = document.code or ''
    version = document.current_version
    file_name = ''
    if version is not None and version.file:
        file_name = version.file.name or ''
    haystack = f'{name} {code} {file_name}'
    if file_name.lower().endswith(('.xlsx', '.xls')):
        return True
    return bool(_SPEC_HINT_RE.search(haystack))


def _project_documents(user, project: Project) -> list[Document]:
    """Доступные пользователю документы проекта (с проверкой чтения)."""
    docs = project.documents.all() if hasattr(project, 'documents') else Document.objects.filter(project=project)
    return [doc for doc in docs if check_read_permission(user, doc)]


def _spec_documents(user, project: Project) -> list[Document]:
    return [doc for doc in _project_documents(user, project) if _is_spec_like(doc)]


class VorBuilderPanelView(LoginRequiredMixin, View):
    """HTMX-фрагмент панели «Сгенерировать ВОР» (вкладка документов проекта)."""

    template_name = 'vor_builder/_vor_panel.html'

    def get(self, request, project_id: int):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id
        )
        specs = _spec_documents(request.user, project)
        return render(
            request,
            self.template_name,
            {
                'project': project,
                'spec_documents': specs,
                'vor_builder_healthy': client.check_health(),
            },
        )


class VorBuilderGenerateView(LoginRequiredMixin, View):
    """POST: передать выбранную СО в API Вор-билдера и показать результат."""

    template_name = 'vor_builder/_vor_result.html'

    def post(self, request, project_id: int):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id
        )
        document_id = (request.POST.get('document_id') or '').strip()
        discipline = (request.POST.get('discipline') or '').strip()
        context: dict = {
            'project': project,
            'result': None,
            'error': None,
            'document_id': document_id,
        }

        if not document_id.isdigit():
            context['error'] = 'Выберите документ СО'
            return render(request, self.template_name, context)

        document = get_object_or_404(Document, pk=int(document_id), project=project)
        if not check_read_permission(request.user, document):
            context['error'] = 'Нет прав на чтение документа'
            return render(request, self.template_name, context)
        if not discipline:
            context['error'] = 'Укажите дисциплину (например, ВК)'
            return render(request, self.template_name, context)

        version = document.current_version
        if version is None or not version.file:
            context['error'] = 'У документа нет файла для передачи'
            return render(request, self.template_name, context)

        try:
            with version.file.open('rb') as handle:
                spec_bytes = handle.read()
            filename = (version.file.name or '').rsplit('/', 1)[-1] or 'spec.xlsx'
            payload = client.call_vor_generations(
                discipline=discipline,
                spec_bytes=spec_bytes,
                spec_filename=filename,
            )
        except VorBuilderConfigError as exc:
            context['error'] = str(exc)
        except VorBuilderTimeoutError as exc:
            context['error'] = f'Вор-билдер недоступен: {exc}'
        except VorBuilderError as exc:
            context['error'] = f'Ошибка Вор-билдера: {exc}'
        else:
            context['result'] = payload
            context['output_url'] = (
                f'{client.ui_url()}'.rstrip('/') if client.ui_url() else ''
            )

        return render(request, self.template_name, context)


class VorBuilderHealthView(LoginRequiredMixin, View):
    """Health-индикатор Вор-билдера (HTMX-фрагмент)."""

    template_name = 'vor_builder/_vor_health.html'

    def get(self, request, project_id: int):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id
        )
        healthy = client.check_health()
        return HttpResponse(
            render(
                request,
                self.template_name,
                {'project': project, 'vor_builder_healthy': healthy},
            ).content,
            content_type='text/html; charset=utf-8',
        )
