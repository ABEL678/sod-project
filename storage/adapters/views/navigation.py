"""Навигация и служебные страницы: палитра, поиск, офлайн, service worker.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

import hashlib
import re

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.contrib.staticfiles import finders
from django.shortcuts import get_object_or_404
from django.template.loader import get_template
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from storage.domain.models import Document
from storage.domain.services import (
    get_accessible_projects,
    get_accessible_sections,
    get_readable_documents,
    search_documents,
)

from issues.models import Issue

from .common import _recent_documents


class PaletteSearchView(LoginRequiredMixin, View):
    """Командная палитра (Волна 3): JSON-поиск по Ctrl+K.

    Ищет по проектам, документам и замечаниям, доступным пользователю.
    """

    def get(self, request):
        query = (request.GET.get('q') or '').strip()
        if len(query) < 2:
            return JsonResponse(
                {'projects': [], 'documents': [], 'issues': []}
            )

        projects = (
            get_accessible_projects(request.user)
            .filter(Q(code__icontains=query) | Q(name__icontains=query))
            .order_by('code')[:5]
        )
        documents = (
            get_readable_documents(request.user)
            .filter(Q(code__icontains=query) | Q(name__icontains=query))
            .select_related('project')
            .order_by('code')[:6]
        )
        issues = (
            Issue.objects.filter(
                document__in=get_readable_documents(request.user),
                document__is_deleted=False,
            )
            .filter(
                Q(description__icontains=query)
                | Q(document__code__icontains=query)
            )
            .select_related('document')[:6]
        )

        def _doc_url(document):
            return reverse('storage:document_detail', args=[document.pk])

        return JsonResponse({
            'projects': [
                {
                    'title': '{} — {}'.format(p.code, p.name),
                    'url': reverse('storage:project_detail', args=[p.pk]),
                }
                for p in projects
            ],
            'documents': [
                {
                    'title': '{} — {}'.format(d.code, d.name),
                    'meta': d.project.code,
                    'url': _doc_url(d),
                }
                for d in documents
            ],
            'issues': [
                {
                    'title': 'Замечание №{}: {}'.format(
                        i.pk, (i.description or '')[:80]
                    ),
                    'meta': i.document.code,
                    'url': _doc_url(i.document),
                }
                for i in issues
            ],
        })


class ServiceWorkerView(View):
    """Отдаёт sw.js из корня сайта — PWA для площадки (Волна 3).

    Scope сервис-воркера определяется расположением файла, поэтому
    маршрут обязан жить на ``/sw.js``, а не в ``/static/js/``.

    Спринт 3 (P2): в отдаёмый файл подставляется версия кэша, собранная
    из хэша содержимого пре-кэшируемых файлов. Поменялась статика —
    изменился текст sw.js — браузер сам переустановит воркер и соберёт
    свежий кэш; ручной бамп CACHE_NAME не нужен.
    """

    #: маркер в static/js/sw.js, заменяемый на версию кэша
    VERSION_MARKER = '__CACHE_VERSION__'

    def get(self, request):
        sw_path = finders.find('js/sw.js')
        if sw_path is None:
            raise Http404('sw.js не найден в static')
        with open(sw_path, encoding='utf-8') as handle:
            source = handle.read()
        if self.VERSION_MARKER in source:
            source = source.replace(
                self.VERSION_MARKER, self._cache_version(sw_path, source),
            )
        response = HttpResponse(source, content_type='application/javascript')
        response['Service-Worker-Allowed'] = '/'
        return response

    @classmethod
    def _cache_version(cls, sw_path, sw_source):
        """MD5-хэш пре-кэша: содержимое файлов из PRECACHE_URLS + шаблон /offline/.

        Считается один раз на процесс (статика меняется только при выкатке);
        файлы, не найденные через staticfiles, пропускаются — install
        всё равно делает allSettled.
        """
        cached = getattr(cls, '_cache_version_value', None)
        if cached:
            return cached

        digest = hashlib.md5()
        url_list = re.search(
            r'const PRECACHE_URLS = \[(.*?)\]', sw_source, re.S,
        )
        urls = re.findall(r"'([^']+)'", url_list.group(1)) if url_list else []
        for url in urls:
            if not url.startswith('/static/'):
                continue
            static_path = finders.find(url.removeprefix('/static/'))
            if not static_path:
                continue
            digest.update(url.encode('utf-8'))
            try:
                with open(static_path, 'rb') as handle:
                    digest.update(handle.read())
            except OSError:
                continue
        try:
            template = get_template('storage/offline.html')
            digest.update(template.template.source.encode('utf-8'))
        except Exception:
            pass

        version = digest.hexdigest()[:10]
        cls._cache_version_value = version
        return version


class OfflineView(TemplateView):
    """Офлайн-заглушка для PWA (кэшируется service worker)."""

    template_name = 'storage/offline.html'
class SearchView(LoginRequiredMixin, TemplateView):
    template_name = 'storage/search.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        project = get_object_or_404(
            get_accessible_projects(user),
            pk=self.kwargs['project_id'],
        )
        sections = get_accessible_sections(user, project)

        query = (self.request.GET.get('q') or '').strip()

        selected_section = None
        section_id = (self.request.GET.get('section') or '').strip()
        if section_id:
            try:
                selected_section = sections.filter(pk=int(section_id)).first()
            except (TypeError, ValueError):
                selected_section = None

        doc_type_choices = Document.DOC_TYPE_CHOICES
        doc_type = (self.request.GET.get('doc_type') or '').strip()
        if doc_type not in dict(doc_type_choices):
            doc_type = ''

        status_choices = Document.STATUS_CHOICES
        status = (self.request.GET.get('status') or '').strip()
        if status not in dict(status_choices):
            status = ''

        documents = search_documents(
            user=user,
            project=project,
            query=query,
            section=selected_section,
            doc_type=doc_type or None,
            status=status or None,
        )

        # Спринт 7: «Недавние» показываем только в пустом поиске —
        # там это отправная точка, а не шум над таблицей проекта.
        recent_documents = (
            _recent_documents(self.request, user, project)
            if not query
            else []
        )

        context.update({
            'project': project,
            'documents': documents,
            'query': query,
            'sections': sections,
            'selected_section': selected_section,
            'selected_doc_type': doc_type,
            'selected_status': status,
            'doc_type_choices': doc_type_choices,
            'status_choices': status_choices,
            'recent_documents': recent_documents,
        })
        return context
