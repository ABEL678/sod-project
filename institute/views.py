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
from django.contrib.auth import get_user_model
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
from institute.domain.coverage_models import (
    CoverageDecisionAction,
    CoverageItem,
    CoverageStatus,
)
from institute.domain.decision_models import FindingHumanDecision
from institute.domain.models import CandidateStatus, ReviewTaskStatus
from institute.domain.services import coverage as coverage_services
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

# --------------------------------------------------------------------------
# S-45 (FR-25): панель покрытия разделов — просмотр и решения
# --------------------------------------------------------------------------

def _post_int(request, name: str):
    raw = (request.POST.get(name) or '').strip()
    if raw.isdigit():
        return int(raw)
    return None


def _coverage_detail_context(request, section, *, error: str = '') -> dict:
    entries = coverage_services.section_entries(section)
    cards = []
    for entry in entries:
        cards.append({
            'entry': entry,
            'item': entry.item,
            'result': entry.result,
            'requires_decision': entry.requires_decision,
            'decisions': list(coverage_services.get_decisions(entry.item)),
        })
    can_decide = access.can_decide_coverage(request.user, section)
    context = {
        'section': section,
        'cards': cards,
        'counts': coverage_services.summarize(entries),
        'total_count': len(cards),
        'can_decide': can_decide,
        'statuses': CoverageStatus.choices,
        'decision_actions': CoverageDecisionAction.choices,
        'error': error,
        'grants': list(coverage_services.available_grants()) if can_decide else [],
        'links': list(coverage_services.available_links(section)) if can_decide else [],
        'responsible_candidates': [],
    }
    if can_decide:
        context['responsible_candidates'] = (
            get_user_model().objects.filter(
                userprofile__company_id=section.company_id, is_active=True,
            ).order_by('username')
        )
    return context


def _coverage_render(request, section, *, error: str = '', status: int = 200):
    return render(
        request, 'institute/coverage_detail.html',
        _coverage_detail_context(request, section, error=error), status=status,
    )


@_gated
@require_GET
def coverage_list(request):
    """Панель покрытия: записи реестра, статусы, незакрытые позиции."""
    access.ensure_panel_access(request.user)
    project_id = _int_param(request, 'project')
    status = (request.GET.get('status') or '').strip()
    allowed = {value for value, _ in CoverageStatus.choices} | {'requires_decision'}
    if status not in allowed:
        status = ''

    items_qs = (
        CoverageItem.objects.select_related(
            'section', 'position', 'skill', 'grant', 'grant__skill',
            'grant__position', 'link', 'human_owner',
        )
        .prefetch_related('skill__steps')
        .order_by('code', 'pk')
    )
    sections = (
        access.accessible_coverage_sections(request.user)
        .select_related('project', 'section', 'document', 'owner')
        .prefetch_related(Prefetch('items', queryset=items_qs))
        .order_by('project__code', 'code', 'pk')
    )
    if project_id:
        sections = sections.filter(project_id=project_id)

    cards = []
    all_entries = []
    for section in sections:
        entries = coverage_services.build_coverage_entries(section.items.all())
        if status == 'requires_decision':
            shown = [e for e in entries if e.requires_decision]
        elif status:
            shown = [e for e in entries if e.result.status == status]
        else:
            shown = entries
        if status and not shown:
            continue
        all_entries.extend(entries)
        cards.append({
            'section': section,
            'entries': shown,
            'all_count': len(entries),
            'counts': coverage_services.summarize(entries),
            'unresolved_count': sum(1 for e in entries if e.requires_decision),
        })

    page_obj = Paginator(cards, PAGE_SIZE).get_page(request.GET.get('page'))
    filters = {'project': project_id or '', 'status': status}
    context = {
        'page_obj': page_obj,
        'cards': page_obj.object_list,
        'total_count': page_obj.paginator.count,
        'summary': coverage_services.summarize(all_entries),
        'projects': access.accessible_projects(request.user),
        'statuses': CoverageStatus.choices,
        'filters': filters,
        'page_query': _page_query(filters),
    }
    return render(request, 'institute/coverage_list.html', context)


@_gated
@require_GET
def coverage_detail(request, pk: int):
    """Карточка записи реестра: позиции, покрытие, незакрытые и история решений."""
    access.ensure_panel_access(request.user)
    section = access.get_visible_coverage_section(request.user, pk)
    return _coverage_render(request, section)


@_gated
@require_POST
def coverage_item_assign(request, pk: int):
    """Решение «назначить скилл + звено/должность» (POST)."""
    access.ensure_panel_access(request.user)
    item = access.get_visible_coverage_item(request.user, pk)
    section = item.section
    access.ensure_decide_coverage(request.user, section)
    grant_id = _post_int(request, 'grant')
    link_id = _post_int(request, 'link')
    grant = None
    link = None
    if grant_id:
        grant = coverage_services.available_grants().filter(pk=grant_id).first()
    if link_id:
        link = coverage_services.available_links(section).filter(pk=link_id).first()
    if grant is None:
        return _coverage_render(
            request, section,
            error='Выберите действующую выдачу (должность × утверждённый скилл).',
        )
    if link_id and link is None:
        return _coverage_render(
            request, section, error='Выбранное звено недоступно для этого раздела.',
        )
    try:
        coverage_services.assign_skill_unit(
            item, actor=request.user, grant=grant, link=link,
            reason=request.POST.get('reason', ''),
        )
    except ValidationError as exc:
        error = exc.messages[0] if exc.messages else 'Проверьте выбранные данные.'
        return _coverage_render(request, section, error=error)
    return redirect(reverse('institute:coverage_detail', args=[section.pk]))


@_gated
@require_POST
def coverage_item_human_only(request, pk: int):
    """Решение «только человек»: ответственный/роль/обязанность/обоснование/срок."""
    access.ensure_panel_access(request.user)
    item = access.get_visible_coverage_item(request.user, pk)
    section = item.section
    access.ensure_decide_coverage(request.user, section)
    responsible_id = _post_int(request, 'responsible')
    responsible = None
    if responsible_id:
        responsible = get_user_model().objects.filter(
            pk=responsible_id, is_active=True,
        ).first()
    try:
        coverage_services.decide_human_only(
            item, actor=request.user, responsible=responsible,
            role=request.POST.get('role', ''),
            duty=request.POST.get('duty', ''),
            reason=request.POST.get('reason', ''),
            due_date=request.POST.get('due_date', ''),
        )
    except ValidationError as exc:
        error = exc.messages[0] if exc.messages else 'Проверьте введённые данные.'
        return _coverage_render(request, section, error=error)
    return redirect(reverse('institute:coverage_detail', args=[section.pk]))


@_gated
@require_POST
def coverage_item_reopen(request, pk: int):
    """Пересмотр/повторное открытие позиции (нужна причина)."""
    access.ensure_panel_access(request.user)
    item = access.get_visible_coverage_item(request.user, pk)
    section = item.section
    access.ensure_decide_coverage(request.user, section)
    try:
        coverage_services.reopen_item(
            item, actor=request.user, reason=request.POST.get('reason', ''),
        )
    except ValidationError as exc:
        error = exc.messages[0] if exc.messages else 'Проверьте введённые данные.'
        return _coverage_render(request, section, error=error)
    return redirect(reverse('institute:coverage_detail', args=[section.pk]))


@_gated
@require_POST
def coverage_item_archive(request, pk: int):
    """Вывести позицию в архив (нужна причина; архив — не покрытие)."""
    access.ensure_panel_access(request.user)
    item = access.get_visible_coverage_item(request.user, pk)
    section = item.section
    access.ensure_decide_coverage(request.user, section)
    try:
        coverage_services.archive_item(
            item, actor=request.user, reason=request.POST.get('reason', ''),
        )
    except ValidationError as exc:
        error = exc.messages[0] if exc.messages else 'Проверьте введённые данные.'
        return _coverage_render(request, section, error=error)
    return redirect(reverse('institute:coverage_detail', args=[section.pk]))
