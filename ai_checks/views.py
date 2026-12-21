"""UI ИИ-контура (Ф1): ИИ-поиск, отчёт ГИПу, база знаний.

Все вьюхи доступны только при AI_CHECKS_ENABLED=True (иначе 404).

Финальная архитектура ИИ-контура (этап 20):
- ИИ-поиск: фильтры по разделу/типу источника (треб. 8), история запросов
  с поиском/фильтрами/пагинацией (треб. 9, 10);
- База знаний: блоки «Документы проекта» и «Внутренние стандарты»
  (треб. 7), переиндексация проекта/документа (треб. 5);
- Отчёт ГИПу: история отчётов (треб. 13).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, F
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from ai_checks.domain.models import (
    GeneratedReport,
    InternalDocument,
    RagQuery,
)
from ai_checks.domain.privacy import (
    RAG_ANSWER_NOT_STORED_NOTICE,
    REPORT_SUMMARY_NOT_STORED_NOTICE,
    report_llm_display,
)
from ai_checks.domain.services import (
    KB_CODE_PREFIX,
    generate_gip_report,
    gip_report_docx,
    gip_report_pdf,
    knowledge_documents,
    parse_rag_sections,
    rag_answer,
    rag_report_pdf as build_rag_report_pdf,
    reindex_document,
    reindex_project,
    remove_knowledge_document,
    upload_knowledge_document,
)
from storage.domain.services import get_accessible_projects
from ai_checks.tasks import index_knowledge_document_task
from storage.domain.models import Document, DocumentVersion

logger = logging.getLogger(__name__)

# База знаний: тип документа → папка в «Прочие исходные данные» (ИРД).
_KB_FOLDER_BY_DOC_TYPE = {
    'customer_req': 'Требования заказчика',
    'internal_standard': 'Внутренние стандарты',
    'past_issues': 'Прошлые замечания',
}

# Треб. 8: пример-подсказка (чип) для формы ИИ-поиска.
RAG_EXAMPLE_QUESTIONS = (
    'Какие нагрузки из ОВ учтены в ЭОМ?',
    'Какие требования заказчика к вентиляции?',
    'Что говорит внутренний стандарт о составе РЧ?',
)


def _ensure_enabled() -> None:
    if not settings.AI_CHECKS_ENABLED:
        raise Http404('ИИ-контур выключен (AI_CHECKS_ENABLED=False)')


def _rag_groups(sources: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """Группирует источники по типу (треб. 8): проект → стандарты."""
    order = ('project', 'standard')
    labels = {
        'project': 'Документы проекта',
        'standard': 'Внутренние стандарты',
    }
    groups = []
    for group in order:
        items = [
            source for source in sources
            if source.get('type', 'standard') == group
        ]
        if items:
            groups.append((group, labels[group], items))
    return groups


RAG_HISTORY_PAGE_SIZE = 20


@login_required
@require_GET
@never_cache  # HTMX-фрагмент: без этого браузер/SW может отдавать устаревший статус прогона
def rag_panel(request, project_id: int):
    """HTMX-фрагмент вкладки «ИИ-поиск»: форма вопроса и история."""
    _ensure_enabled()
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    return render(request, 'ai_checks/_rag.html', {
        'project': project,
        'sections': project.sections.order_by('order', 'pk'),
        'example_questions': RAG_EXAMPLE_QUESTIONS,
    })


@login_required
@require_POST
def rag_search(request, project_id: int):
    """HTMX-фрагмент: ответ и источники с цитатами (сгруппированы).

    Треб. 8: фильтры «раздел» (ОВ/ЭОМ/АР…) и «тип источника»
    (проект/стандарт). После ответа история запросов обновляется
    out-of-band (треб. 9).
    """
    _ensure_enabled()
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    question = (request.POST.get('question') or '').strip()
    section_code = (request.POST.get('section_code') or '').strip()
    source_type = (request.POST.get('source_type') or '').strip() or None
    error = ''
    result = {'answer': '', 'sources': []}
    if not question:
        error = 'Введите вопрос.'
    elif source_type not in (None, 'project', 'standard'):
        error = 'Некорректный тип источника.'
    else:
        try:
            result = rag_answer(
                question,
                project.pk,
                request.user,
                section_code=section_code or None,
                source_type=source_type,
                model=_selected_model(request),
            )
        except ValueError as exc:
            error = str(exc)
        except NotImplementedError:
            # SQLite-режим (dev без Docker): векторный поиск только на PG.
            error = (
                'Векторный поиск доступен только на PostgreSQL. '
                'Поднимите dev-стек: docker compose -f docker-compose.dev.yml up -d.'
            )
        except RuntimeError as exc:
            # Блок 2 зачистки 2026-11-09: адаптер эмбеддингов строгий —
            # без модели bge-m3/зависимостей он падает с понятной ошибкой
            # вместо заглушки; показываем её в панели поиска (не 500).
            error = str(exc)

    response = render(request, 'ai_checks/_rag_results.html', {
        'project': project,
        'question': question,
        'answer': result['answer'],
        # UI-аудит (треб. 6.2): блоки справки Вопрос/Ответ/Источники/
        # Выводы/Рекомендации + pk для «Скачать справку (PDF)» (треб. 6.3).
        'sections': result.get('sections') or parse_rag_sections(
            result['answer'],
        ),
        'query_id': result.get('query_id'),
        'sources': result['sources'],
        'groups': _rag_groups(result['sources']),
        'error': error,
    })
    if not error:
        # Треб. 9: история видна всем участникам — обновляем блок OOB.
        from django.template import loader

        history_html = loader.render_to_string(
            'ai_checks/_rag_history.html',
            {**_rag_history_context(project, request), 'oob': True},
            request=request,
        )
        response.content += history_html.encode(
            response.charset or 'utf-8',
        )
    return response


def _project_members(project) -> list:
    """Участники проекта (для фильтра истории по автору, треб. 10)."""
    members = {
        membership.user
        for membership in project.memberships.select_related('user')
        if membership.user_id
    }
    gip = project.gip
    if gip is not None:
        members.add(gip)
    return sorted(members, key=lambda user: (user.last_name, user.username))


def _rag_history_context(project, request) -> dict:
    """Контекст истории ИИ-поиска: фильтры, пагинация (треб. 9, 10)."""
    queries = RagQuery.objects.filter(project=project).select_related('user')

    search_q = (request.GET.get('q') or request.POST.get('q') or '').strip()
    if search_q:
        queries = queries.filter(question__icontains=search_q)

    author_id = (
        request.GET.get('author') or request.POST.get('author') or ''
    ).strip()
    if author_id.isdigit():
        queries = queries.filter(user_id=int(author_id))

    date_from_raw = (
        request.GET.get('date_from') or request.POST.get('date_from') or ''
    ).strip()
    date_to_raw = (
        request.GET.get('date_to') or request.POST.get('date_to') or ''
    ).strip()
    try:
        if date_from_raw:
            queries = queries.filter(
                created_at__date__gte=date.fromisoformat(date_from_raw),
            )
        if date_to_raw:
            queries = queries.filter(
                created_at__date__lte=date.fromisoformat(date_to_raw),
            )
    except ValueError:
        # Некорректная дата — фильтр игнорируется, страница не падает.
        pass

    try:
        page_number = max(1, int(request.GET.get('page') or 1))
    except ValueError:
        page_number = 1
    page = Paginator(queries, RAG_HISTORY_PAGE_SIZE).get_page(page_number)

    return {
        'project': project,
        'page_obj': page,
        'members': _project_members(project),
        # UI-аудит (треб. 7.1): кнопка «Удалить» — только admin/gip.
        'can_delete': _report_allowed(getattr(request, 'user', None)),
        'filters': {
            'q': search_q,
            'author': author_id,
            'date_from': date_from_raw,
            'date_to': date_to_raw,
        },
    }


@login_required
@require_GET
def rag_history(request, project_id: int):
    """HTMX-фрагмент: история ИИ-поиска проекта (треб. 9, 10).

    Поиск по вопросу, фильтры по автору и датам, пагинация.
    Видна всем участникам проекта.
    """
    _ensure_enabled()
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    return render(
        request, 'ai_checks/_rag_history.html',
        _rag_history_context(project, request),
    )


@login_required
@require_GET
def rag_history_item(request, project_id: int, pk: int):
    """HTMX-фрагмент: ответ и источники выбранного запроса (треб. 9)."""
    _ensure_enabled()
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    query = get_object_or_404(
        RagQuery.objects.filter(project=project).select_related(
            'user', 'llm_call',
        ),
        pk=pk,
    )
    return render(request, 'ai_checks/_rag_history_detail.html', {
        'project': project,
        'query': query,
        # FR-9/S-03: сырой ответ модели в БД не хранится — показываем
        # вопрос, метаданные, источники и честную пометку.
        'answer_notice': RAG_ANSWER_NOT_STORED_NOTICE,
        'groups': _rag_groups(query.sources or []),
    })


# UI-аудит: CRUD истории ИИ-поиска (треб. 7), отчётов (треб. 8) и
# справки (треб. 6.3). Права удаления/скачивания — как у отчёта ГИПу
# (_report_allowed: admin/gip); проверка проекта — по доступным проектам.


def _rag_query_for_manage(request, project_id: int, pk: int) -> RagQuery:
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    if not _report_allowed(request.user):
        raise Http404('Удаление истории доступно только ГИП/администратору')
    return get_object_or_404(
        RagQuery.objects.filter(project=project), pk=pk,
    )


@login_required
@require_POST
def rag_history_delete(request, project_id: int, pk: int):
    """Удаление запроса из истории ИИ-поиска (треб. 7.1, admin/gip)."""
    _ensure_enabled()
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    query = _rag_query_for_manage(request, project_id, pk)
    query.delete()
    # Возвращаем обновлённый фрагмент истории (OOB — как после поиска).
    from django.template import loader

    return HttpResponse(
        loader.render_to_string(
            'ai_checks/_rag_history.html',
            {**_rag_history_context(project, request), 'oob': True},
            request=request,
        ),
    )


@login_required
@require_POST
def rag_history_bulk_delete(request, project_id: int):
    """Групповое удаление запросов из истории ИИ-поиска (admin/gip)."""
    from django.db import transaction

    _ensure_enabled()
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    if not _report_allowed(request.user):
        raise Http404('Удаление истории доступно только ГИП/администратору')
    ids = request.POST.getlist('rag_query_ids')
    with transaction.atomic():
        RagQuery.objects.filter(project=project, pk__in=ids).delete()
    # Возвращаем обновлённый фрагмент истории (OOB — как rag_history_delete).
    from django.template import loader

    return HttpResponse(
        loader.render_to_string(
            'ai_checks/_rag_history.html',
            {**_rag_history_context(project, request), 'oob': True},
            request=request,
        ),
    )


@login_required
@require_POST
def report_delete(request, pk: int):
    """Удаление отчёта ГИПу (треб. 8.1, admin/gip)."""
    _ensure_enabled()
    report = get_object_or_404(GeneratedReport.objects.select_related('project'), pk=pk)
    get_object_or_404(
        get_accessible_projects(request.user), pk=report.project_id,
    )
    if not _report_allowed(request.user):
        raise Http404('Удаление отчёта доступно только ГИП/администратору')
    report.delete()
    # Обновлённый фрагмент истории отчётов (id корня всегда задан —
    # меняем outerHTML по #aiReportHistory).
    from django.template import loader

    return HttpResponse(
        loader.render_to_string(
            'ai_checks/_report_history.html',
            {
                'reports': _gip_reports(report.project),
                'summary_notice': REPORT_SUMMARY_NOT_STORED_NOTICE,
            },
        ),
    )


@login_required
@require_GET
def rag_report_pdf(request, pk: int):
    """Скачивание справки ИИ-поиска в PDF (треб. 6.3, reportlab)."""
    _ensure_enabled()
    query = get_object_or_404(
        RagQuery.objects.select_related('project', 'user', 'llm_call'), pk=pk,
    )
    if query.project_id is not None:
        get_object_or_404(
            get_accessible_projects(request.user), pk=query.project_id,
        )
    response = HttpResponse(
        build_rag_report_pdf(query), content_type='application/pdf',
    )
    response['Content-Disposition'] = (
        f'attachment; filename="rag_report_{query.pk}.pdf"'
    )
    return response


def _selected_model(request) -> str | None:
    """Модель из UI: только из разрешённого списка настроек."""
    allowed = {
        code for code, _label in getattr(settings, 'AI_AVAILABLE_MODELS', [])
    }
    model = (request.POST.get('model') or '').strip()
    return model if model in allowed else None


def _report_allowed(user) -> bool:
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    return profile is not None and profile.role in ('gip', 'admin')


def _report_project(request, project_id: int):
    project = get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )
    if not _report_allowed(request.user):
        raise Http404('Отчёт ГИПу доступен только ГИП/администратору')
    return project


@login_required
@require_GET
def report_panel(request, project_id: int):
    """HTMX-фрагмент вкладки «Отчёт ГИПу»: форма периода и история.

    Треб. 13: под формой — список последних отчётов (дата, период,
    автор, кнопки PDF/Word). Вкладка целиком видна только ГИП/админ.
    """
    _ensure_enabled()
    project = _report_project(request, project_id)
    today = timezone.localdate()
    return render(request, 'ai_checks/_report.html', {
        'project': project,
        'default_start': (today - timedelta(days=30)).isoformat(),
        'default_end': today.isoformat(),
        'reports': _gip_reports(project),
        'summary_notice': REPORT_SUMMARY_NOT_STORED_NOTICE,
    })


def _annotate_report_llm(report):
    """Безопасное представление статуса LLM-вызова для шаблонов отчёта."""
    report.llm_display = report_llm_display(report.llm_call)
    return report


def _gip_reports(project):
    """История отчётов ГИПа (треб. 13): последние 20 по дате.

    Статус вызова LLM (ok/error/stopped/invalid_limit) и причина
    останова — только безопасные подписи (report_llm_display), без
    сырого error_message провайдера.
    """
    reports = list(
        GeneratedReport.objects
        .filter(project=project)
        .select_related('created_by', 'llm_call')[:20]
    )
    return [_annotate_report_llm(report) for report in reports]


@login_required
@require_POST
def report_generate(request, project_id: int):
    """HTMX-фрагмент: сводка отчёта + ссылка на скачивание JSON."""
    _ensure_enabled()
    project = _report_project(request, project_id)
    error = ''
    report = None
    summary_text = ''
    try:
        period_start = date.fromisoformat(
            (request.POST.get('period_start') or '').strip(),
        )
        period_end = date.fromisoformat(
            (request.POST.get('period_end') or '').strip(),
        )
    except ValueError:
        error = 'Укажите корректные даты периода.'
    else:
        try:
            result = generate_gip_report(
                project, period_start, period_end, request.user,
                model=_selected_model(request),
            )
        except ValueError as exc:
            error = str(exc)
        else:
            report = _annotate_report_llm(result.report)
            # FR-9/S-03 (вариант A): резюме текущего запроса — только в
            # ответе/шаблоне, в БД оно не сохраняется.
            summary_text = result.summary_text

    # UX-аудит P0-3: человекочитаемый период формируется во вьюхе.
    # Раньше шаблон выводил report.period (ISO 'YYYY-MM-DD..YYYY-MM-DD'
    # из модели) — без дат в привычном формате; ключа payload.period
    # в payload вообще не существует.
    return render(request, 'ai_checks/_report_result.html', {
        'project': project,
        'report': report,
        'error': error,
        'reports': _gip_reports(project),
        'summary_notice': REPORT_SUMMARY_NOT_STORED_NOTICE,
        'summary_text': summary_text,
        'period_label': (
            f'{period_start:%d.%m.%Y} — {period_end:%d.%m.%Y}'
            if report else ''
        ),
    })


def _report_for_download(request, pk: int):
    _ensure_enabled()
    report = get_object_or_404(
        GeneratedReport.objects.select_related('project'), pk=pk,
    )
    get_object_or_404(
        get_accessible_projects(request.user), pk=report.project_id,
    )
    if not _report_allowed(request.user):
        raise Http404('Отчёт ГИПу доступен только ГИП/администратору')
    return report


@login_required
@require_GET
def report_pdf(request, pk: int):
    """Скачивание отчёта ГИПа в PDF (reportlab, шрифт с кириллицей)."""
    report = _report_for_download(request, pk)
    response = HttpResponse(
        gip_report_pdf(report), content_type='application/pdf',
    )
    response['Content-Disposition'] = (
        f'attachment; filename="gip_report_{report.pk}.pdf"'
    )
    return response


@login_required
@require_GET
def report_docx(request, pk: int):
    """Скачивание отчёта ГИПа в Word (python-docx)."""
    report = _report_for_download(request, pk)
    response = HttpResponse(
        gip_report_docx(report),
        content_type=(
            'application/vnd.openxmlformats-officedocument'
            '.wordprocessingml.document'
        ),
    )
    response['Content-Disposition'] = (
        f'attachment; filename="gip_report_{report.pk}.docx"'
    )
    return response


# ---------- База знаний: UI проекта ----------

def _knowledge_allowed(user) -> bool:
    return _report_allowed(user)


def _kb_project(request, project_id: int):
    if not _knowledge_allowed(request.user):
        raise Http404('База знаний доступна только ГИП/администратору')
    return get_object_or_404(
        get_accessible_projects(request.user), pk=project_id,
    )


def _kb_document(request, project_id: int, pk: int):
    project = _kb_project(request, project_id)
    document = knowledge_documents(project).filter(pk=pk).first()
    if document is None:
        raise Http404('Документ базы знаний не найден')
    return project, document


def project_documents(project):
    """Документы проекта для блока «Документы проекта» (треб. 7).

    Текущие версии неудалённых документов (кроме KB-* — они показаны
    в блоке «Внутренние стандарты») с бейджем ИИ-индексации (треб. 3).
    """
    return (
        DocumentVersion.objects
        .filter(
            document__project=project,
            document__is_deleted=False,
            document__current_version=F('pk'),
        )
        .exclude(document__code__startswith=KB_CODE_PREFIX)
        .select_related('document', 'document__section', 'document__folder')
        .annotate(chunk_count=Count('ai_chunks'))
        .order_by('document__section__order', 'document__code')
    )


def _render_kb_projects(request, project):
    return render(request, 'ai_checks/_kb_projects.html', {
        'project': project,
        'project_versions': project_documents(project),
    })


def _render_kb_table(request, project):
    return render(request, 'ai_checks/_kb_table.html', {
        'project': project,
        'documents': knowledge_documents(project),
    })


@login_required
@require_GET
def kb_panel(request, project_id: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Вкладка «База знаний» (треб. 7): два блока + модалка загрузки.

    «Документы проекта» — таблица с ИИ-статусом и кнопкой
    «Переиндексировать проект» (треб. 5); «Внутренние стандарты» —
    таблица InternalDocument с кнопкой «Загрузить стандарт».
    """
    project = _kb_project(request, project_id)
    return render(request, 'ai_checks/_kb.html', {
        'project': project,
        'documents': knowledge_documents(project),
        'doc_types': [
            ('customer_req', 'Требования заказчика'),
            ('internal_standard', 'Внутренний стандарт'),
            ('past_issues', 'Прошлые замечания'),
        ],
    })


@login_required
@require_GET
def kb_table(request, project_id: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """HTMX-фрагмент: таблица документов базы знаний (стандарты)."""
    project = _kb_project(request, project_id)
    return _render_kb_table(request, project)


@login_required
@require_GET
def kb_projects_table(request, project_id: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """HTMX-фрагмент: таблица «Документы проекта» (треб. 7)."""
    project = _kb_project(request, project_id)
    return _render_kb_projects(request, project)


@login_required
@require_POST
def kb_reindex_project_view(request, project_id: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Кнопка «Переиндексировать проект» (треб. 5, 7)."""
    project = _kb_project(request, project_id)
    reindex_project(project.pk, request.user)
    return _render_kb_projects(request, project)


@login_required
@require_POST
def kb_reindex_document_view(request, project_id: int, document_id: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Переиндексация одного документа проекта (треб. 5)."""
    project = _kb_project(request, project_id)
    get_object_or_404(
        Document.objects.filter(project=project, is_deleted=False),
        pk=document_id,
    )
    reindex_document(document_id, request.user)
    return _render_kb_projects(request, project)


@login_required
@require_POST
def kb_upload(request, project_id: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Загрузка PDF в базу знаний + постановка индексации в Celery."""
    project = _kb_project(request, project_id)
    uploaded = request.FILES.get('file')
    if uploaded is None or not uploaded.name.lower().endswith('.pdf'):
        return _render_kb_table(request, project)
    doc_type = (request.POST.get('doc_type') or '').strip()
    tenant_scope = (request.POST.get('tenant_scope') or 'project').strip()
    title = (request.POST.get('title') or '').strip()[:255]
    # Документ базы знаний кладём в соответствующую папку ИРД
    # («Прочие исходные данные» → подпапка по типу документа).
    from storage.domain.services import get_or_create_ird_subfolder

    folder = get_or_create_ird_subfolder(
        project, request.user, _KB_FOLDER_BY_DOC_TYPE.get(
            doc_type, 'Внутренние стандарты',
        ),
    )
    try:
        internal = upload_knowledge_document(
            request.user, project, uploaded, title, doc_type, tenant_scope,
            folder=folder,
        )
    except ValueError:
        return _render_kb_table(request, project)
    index_knowledge_document_task.delay(internal.pk)
    return _render_kb_table(request, project)


@login_required
@require_POST
def kb_reindex(request, project_id: int, pk: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Переиндексация документа базы знаний."""
    project, document = _kb_document(request, project_id, pk)
    document.indexing_status = 'pending'
    document.save(update_fields=['indexing_status'])
    index_knowledge_document_task.delay(document.pk)
    return _render_kb_table(request, project)


@login_required
@require_POST
def kb_disable(request, project_id: int, pk: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Мягкое удаление из базы знаний (is_active=False)."""
    project, document = _kb_document(request, project_id, pk)
    remove_knowledge_document(document)
    return _render_kb_table(request, project)


@login_required
def kb_document_edit(request, project_id: int, pk: int):
    """Редактирование документа базы знаний: название и тип (треб. 9.1).

    GET — HTMX-фрагмент с формой (встраивается в строку таблицы),
    POST — сохранение и возврат обновлённой таблицы (как после загрузки).
    """
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    project, document = _kb_document(request, project_id, pk)
    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()[:255]
        doc_type = (request.POST.get('doc_type') or '').strip()
        allowed_types = {
            code for code, _label in InternalDocument.DocType.choices
        }
        if title:
            document.title = title
        if doc_type in allowed_types:
            document.doc_type = doc_type
        document.save(update_fields=['title', 'doc_type', 'updated_at'])
        return _render_kb_table(request, project)
    return render(request, 'ai_checks/_kb_edit_form.html', {
        'project': project,
        'document': document,
        'doc_types': InternalDocument.DocType.choices,
    })


@login_required
@require_GET
def kb_chunks(request, project_id: int, pk: int):
    _ensure_enabled()  # гейт флага (был пропущен — БЗ открывалась при выключенном ИИ-контуре)
    """Фрагмент: текст чанков документа базы знаний (первые 20)."""
    _project, document = _kb_document(request, project_id, pk)
    return render(request, 'ai_checks/_kb_chunks.html', {
        'document': document,
        'chunks': list(document.chunks.order_by('seq')[:20]),
    })
