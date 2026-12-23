"""HTMX-панель находок и человеческие решения (S-17) + гейт (S-20).

Все маршруты института (список/детали задач и находок, запись решения):

- при ``AI_CHECKS_ENABLED=False`` — 404 (до аутентификации/чтения данных;
  ничего не пишется) — единый паттерн ``_ensure_enabled`` ИИ-контура;
- при ``True`` — ``login_required``, затем RBAC/Company
  (``institute.domain.access``: предикаты ядра, без копии ролей).

Запись решения — только сервис ``record_finding_decision``; вьюха не меняет
``Issue``/``Document`` и не вызывает ``update_issue_status``. «Принято» не
означает «исправлено»/«закрыто».
"""

from __future__ import annotations

from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from institute import presentation
from institute.domain import access
from institute.domain.decision_models import FindingHumanDecision
from institute.domain.models import CandidateStatus, ReviewTaskStatus
from institute.domain.services.decisions import (
    get_finding_decisions,
    record_finding_decision,
)
from institute.domain.services.report import (
    REPORT_FORMATS,
    build_review_report,
    export_report,
)

PAGE_SIZE = 20


def _ensure_enabled() -> None:
    """Гейт ИИ-контура: при ``AI_CHECKS_ENABLED=False`` — 404 (FR-10, S-20)."""
    if not getattr(settings, 'AI_CHECKS_ENABLED', False):
        raise Http404('ИИ-контур выключен (AI_CHECKS_ENABLED=False)')


def _gated(view):
    """Сначала гейт флага (404), затем ``login_required`` (302 на вход)."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        _ensure_enabled()
        return login_required(view)(request, *args, **kwargs)
    return wrapper


def _is_htmx(request) -> bool:
    return request.headers.get('HX-Request') == 'true'


def _int_param(request, name: str):
    raw = (request.GET.get(name) or '').strip()
    if raw.isdigit():
        return int(raw)
    return None


def _page_query(filters: dict) -> str:
    return urlencode({key: value for key, value in filters.items() if value})


def _paginate(request, queryset):
    return Paginator(queryset, PAGE_SIZE).get_page(request.GET.get('page'))


def _decisions_prefetch():
    return Prefetch(
        'human_decisions',
        queryset=(
            FindingHumanDecision.objects.select_related('author')
            .order_by('-decided_at', '-pk')
        ),
    )


# --------------------------------------------------------------------------
# Списки: задачи сверки и находки
# --------------------------------------------------------------------------

@_gated
@require_GET
def review_list(request):
    """Список задач сверки: статусы, фильтры проект/документ/статус, пагинация."""
    access.ensure_panel_access(request.user)
    tasks = access.accessible_review_tasks(request.user).select_related(
        'document', 'document__project', 'issue', 'position', 'version',
    ).order_by('-created_at', '-pk')

    project_id = _int_param(request, 'project')
    document_id = _int_param(request, 'document')
    status = (request.GET.get('status') or '').strip()
    if status not in dict(ReviewTaskStatus.choices):
        status = ''
    if project_id:
        tasks = tasks.filter(document__project_id=project_id)
    if document_id:
        tasks = tasks.filter(document_id=document_id)
    if status:
        tasks = tasks.filter(status=status)

    page_obj = _paginate(request, tasks)
    # get_readable_documents уже делает select_related('project', 'section');
    # .only() с частичным набором полей конфликтует с этим (FieldError).
    documents = access.accessible_documents(request.user)
    if project_id:
        documents = documents.filter(project_id=project_id)
    context = {
        'page_obj': page_obj,
        'tasks': page_obj.object_list,
        'total_count': page_obj.paginator.count,
        'projects': access.accessible_projects(request.user),
        'documents': documents,
        'statuses': ReviewTaskStatus.choices,
        'filters': {
            'project': project_id or '',
            'document': document_id or '',
            'status': status,
        },
        'page_query': _page_query({
            'project': project_id or '',
            'document': document_id or '',
            'status': status,
        }),
    }
    return render(request, 'institute/review_list.html', context)


@_gated
@require_GET
def finding_list(request):
    """Список находок: машинный статус, фильтры проект/документ/задача/статус."""
    access.ensure_panel_access(request.user)
    findings = access.accessible_findings(request.user).select_related(
        'task', 'task__document', 'task__document__project', 'issue',
    ).order_by('-created_at', '-pk')

    project_id = _int_param(request, 'project')
    document_id = _int_param(request, 'document')
    task_id = _int_param(request, 'task')
    status = (request.GET.get('status') or '').strip()
    if status not in dict(CandidateStatus.choices):
        status = ''
    if project_id:
        findings = findings.filter(task__document__project_id=project_id)
    if document_id:
        findings = findings.filter(task__document_id=document_id)
    if task_id:
        findings = findings.filter(task_id=task_id)
    if status:
        findings = findings.filter(candidate_status=status)

    page_obj = _paginate(request, findings)
    documents = access.accessible_documents(request.user)
    if project_id:
        documents = documents.filter(project_id=project_id)
    tasks = access.accessible_review_tasks(request.user).select_related(
        'document',
    ).order_by('-created_at', '-pk')
    if project_id:
        tasks = tasks.filter(document__project_id=project_id)
    if document_id:
        tasks = tasks.filter(document_id=document_id)
    filters = {
        'project': project_id or '',
        'document': document_id or '',
        'task': task_id or '',
        'status': status,
    }
    context = {
        'page_obj': page_obj,
        'findings': page_obj.object_list,
        'total_count': page_obj.paginator.count,
        'projects': access.accessible_projects(request.user),
        'documents': documents,
        'tasks': tasks[:200],
        'statuses': CandidateStatus.choices,
        'filters': filters,
        'page_query': _page_query(filters),
    }
    return render(request, 'institute/finding_list.html', context)


# --------------------------------------------------------------------------
# Детали: задача сверки и находка
# --------------------------------------------------------------------------

@_gated
@require_GET
def review_detail(request, pk: int):
    """Карточка задачи сверки: реквизиты и список находок с решениями."""
    access.ensure_panel_access(request.user)
    task = access.get_visible_task(request.user, pk)
    findings = list(
        task.findings.select_related(
            'task', 'task__document', 'task__version', 'issue',
            'issue__document',
            'collector_position', 'verifier_position',
        ).prefetch_related(_decisions_prefetch())
        .order_by('-created_at', '-pk')
    )
    cards = []
    for finding in findings:
        decisions = list(finding.human_decisions.all())
        # task.findings уже дал task; presentation не делает лишних запросов.
        finding.task = task
        cards.append(
            presentation.finding_presentation(
                request.user, finding, decisions=decisions,
            ),
        )
    context = {
        'task': task,
        'finding_cards': cards,
        'finding_count': len(cards),
        'document_url': presentation.task_viewer_url(task),
    }
    return render(request, 'institute/review_detail.html', context)


@_gated
@require_GET
def finding_detail(request, pk: int):
    """Карточка находки: цитата/место/OCR/хэш/PDF и журнал решений."""
    access.ensure_panel_access(request.user)
    finding = access.get_visible_finding(request.user, pk)
    decisions = list(get_finding_decisions(finding))
    context = presentation.finding_presentation(
        request.user, finding, decisions=decisions,
    )
    return render(request, 'institute/finding_detail.html', context)


# --------------------------------------------------------------------------
# Запись человеческого решения (append-only; HTMX + обычный POST)
# --------------------------------------------------------------------------

def _decision_render(request, finding, *, error='', submitted_decision='',
                     submitted_comment='', status=200):
    decisions = list(get_finding_decisions(finding))
    context = presentation.finding_presentation(
        request.user, finding, decisions=decisions,
    )
    context.update({
        'decision_error': error,
        'submitted_decision': submitted_decision,
        'submitted_comment': submitted_comment,
    })
    if _is_htmx(request):
        return render(
            request, 'institute/_finding_decisions.html', context,
            status=status,
        )
    return render(
        request, 'institute/finding_detail.html', context, status=status,
    )


@_gated
@require_POST
def finding_decision(request, pk: int):
    """Записать решение по находке: новая строка журнала, без смены Issue/Document."""
    access.ensure_panel_access(request.user)
    finding = access.get_visible_finding(request.user, pk)
    access.ensure_decide_finding(request.user, finding)

    decision = request.POST.get('decision', '')
    comment = request.POST.get('comment', '')
    try:
        record_finding_decision(
            user=request.user,
            finding=finding,
            decision=decision,
            comment=comment,
        )
    except ValidationError as exc:
        error = exc.messages[0] if exc.messages else 'Проверьте введённые данные.'
        return _decision_render(
            request, finding, error=error,
            submitted_decision=decision, submitted_comment=comment,
        )

    if _is_htmx(request):
        return _decision_render(request, finding)
    return redirect(
        f"{reverse('institute:finding_detail', args=[finding.pk])}#decisions",
    )


# --------------------------------------------------------------------------
# Экспорт ведомости сверки (S-34, FR-15): DOCX/XLSX/PDF
# --------------------------------------------------------------------------

REPORT_SCOPES = ('task', 'document', 'project')


@_gated
@require_GET
def report_download(request, pk: int, fmt: str, scope: str = 'task'):
    """Скачать ведомость сверки (DOCX/XLSX/PDF) по задаче/документу/проекту.

    GET-only (ничего не пишет, CSRF не нужен); при выключенном
    ``AI_CHECKS_ENABLED`` — 404 до аутентификации (``_gated``); доступ —
    S-19 (чужая задача/документ/проект → 404, пользователь без компании →
    403); ``Content-Disposition`` — безопасное ASCII-имя файла.
    """
    access.ensure_panel_access(request.user)
    if fmt not in REPORT_FORMATS or scope not in REPORT_SCOPES:
        raise Http404('Формат или область ведомости не поддерживаются.')
    if scope == 'task':
        report = build_review_report(pk, request.user, 'task')
    elif scope == 'document':
        report = build_review_report(
            user=request.user, scope='document', document_id=pk,
        )
    else:
        report = build_review_report(
            user=request.user, scope='project', project_id=pk,
        )
    exported = export_report(report, fmt)
    response = HttpResponse(
        exported.content, content_type=exported.content_type,
    )
    response['Content-Disposition'] = (
        f'attachment; filename="{exported.filename}"'
    )
    response['X-Content-Type-Options'] = 'nosniff'
    return response
