"""Вьюхи вкладки «Конвейер» на странице проекта (шаг 2.2).

Тонкие Django-вьюхи поверх сервисов ``agent_builder.services.conveyor``:
панель вкладки со списком пакетов, форма создания пакета с живым счётчиком
задач (JSON ``preview``), страница пакета с таблицей задач, ручной запуск
пакета и задачи.

Права: только управляющие проектом (ГИП/админ) — тот же предикат, которым
закрыты ИИ-вкладки (``storage.domain.services.can_manage_project_participants``).
Не-управляющему вкладка не показывается (см. ``storage.adapters.views.
project_context``), прямой URL → 403. Проект ищется среди доступных
пользователю проектов (``storage.domain.services.get_accessible_projects``):
чужой или несуществующий → 404. Пакет — только своего проекта (чужой → 404).

Ошибки сервиса (``ValidationError``) показываются в UI: на форме создания —
списком у полей/общее, на кнопках запуска — flash-сообщением. 500 не возникает.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from agent_builder.domain.conveyor import rules, states as conveyor_states
from agent_builder.models import (
    AgentGraph,
    AgentTask,
    AgentTaskBatch,
)
from agent_builder.services import conveyor as conveyor_service
from storage.domain.models import Section
from storage.domain.services import (
    can_manage_project_participants,
    get_accessible_projects,
)
from waves.domain.models import Increment, Wave

__all__ = [
    'BATCH_STATUS_BADGES',
    'TASK_STATUS_BADGES',
    'conveyor_awaiting_human_count',
    'conveyor_tab_context',
    'conveyor_tab_view',
    'conveyor_preview_view',
    'batch_create_view',
    'batch_detail_view',
    'batch_start_view',
    'batch_stop_view',
    'batch_pause_view',
    'batch_resume_view',
    'batch_report_view',
    'task_start_view',
]

#: Бейджи статусов пакета (Bootstrap bg-классы, без нового CSS).
BATCH_STATUS_BADGES = {
    AgentTaskBatch.BatchStatus.DRAFT: 'bg-secondary',
    AgentTaskBatch.BatchStatus.RUNNING: 'bg-primary',
    AgentTaskBatch.BatchStatus.PAUSED: 'bg-warning text-dark',
    AgentTaskBatch.BatchStatus.STOPPING: 'bg-warning text-dark',
    AgentTaskBatch.BatchStatus.CANCELLED: 'bg-dark',
    AgentTaskBatch.BatchStatus.COMPLETED: 'bg-success',
}

#: Бейджи статусов задачи конвейера.
TASK_STATUS_BADGES = {
    AgentTask.TaskStatus.PENDING: 'bg-secondary',
    AgentTask.TaskStatus.RUNNING: 'bg-primary',
    AgentTask.TaskStatus.AWAITING_HUMAN: 'bg-warning text-dark',
    AgentTask.TaskStatus.SUCCEEDED: 'bg-success',
    AgentTask.TaskStatus.FAILED: 'bg-danger',
    AgentTask.TaskStatus.CANCELLED: 'bg-dark',
    AgentTask.TaskStatus.SKIPPED: 'bg-light text-dark border',
}

#: Разрешённый режим формы шага 2 — только ручной.
FORM_MODE_MANUAL = 'manual'
FORM_KIND_GRAPH_RUN = 'graph_run'


def _get_project_or_404(user, project_id):
    """Проект среди доступных пользователю (чужой/несуществующий → 404)."""
    return get_object_or_404(
        get_accessible_projects(user), pk=project_id,
    )


def _require_manager(user, project):
    """Управляющий проектом (ГИП/админ) — предикат ИИ-вкладок; иначе 403."""
    if not can_manage_project_participants(user, project):
        raise PermissionDenied('Вкладка «Конвейер» доступна только управляющим проекта.')


def _get_batch_or_404(project, batch_id):
    """Пакет проекта; чужой пакет (другого проекта/компании) → 404."""
    try:
        return (
            AgentTaskBatch.objects.select_related(
                'wave', 'increment', 'section', 'created_by', 'project',
            ).get(pk=batch_id, project=project)
        )
    except AgentTaskBatch.DoesNotExist:
        raise Http404('Пакет не найден.') from None


def _anchor_objects(project):
    """Объекты-якоря формы: циклы, комплекты (с номером волны), разделы."""
    waves = list(Wave.objects.filter(project=project).order_by('number', 'pk'))
    increments = list(
        Increment.objects.filter(project=project)
        .select_related('wave')
        .order_by('wave__number', 'number', 'pk')
    )
    sections = list(
        Section.objects.filter(project=project).order_by('order', 'pk')
    )
    return waves, increments, sections


def _anchor_data(project):
    """Якоря для шаблона формы и JS-счётчика (id и подписи)."""
    waves, increments, sections = _anchor_objects(project)
    return {
        'waves': [
            {'id': wave.pk, 'label': f'Цикл {wave.number} — {wave.goal[:80]}'}
            for wave in waves
        ],
        'increments': [
            {
                'id': inc.pk,
                'label': f'Комплект {inc.number} (цикл {inc.wave.number}) — {inc.name}',
            }
            for inc in increments
        ],
        'sections': [
            {'id': section.pk, 'label': f'{section.code} — {section.name}'}
            for section in sections
        ],
    }


def _company_graphs(project):
    """Графы компании проекта для выбора цели задачи."""
    return list(
        AgentGraph.objects.filter(company=project.company)
        .order_by('name', 'pk')
    )


def _anchor_label(batch):
    """Человеческая подпись якоря пакета для шапки/списка."""
    if batch.wave_id:
        wave = batch.wave
        return f'Цикл {wave.number} — {wave.goal[:80]}'
    if batch.increment_id:
        inc = batch.increment
        return f'Комплект {inc.number} — {inc.name}'
    if batch.section_id:
        section = batch.section
        return f'Раздел {section.code} — {section.name}'
    return '—'


def _parse_int(value, default=None):
    """Целое из строки формы/query; пустое или нечисловое → default."""
    text = ('' if value is None else str(value)).strip()
    if text == '':
        return default
    try:
        return int(text)
    except ValueError:
        return default


def _batch_rows(project):
    """Строки списка пакетов проекта с прогрессом «завершено/всего»."""
    terminal_set = conveyor_states.TERMINAL_TASK_STATUSES
    batches = list(
        AgentTaskBatch.objects.filter(project=project)
        .select_related('wave', 'increment', 'section', 'created_by')
        .order_by('-created_at', '-pk')
    )
    counts = {
        row['batch_id']: row
        for row in (
            AgentTask.objects.filter(batch__project=project)
            .values('batch_id')
            .annotate(
                total=Count('pk'),
                done=Count('pk', filter=Q(status__in=terminal_set)),
                awaiting=Count(
                    'pk',
                    filter=Q(status=AgentTask.TaskStatus.AWAITING_HUMAN),
                ),
            )
        )
    }
    rows = []
    for batch in batches:
        counts_row = counts.get(batch.pk) or {}
        rows.append({
            'batch': batch,
            'anchor_label': _anchor_label(batch),
            'mode_label': batch.get_mode_display(),
            'status_label': batch.get_status_display(),
            'status_badge': BATCH_STATUS_BADGES.get(batch.status, 'bg-secondary'),
            'done': counts_row.get('done', 0),
            'total': counts_row.get('total', 0),
            'awaiting': counts_row.get('awaiting', 0),
            'detail_url': reverse(
                'conveyor:batch_detail', args=[project.pk, batch.pk],
            ),
        })
    return rows


def conveyor_awaiting_human_count(project):
    """Число задач проекта в статусе ``awaiting_human`` (бейдж вкладки)."""
    return AgentTask.objects.filter(
        batch__project=project,
        status=AgentTask.TaskStatus.AWAITING_HUMAN,
    ).count()


def conveyor_tab_context(user, project):
    """Контекст панели вкладки «Конвейер» для карточки проекта (?tab=conveyor).

    Тот же список пакетов с прогрессом, что отдаёт маршрут ``conveyor:panel``;
    в storage-шаблоне карточки проекта подключается через include
    ``agent_builder/conveyor/_tab.html`` (логика и шаблоны конвейера живут в
    ``agent_builder``, в storage — только точка включения вкладки).
    ``awaiting_human_count`` — счётчик задач «ждёт человека» по проекту для
    бейджа вкладки (MVP-оповещение об эскалациях).
    """
    context = {
        'project': project,
        'rows': _batch_rows(project),
        'create_url': reverse('conveyor:batch_create', args=[project.pk]),
        'awaiting_human_count': conveyor_awaiting_human_count(project),
    }
    return context


@login_required
@require_GET
def conveyor_tab_view(request, project_id):
    """``GET /projects/<id>/conveyor/`` — панель вкладки: список пакетов."""
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    context = conveyor_tab_context(request.user, project)
    return render(request, 'agent_builder/conveyor/_tab.html', context)


@login_required
@require_GET
def conveyor_preview_view(request, project_id):
    """``GET /projects/<id>/conveyor/preview/?anchor_type=&anchor_id=`` → JSON.

    Живой счётчик формы создания: ``{"count": N}``. Некорректный якорь —
    ``{"count": 0, "error": "<код>"}`` с кодом 400 (форма показывает
    сообщение, а не 500).
    """
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    anchor_type = (request.GET.get('anchor_type') or '').strip()
    anchor_id = (request.GET.get('anchor_id') or '').strip()
    try:
        count = conveyor_service.preview_task_count(
            project, anchor_type, anchor_id,
        )
    except ValidationError as exc:
        return JsonResponse(
            {'count': 0, 'error': exc.code}, status=400,
        )
    return JsonResponse({'count': count})


def _batch_form_context(project, *, form_data=None, errors=None):
    anchors = _anchor_data(project)
    if form_data is None:
        form_data = {
            'name': '',
            'anchor_type': 'increment',
            'anchor_wave': '',
            'anchor_increment': '',
            'anchor_section': '',
            'kind': FORM_KIND_GRAPH_RUN,
            'graph': '',
            'mode': FORM_MODE_MANUAL,
            'max_parallel': rules.DEFAULT_MAX_PARALLEL,
            'max_retries': rules.DEFAULT_MAX_RETRIES,
            'task_timeout_s': rules.DEFAULT_TASK_TIMEOUT_S,
        }
    return {
        'project': project,
        'anchors': anchors,
        'graphs': _company_graphs(project),
        'form_data': form_data,
        'errors': errors or [],
        'preview_url': reverse('conveyor:preview', args=[project.pk]),
        'tab_url': reverse('conveyor:panel', args=[project.pk]),
        'cancel_url': (
            reverse('storage:project_detail', args=[project.pk])
            + '?tab=conveyor'
        ),
        'back_url': reverse('storage:project_detail', args=[project.pk]),
    }


def _limit_value(raw, default):
    """Число лимита из формы: пусто → default, нечисловое → -1 (ошибка лимитов)."""
    text = ('' if raw is None else str(raw)).strip()
    if text == '':
        return default
    try:
        return int(text)
    except ValueError:
        return -1


@login_required
@require_http_methods(['GET', 'POST'])
def batch_create_view(request, project_id):
    """``GET/POST /projects/<id>/conveyor/new/`` — форма создания пакета.

    GET — форма с select'ами якорей и графов, живым счётчиком задач (JS).
    POST — ``conveyor_service.create_batch(...)``; ошибки ``ValidationError``
    показываются списком на форме (200, без 500), успех → редирект на
    страницу пакета.
    """
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    if request.method == 'POST':
        form_data = {
            'name': (request.POST.get('name') or '').strip(),
            'anchor_type': (request.POST.get('anchor_type') or '').strip(),
            'anchor_wave': (request.POST.get('anchor_wave') or '').strip(),
            'anchor_increment': (request.POST.get('anchor_increment') or '').strip(),
            'anchor_section': (request.POST.get('anchor_section') or '').strip(),
            'kind': (request.POST.get('kind') or FORM_KIND_GRAPH_RUN).strip(),
            'graph': (request.POST.get('graph') or '').strip(),
            'mode': (request.POST.get('mode') or FORM_MODE_MANUAL).strip(),
            'max_parallel': (request.POST.get('max_parallel') or '').strip(),
            'max_retries': (request.POST.get('max_retries') or '').strip(),
            'task_timeout_s': (request.POST.get('task_timeout_s') or '').strip(),
        }
        errors = []
        graph = None
        graph_id = _parse_int(form_data['graph'])
        if graph_id is not None:
            graph = AgentGraph.objects.filter(
                pk=graph_id, company=project.company,
            ).first()
        if not form_data['name']:
            errors.append('Укажите название пакета.')
        if errors:
            context = _batch_form_context(
                project, form_data=form_data, errors=errors,
            )
            return render(
                request, 'agent_builder/conveyor/batch_form.html', context,
            )
        anchor_id = form_data.get(
            f'anchor_{form_data["anchor_type"]}', '',
        )
        try:
            batch = conveyor_service.create_batch(
                project=project,
                anchor_type=form_data['anchor_type'],
                anchor_id=anchor_id,
                name=form_data['name'],
                mode=form_data['mode'],
                kind=form_data['kind'],
                graph=graph,
                max_parallel=_limit_value(
                    form_data['max_parallel'], rules.DEFAULT_MAX_PARALLEL,
                ),
                max_retries=_limit_value(
                    form_data['max_retries'], rules.DEFAULT_MAX_RETRIES,
                ),
                task_timeout_s=_limit_value(
                    form_data['task_timeout_s'], rules.DEFAULT_TASK_TIMEOUT_S,
                ),
                created_by=request.user,
            )
        except ValidationError as exc:
            errors.extend(exc.messages)
            context = _batch_form_context(
                project, form_data=form_data, errors=errors,
            )
            return render(
                request, 'agent_builder/conveyor/batch_form.html', context,
            )
        return redirect('conveyor:batch_detail', project.pk, batch.pk)
    context = _batch_form_context(project)
    return render(request, 'agent_builder/conveyor/batch_form.html', context)


@login_required
@require_GET
def batch_detail_view(request, project_id, batch_id):
    """``GET /projects/<id>/conveyor/<batch_id>/`` — страница пакета.

    Перед рендером — идемпотентная сверка задач с их запусками
    (``sync_batch_tasks``), чтобы обновление страницы показывало актуальные
    статусы. Таблица задач и кнопки ручного запуска (только режим ``manual``).
    """
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    conveyor_service.sync_batch_tasks(batch)
    batch.refresh_from_db()
    tasks = list(
        AgentTask.objects.filter(batch=batch)
        .select_related('graph', 'agent_run', 'position', 'skill')
        .order_by('pk')
    )
    task_rows = []
    for task in tasks:
        can_start = (
            batch.status == AgentTaskBatch.BatchStatus.RUNNING
            and batch.mode == AgentTaskBatch.BatchMode.MANUAL
            and task.status == AgentTask.TaskStatus.PENDING
        )
        run = task.agent_run
        task_rows.append({
            'task': task,
            'status_label': task.get_status_display(),
            'status_badge': TASK_STATUS_BADGES.get(task.status, 'bg-secondary'),
            'kind_label': task.get_kind_display(),
            'run': run,
            'run_url': (
                reverse('agent_builder:run-detail', args=[run.pk])
                if run is not None else ''
            ),
            'show_error_code': (
                task.status in (
                    AgentTask.TaskStatus.SKIPPED,
                    AgentTask.TaskStatus.FAILED,
                )
                and bool(task.error_code)
            ),
            'is_awaiting_human': (
                task.status == AgentTask.TaskStatus.AWAITING_HUMAN
            ),
            'can_start': can_start,
            'start_url': reverse(
                'conveyor:task_start', args=[project.pk, batch.pk, task.pk],
            ),
        })
    done = sum(
        1 for task in tasks
        if task.status in conveyor_states.TERMINAL_TASK_STATUSES
    )
    status = batch.status
    context = {
        'project': project,
        'batch': batch,
        'anchor_label': _anchor_label(batch),
        'mode_label': batch.get_mode_display(),
        'status_label': batch.get_status_display(),
        'status_badge': BATCH_STATUS_BADGES.get(status, 'bg-secondary'),
        'task_rows': task_rows,
        'done_count': done,
        'total_count': len(tasks),
        'can_start_batch': status == AgentTaskBatch.BatchStatus.DRAFT,
        'show_pause': status == AgentTaskBatch.BatchStatus.RUNNING,
        'show_resume': status == AgentTaskBatch.BatchStatus.PAUSED,
        'show_stop': status in (
            AgentTaskBatch.BatchStatus.RUNNING,
            AgentTaskBatch.BatchStatus.PAUSED,
        ),
        'show_cancel': status == AgentTaskBatch.BatchStatus.DRAFT,
        'show_report_button': status != AgentTaskBatch.BatchStatus.DRAFT,
        'batch_start_url': reverse(
            'conveyor:batch_start', args=[project.pk, batch.pk],
        ),
        'batch_stop_url': reverse(
            'conveyor:batch_stop', args=[project.pk, batch.pk],
        ),
        'batch_pause_url': reverse(
            'conveyor:batch_pause', args=[project.pk, batch.pk],
        ),
        'batch_resume_url': reverse(
            'conveyor:batch_resume', args=[project.pk, batch.pk],
        ),
        'batch_report_url': reverse(
            'conveyor:batch_report', args=[project.pk, batch.pk],
        ),
        'report': _report_context(batch),
        'tab_url': reverse('conveyor:panel', args=[project.pk]),
    }
    return render(request, 'agent_builder/conveyor/batch_detail.html', context)


def _ms_label(value):
    """Миллисекунды для шаблона: None → «неизвестно» (не ноль)."""
    if value is None:
        return 'неизвестно'
    return f'{value} мс'


def _report_context(batch):
    """Снимок ``batch.report``, подготовленный для серверного рендера.

    ``None``, если отчёт ещё не собран. Тайминги и ``lessons.count`` при
    отсутствии данных выводятся как «неизвестно» (правило ТЗ шага 4).
    """
    report = batch.report if isinstance(batch.report, dict) else None
    if not report:
        return None
    labels = dict(AgentTask.TaskStatus.choices)
    counts = report.get('status_counts') or {}
    status_rows = [
        {
            'status': code,
            'label': labels.get(code, code),
            'badge': TASK_STATUS_BADGES.get(code, 'bg-secondary'),
            'count': count,
        }
        for code, count in counts.items()
    ]
    error_rows = [
        {'code': code, 'count': count}
        for code, count in (report.get('error_codes') or {}).items()
    ]
    retries = report.get('retries') or {}
    escalations = report.get('escalations') or {}
    verification = report.get('verification') or {}
    lessons = report.get('lessons') or {}
    timings = report.get('timings') or {}
    return {
        'generated_at': report.get('generated_at', ''),
        'total_tasks': report.get('total_tasks', 0),
        'status_rows': status_rows,
        'error_rows': error_rows,
        'retries': {
            'tasks_with_retries': retries.get('tasks_with_retries', 0),
            'retry_events': retries.get('retry_events', 0),
            'max_attempts': retries.get('max_attempts', 0),
        },
        'escalations': {
            'total': escalations.get('total', 0),
            'resolved': escalations.get('resolved', 0),
            'awaiting': escalations.get('awaiting', 0),
        },
        'verification': {
            'checked': verification.get('checked', 0),
            'unchecked': verification.get('unchecked', 0),
        },
        'lessons': {
            'available': bool(lessons.get('available')),
            'count': (
                lessons['count']
                if lessons.get('count') is not None else 'неизвестно'
            ),
        },
        'timings': {
            'avg_dispatch_to_start_ms': _ms_label(
                timings.get('avg_dispatch_to_start_ms'),
            ),
            'avg_task_duration_ms': _ms_label(
                timings.get('avg_task_duration_ms'),
            ),
            'batch_duration_ms': _ms_label(
                timings.get('batch_duration_ms'),
            ),
        },
    }


@login_required
@require_POST
def batch_start_view(request, project_id, batch_id):
    """``POST /projects/<id>/conveyor/<batch_id>/start/`` — ручной запуск пакета."""
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    detail_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    try:
        conveyor_service.start_batch(batch, request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(detail_url)
    messages.success(request, 'Пакет запущен.')
    return redirect(detail_url)


@login_required
@require_POST
def batch_stop_view(request, project_id, batch_id):
    """``POST /projects/<id>/conveyor/<batch_id>/stop/`` — стоп-кран пакета.

    Идемпотентен: повтор на завершённом/отменённом пакете — no-op. ``draft``
    отменяется сразу (запусков нет); ``running``/``paused`` — ``stopping``,
    активные запуски отменяются, задачи ждущие/идущие → ``cancelled``.
    """
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    detail_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    try:
        conveyor_service.stop_batch(batch, request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(detail_url)
    messages.success(request, 'Пакет остановлен.')
    return redirect(detail_url)


@login_required
@require_POST
def batch_pause_view(request, project_id, batch_id):
    """``POST /projects/<id>/conveyor/<batch_id>/pause/`` — пауза пакета."""
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    detail_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    try:
        conveyor_service.pause_batch(batch, request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(detail_url)
    messages.success(request, 'Пакет поставлен на паузу.')
    return redirect(detail_url)


@login_required
@require_POST
def batch_resume_view(request, project_id, batch_id):
    """``POST /projects/<id>/conveyor/<batch_id>/resume/`` — резюм пакета."""
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    detail_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    try:
        conveyor_service.resume_batch(batch, request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(detail_url)
    messages.success(request, 'Пакет продолжен.')
    return redirect(detail_url)


@login_required
@require_POST
def batch_report_view(request, project_id, batch_id):
    """``POST /projects/<id>/conveyor/<batch_id>/report/`` — пересборка отчёта.

    Кнопка «Сформировать отчёт» доступна для не-``draft`` пакета; на ``draft``
    — flash-сообщение и redirect (без вызова сервиса).
    """
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    detail_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    if batch.status == AgentTaskBatch.BatchStatus.DRAFT:
        messages.error(
            request, 'Отчёт доступен только для запущенного пакета.',
        )
        return redirect(detail_url)
    try:
        conveyor_service.store_batch_report(batch, user=request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(detail_url)
    messages.success(request, 'Отчёт сформирован.')
    return redirect(detail_url)


@login_required
@require_POST
def task_start_view(request, project_id, batch_id, task_id):
    """``POST /projects/<id>/conveyor/<batch_id>/tasks/<task_id>/start/``.

    Ручной запуск задачи в режиме ``manual``: создаёт запуск графа
    существующим сервисом ``create_run`` и переводит задачу в ``running``.
    """
    project = _get_project_or_404(request.user, project_id)
    _require_manager(request.user, project)
    batch = _get_batch_or_404(project, batch_id)
    task = AgentTask.objects.filter(pk=task_id, batch=batch).first()
    if task is None:
        raise Http404('Задача не найдена.')
    detail_url = reverse('conveyor:batch_detail', args=[project.pk, batch.pk])
    try:
        conveyor_service.start_task(task, request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(detail_url)
    messages.success(request, f'Задача «{task.title}» запущена.')
    return redirect(detail_url)
