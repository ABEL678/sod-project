"""Сборка ведомости сверки (S-34, FR-15) по задаче/документу/проекту.

Части ведомости (обязательные; пустое состояние отражается явно):
1) исходные данные — проект/документ/версия/замечание/дата/автор/условия;
2) применённый инструмент — должность/скилл+версия/шаги/модель/провайдер/
   политика/корреляция/время;
3) результат — находки: машинный статус, цитата, реквизиты НТД, место,
   хэш, OCR, решения человека с комментарием/автором/временем и журналом;
4) список непроверенного — insufficient_data, ручная проверка, недостающие
   поля, отказы/решения человека, ошибки, необработанные замечания.

Сырой ответ LLM, тексты ошибок провайдера/шагов и секреты в ведомость не
попадают: используются только структурированные поля и коды причин.
Доступ — через ``institute.domain.access`` (S-19): чужие задача/документ/
проект → ``Http404``, пользователь без компании → ``PermissionDenied``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from django.http import Http404
from django.utils import timezone

from institute.domain import access
from institute.domain.coordinator_models import SkillRun, SkillRunStep
from institute.domain.decision_models import FindingDecision, FindingHumanDecision
from institute.domain.models import (
    CandidateStatus,
    Finding,
    ReviewTaskStatus,
    SkillStep,
)

from .common import (
    DECISIONS_EMPTY,
    NO_DATA,
    NO_ISSUE,
    REPORT_FORM_VERSION,
    REPORT_TITLE,
    SOURCE_LABELS,
    TOOL_LABELS,
    UNCHECKED_KIND_LABELS,
    flatten,
    fmt_date,
    fmt_dt,
    fmt_money,
    reason_label,
    text_or_no_data,
    user_label,
)

CANDIDATE_LABELS = dict(CandidateStatus.choices)

_TASK_RELATED = (
    'document', 'document__project', 'document__section',
    'version', 'version__uploaded_by',
    'issue', 'issue__author',
    'position', 'skill',
)
_TASK_ORDER = ('document__code', 'document_id', 'created_at', 'pk')

SCOPES = ('task', 'document', 'project')


@dataclass(frozen=True)
class UncheckedItem:
    """Позиция списка непроверенного (часть 4) с причиной."""

    kind: str
    subject: str
    reason: str
    missing_fields: tuple[str, ...] = ()
    task_id: int | None = None

    @property
    def kind_label(self) -> str:
        return UNCHECKED_KIND_LABELS.get(self.kind, self.kind)

    def to_dict(self) -> dict:
        return {
            'kind': self.kind,
            'kind_label': self.kind_label,
            'subject': self.subject,
            'reason': self.reason,
            'missing_fields': list(self.missing_fields),
            'task_id': self.task_id,
        }


@dataclass(frozen=True)
class TaskSection:
    """Одна задача ведомости: четыре части + шаги скилла/прогона."""

    task_id: int
    task_status: str
    task_status_label: str
    source: dict
    tool: dict
    skill_steps: tuple = ()
    run_steps: tuple = ()
    result: tuple = ()
    unchecked: tuple = ()

    @property
    def source_rows(self) -> tuple:
        return tuple((label, self.source.get(key, NO_DATA)) for key, label in SOURCE_LABELS)

    @property
    def tool_rows(self) -> tuple:
        return tuple((label, self.tool.get(key, NO_DATA)) for key, label in TOOL_LABELS)

    def to_dict(self) -> dict:
        return {
            'task_id': self.task_id,
            'task_status': self.task_status,
            'task_status_label': self.task_status_label,
            'source': dict(self.source),
            'tool': dict(self.tool),
            'skill_steps': [dict(step) for step in self.skill_steps],
            'run_steps': [dict(step) for step in self.run_steps],
            'result': [dict(item) for item in self.result],
            'unchecked': [item.to_dict() for item in self.unchecked],
        }


@dataclass(frozen=True)
class ReviewReport:
    """Ведомость сверки: область, автор/время формирования и задачи."""

    scope: str
    scope_id: int
    scope_title: str
    generated_at: datetime
    generated_by: str
    tasks: tuple = ()
    uncovered: tuple = ()
    summary: dict = field(default_factory=dict)
    form_version: str = REPORT_FORM_VERSION
    title: str = REPORT_TITLE

    @property
    def all_unchecked(self) -> tuple:
        items = [item for section in self.tasks for item in section.unchecked]
        return tuple(items) + tuple(self.uncovered)

    def to_dict(self) -> dict:
        return {
            'title': self.title,
            'form_version': self.form_version,
            'scope': self.scope,
            'scope_id': self.scope_id,
            'scope_title': self.scope_title,
            'generated_at': fmt_dt(self.generated_at),
            'generated_by': self.generated_by,
            'summary': dict(self.summary),
            'tasks': [section.to_dict() for section in self.tasks],
            'uncovered': [item.to_dict() for item in self.uncovered],
        }


# Часть 1: исходные данные --------------------
def _source(task) -> dict:
    doc = task.document
    project = doc.project
    ver = task.version
    issue = task.issue
    if issue is not None:
        category = issue.get_category_display() if issue.category else 'не указана'
        issue_text = (
            f'№{issue.pk} — {issue.description}'
            f' · статус: {issue.get_status_display()}'
            f' · категория: {category}'
            f' · блокирующее: {"да" if issue.is_blocking else "нет"}'
            f' · страница: {issue.page_number if issue.page_number else NO_DATA}'
        )
        issue_author = user_label(issue.author)
        issue_date = fmt_dt(issue.created_at)
        issue_due = fmt_date(issue.due_date)
        issue_answer = text_or_no_data(issue.answer_text)
    else:
        issue_text = NO_ISSUE
        issue_author = NO_DATA
        issue_date = NO_DATA
        issue_due = NO_DATA
        issue_answer = NO_DATA
    time_limit = (
        f'{task.time_limit_seconds} с' if task.time_limit_seconds else 'не задан'
    )
    conditions = (
        f'лимит стоимости: {fmt_money(task.cost_limit)}'
        f' · лимит времени: {time_limit}'
        f' · оценка стоимости: {fmt_money(task.estimated_cost)}'
        f' · оценка длительности: {task.estimated_duration_seconds} с'
        f' · попыток: {task.attempts} из {task.max_attempts}'
        f' · ручная проверка: {"да" if task.manual_review_required else "нет"}'
        f' · причина остановки: '
        f'{task.get_failure_reason_display() if task.failure_reason else "—"}'
    )
    return {
        'task': (
            f'№{task.pk} · статус: {task.get_status_display()}'
            f' · создана: {fmt_dt(task.created_at)}'
            f' · завершена: {fmt_dt(task.finished_at)}'
        ),
        'project': f'{project.code} — {project.name}',
        'document': f'{doc.code} — {doc.name} · {doc.get_doc_type_display()}',
        'version': (
            f'№{ver.version_number} · загружена: {fmt_dt(ver.uploaded_at)}'
            f' · автор: {user_label(ver.uploaded_by)}'
            f' · SHA-256: {text_or_no_data(ver.file_hash)}'
            f' · состав изменений: {text_or_no_data(ver.comment)}'
        ),
        'issue': issue_text,
        'issue_author': issue_author,
        'issue_date': issue_date,
        'issue_due': issue_due,
        'issue_answer': issue_answer,
        'conditions': conditions,
    }


# Часть 2: применённый инструмент --------------------
def _duration_text(start, finish) -> str:
    if start is None or finish is None:
        return NO_DATA
    return f'{max(0, int((finish - start).total_seconds()))} с'


def _tool(task, runs, run_steps) -> dict:
    position = task.position
    skill = task.skill
    if position is not None:
        position_text = (
            f'{position.code} — {position.title}'
            f' · отдел: {position.department}'
            f' · статус: {position.get_status_display()}'
        )
        model_route = (
            f'основная: {text_or_no_data(position.primary_model)}'
            f' · резервная: {text_or_no_data(position.fallback_model)}'
        )
        tools_text = ', '.join(str(item) for item in (position.tools or ())) or 'не выданы'
    else:
        position_text = NO_DATA
        model_route = NO_DATA
        tools_text = NO_DATA
    if skill is not None:
        skill_text = (
            f'{skill.code} v{skill.version} — {skill.title}'
            f' · статус: {skill.get_status_display()}'
            f' · владелец: {skill.owner}'
        )
        policy_abstention = flatten(skill.abstention_rules) or 'не задана'
        policy_citation = flatten(skill.citation_rules) or 'не задана'
    else:
        skill_text = NO_DATA
        policy_abstention = NO_DATA
        policy_citation = NO_DATA
    time_limit = (
        f'{task.time_limit_seconds} с' if task.time_limit_seconds else 'не задан'
    )
    limits = (
        f'лимит стоимости: {fmt_money(task.cost_limit)}'
        f' · лимит времени: {time_limit}'
    )
    run_parts = []
    for run in runs:
        part = (
            f'№{run.pk} · статус: {run.get_status_display()}'
            f' · корреляция: {run.correlation_id or NO_DATA}'
        )
        if run.started_at:
            part += f' · {fmt_dt(run.started_at)} — {fmt_dt(run.finished_at)}'
        if run.failure_reason:
            part += f' · причина: {run.failure_reason}'
        run_parts.append(part)
    correlation_text = (
        '; '.join(run.correlation_id for run in runs if run.correlation_id)
        or NO_DATA
    )
    models = sorted({step.model for step in run_steps if step.model})
    providers = sorted({step.provider for step in run_steps if step.provider})
    time_text = (
        f'задача: начата {fmt_dt(task.started_at)}'
        f' · завершена {fmt_dt(task.finished_at)}'
        f' · длительность: {_duration_text(task.started_at, task.finished_at)}'
    )
    return {
        'position': position_text,
        'skill': skill_text,
        'model_route': model_route,
        'tools': tools_text,
        'policy_abstention': policy_abstention,
        'policy_citation': policy_citation,
        'limits': limits,
        'runs': '; '.join(run_parts) or NO_DATA,
        'correlation': correlation_text,
        'model_actual': ', '.join(models) or NO_DATA,
        'provider': ', '.join(providers) or NO_DATA,
        'time': time_text,
    }


def _skill_step_views(steps) -> tuple:
    return tuple({
        'step_id': step.step_id,
        'order': step.order,
        'kind': step.get_kind_display(),
        'action': step.action or '—',
        'prompt_ref': step.prompt_ref or '—',
        'tools': ', '.join(str(item) for item in (step.tools or ())) or '—',
        'requires_citations': 'да' if step.requires_citations else 'нет',
    } for step in steps)


def _run_step_views(steps) -> tuple:
    views = []
    for step in steps:
        models = step.model or NO_DATA
        providers = step.provider or NO_DATA
        if step.action:
            action_display = step.action
        elif step.prompt_ref:
            action_display = f'промпт {step.prompt_ref}'
        else:
            action_display = '—'
        views.append({
            'run_id': step.run_id,
            'step_id': step.step_id,
            'kind': step.get_kind_display(),
            'action': step.action or '—',
            'prompt_ref': step.prompt_ref or '—',
            'action_display': action_display,
            'status': step.status,
            'status_label': step.get_status_display(),
            'model': models,
            'provider': providers,
            'started_at': fmt_dt(step.started_at),
            'finished_at': fmt_dt(step.finished_at),
            'time': (
                f'{fmt_dt(step.started_at)} — {fmt_dt(step.finished_at)}'
                if (step.started_at or step.finished_at) else NO_DATA
            ),
            'latency_ms': step.latency_ms,
            'prompt_tokens': step.prompt_tokens,
            'completion_tokens': step.completion_tokens,
            'cost_est': f'{step.cost_est:.4f}' if step.cost_est is not None else '',
            'correlation_id': step.correlation_id or '',
        })
    return tuple(views)


# Часть 3: результат (находки и человеческие решения) --------------------
def _decision_view(decision) -> dict:
    return {
        'decision': decision.decision,
        'decision_label': decision.get_decision_display(),
        'comment': decision.comment or '',
        'author': decision.author_name or user_label(decision.author),
        'author_role': decision.author_role or NO_DATA,
        'decided_at': fmt_dt(decision.decided_at),
    }


def _execution_fields(position, model, skill, step, correlation, *, instruction='') -> dict:
    return {
        'position': f'{position.code} — {position.title}' if position is not None else NO_DATA,
        'model': model or NO_DATA,
        'skill': f'{skill.code} v{skill.version}' if skill is not None else NO_DATA,
        'step': step.step_id if step is not None else NO_DATA,
        'instruction': instruction or NO_DATA,
        'correlation': correlation or NO_DATA,
    }


def _execution_text(fields: dict) -> str:
    parts = [
        f'должность: {fields["position"]}',
        f'модель: {fields["model"]}',
        f'скилл: {fields["skill"]}',
        f'шаг: {fields["step"]}',
    ]
    if fields['instruction'] != NO_DATA:
        parts.append(f'инструкция: {fields["instruction"]}')
    parts.append(f'корреляция: {fields["correlation"]}')
    return '; '.join(parts)


def _place(finding) -> str:
    parts = []
    if finding.page_number:
        parts.append(f'стр. {finding.page_number}')
    if finding.section:
        parts.append(f'раздел: {finding.section}')
    return ' · '.join(parts) or NO_DATA


def _finding_view(finding, decisions) -> dict:
    items = [_decision_view(decision) for decision in decisions]
    latest = dict(items[-1]) if items else None
    history_lines = []
    for item in items:
        line = (
            f'{item["decided_at"]} — {item["decision_label"]}'
            f' — {item["author"]} ({item["author_role"]})'
        )
        if item['comment']:
            line += f': {item["comment"]}'
        history_lines.append(line)
    collector = _execution_fields(
        finding.collector_position, finding.collector_model,
        finding.collector_skill, finding.collector_step,
        finding.collector_correlation_id,
    )
    verifier = _execution_fields(
        finding.verifier_position, finding.verifier_model,
        finding.verifier_skill, finding.verifier_step,
        finding.verifier_correlation_id,
        instruction=finding.verifier_instruction_ref,
    )
    conflicts = [str(item) for item in (finding.conflicts or ())]
    return {
        'finding_id': finding.pk,
        'candidate_status': finding.candidate_status,
        'candidate_label': finding.get_candidate_status_display(),
        'collector_status': finding.collector_status,
        'collector_label': CANDIDATE_LABELS.get(finding.collector_status, NO_DATA),
        'verifier_status': finding.verifier_status,
        'verifier_label': CANDIDATE_LABELS.get(finding.verifier_status, NO_DATA),
        'quote': finding.quote or NO_DATA,
        'norm_document': finding.norm_document or NO_DATA,
        'norm_clause': finding.norm_clause or NO_DATA,
        'norm_revision': finding.norm_revision or NO_DATA,
        'page_number': finding.page_number,
        'section': finding.section or '',
        'place': _place(finding),
        'fragment_hash': finding.fragment_hash or NO_DATA,
        'ocr_confidence': finding.ocr_confidence,
        'ocr_display': (
            f'{finding.ocr_confidence:.2f}'
            if finding.ocr_confidence is not None else NO_DATA
        ),
        'conflicts': conflicts,
        'conflicts_display': '; '.join(conflicts) or 'нет',
        'abstention_reason': finding.abstention_reason or '',
        'abstention_label': (
            reason_label(finding.abstention_reason)
            if finding.abstention_reason else '—'
        ),
        'created_at': fmt_dt(finding.created_at),
        'collector': collector,
        'collector_text': _execution_text(collector),
        'verifier': verifier,
        'verifier_text': _execution_text(verifier),
        'latest_decision': latest,
        'decisions': items,
        'decision_history': '\n'.join(history_lines) or DECISIONS_EMPTY,
    }


# Часть 4: список непроверенного --------------------
def _missing_finding_fields(finding) -> tuple:
    missing = []
    if not (finding.quote or '').strip():
        missing.append('цитата')
    if not (finding.norm_document or '').strip():
        missing.append('документ НТД')
    if not (finding.norm_clause or '').strip():
        missing.append('пункт НТД')
    if not (finding.norm_revision or '').strip():
        missing.append('редакция НТД')
    if finding.page_number is None and not (finding.section or '').strip():
        missing.append('страница/раздел')
    if not (finding.fragment_hash or '').strip():
        missing.append('хэш фрагмента')
    if finding.ocr_confidence is None:
        missing.append('уверенность OCR')
    if not (finding.collector_status or '').strip():
        missing.append('сигнал сборщика')
    if not (finding.verifier_status or '').strip():
        missing.append('сигнал верификатора')
    return tuple(missing)


def _unchecked_for_task(task, findings, views, runs) -> tuple:
    items = []
    for finding, view in zip(findings, views):
        subject = f'Находка #{finding.pk}'
        missing = _missing_finding_fields(finding)
        if finding.candidate_status == CandidateStatus.INSUFFICIENT_DATA:
            reason_text = (
                f'Недостаточно данных: {reason_label(finding.abstention_reason)}'
            )
            if missing:
                reason_text += ' · не заполнено: ' + ', '.join(missing)
            items.append(UncheckedItem(
                'insufficient_data', subject, reason_text, missing, task.pk,
            ))
        elif missing:
            items.append(UncheckedItem(
                'missing_fields', subject,
                'Не заполнены поля: ' + ', '.join(missing),
                missing, task.pk,
            ))
        latest = view['latest_decision']
        if latest is not None and latest['decision'] == FindingDecision.REJECTED:
            items.append(UncheckedItem(
                'human_rejected', subject,
                f'Человек отклонил результат: '
                f'{latest["comment"] or "комментарий не указан"}',
                (), task.pk,
            ))
        if latest is not None and latest['decision'] == FindingDecision.NEEDS_REWORK:
            items.append(UncheckedItem(
                'human_rework', subject,
                f'Направлено на доработку: '
                f'{latest["comment"] or "комментарий не указан"}',
                (), task.pk,
            ))
    if task.manual_review_required:
        reason_text = (
            task.get_failure_reason_display()
            if task.failure_reason else 'причина не указана'
        )
        items.append(UncheckedItem(
            'manual_review', f'Задача #{task.pk}',
            f'Требуется проверка человеком: {reason_text}', (), task.pk,
        ))
    if task.status in (ReviewTaskStatus.FAILED, ReviewTaskStatus.CANCELED):
        if task.failure_reason:
            reason_text = task.get_failure_reason_display()
        elif task.status == ReviewTaskStatus.CANCELED:
            reason_text = 'задача отменена'
        else:
            reason_text = 'причина не указана'
        items.append(UncheckedItem(
            'task_error', f'Задача #{task.pk}',
            f'Исполнение не завершено успешно: статус '
            f'«{task.get_status_display()}», причина: {reason_text}',
            (), task.pk,
        ))
    elif task.status in (ReviewTaskStatus.QUEUED, ReviewTaskStatus.RUNNING):
        items.append(UncheckedItem(
            'task_not_completed', f'Задача #{task.pk}',
            f'Задача не завершена: статус «{task.get_status_display()}» — '
            'результат не сформирован',
            (), task.pk,
        ))
    elif task.status == ReviewTaskStatus.DONE and not findings:
        items.append(UncheckedItem(
            'no_findings', f'Задача #{task.pk}',
            'Находок нет — замечание не обработано', (), task.pk,
        ))
    if task.issue_id is None:
        items.append(UncheckedItem(
            'missing_fields', f'Задача #{task.pk}',
            'Не указано замечание-источник (задача без замечания)',
            ('замечание-источник',), task.pk,
        ))
    for run in runs:
        if run.manual_review_required and not task.manual_review_required:
            items.append(UncheckedItem(
                'manual_review', f'Прогон #{run.pk}',
                f'Требуется проверка человеком: '
                f'{run.failure_reason or "причина не указана"}',
                (), task.pk,
            ))
    return tuple(items)


# Сборка --------------------
def _task_section(task, findings, decisions_by_finding, runs,
                  steps_by_run, skill_steps) -> TaskSection:
    views = [
        _finding_view(finding, decisions_by_finding.get(finding.pk, []))
        for finding in findings
    ]
    run_steps = [
        step for run in runs for step in steps_by_run.get(run.pk, [])
    ]
    return TaskSection(
        task_id=task.pk,
        task_status=task.status,
        task_status_label=task.get_status_display(),
        source=_source(task),
        tool=_tool(task, runs, run_steps),
        skill_steps=_skill_step_views(skill_steps),
        run_steps=_run_step_views(run_steps),
        result=tuple(views),
        unchecked=_unchecked_for_task(task, findings, views, runs),
    )


def _scope_payload(user, scope, review_task_id, document_id, project_id):
    """Отобрать задачи/документы области через предикаты доступа S-19."""
    if scope == 'task':
        if review_task_id is None:
            raise ValueError('Для ведомости по задаче укажите review_task_id.')
        task = access.get_visible_task(user, review_task_id)
        return (
            [task], [], task.pk,
            f'Задача сверки №{task.pk} · {task.document.code} — '
            f'{task.document.name}',
        )
    if scope == 'document':
        if document_id is None:
            raise ValueError('Для ведомости по документу укажите document_id.')
        doc = (
            access.accessible_documents(user)
            .prefetch_related('issues')
            .filter(pk=document_id)
            .first()
        )
        if doc is None:
            raise Http404('Документ не найден.')
        tasks = list(
            access.accessible_review_tasks(user)
            .select_related(*_TASK_RELATED)
            .filter(document_id=doc.pk)
            .order_by(*_TASK_ORDER)
        )
        return (
            tasks, [doc], doc.pk,
            f'Документ {doc.code} — {doc.name} · проект {doc.project.code}',
        )
    if project_id is None:
        raise ValueError('Для ведомости по проекту укажите project_id.')
    project = access.accessible_projects(user).filter(pk=project_id).first()
    if project is None:
        raise Http404('Проект не найден.')
    docs = list(
        access.accessible_documents(user)
        .prefetch_related('issues')
        .filter(project_id=project.pk)
        .order_by('code', 'pk')
    )
    tasks = list(
        access.accessible_review_tasks(user)
        .select_related(*_TASK_RELATED)
        .filter(document__project_id=project.pk)
        .order_by(*_TASK_ORDER)
    )
    return tasks, docs, project.pk, f'Проект {project.code} — {project.name}'


def _uncovered_issues(docs, tasks) -> tuple:
    """Замечания документов области, по которым нет ни одной задачи сверки."""
    covered = {task.issue_id for task in tasks if task.issue_id}
    items = []
    for doc in docs:
        for issue in sorted(doc.issues.all(), key=lambda item: item.pk):
            if issue.pk in covered:
                continue
            items.append(UncheckedItem(
                'unprocessed_issue',
                f'Замечание #{issue.pk} ({doc.code})',
                'Замечание не охвачено сверкой: задача сверки отсутствует '
                f'(статус замечания: {issue.get_status_display()})',
                ('задача сверки',),
            ))
    return tuple(items)


def build_review_report(review_task_id=None, user=None, scope='task', *,
                        document_id=None, project_id=None) -> ReviewReport:
    """Построить ведомость сверки из четырёх частей (S-34, FR-15).

    ``scope='task'`` — по задаче ``review_task_id``; ``scope='document'`` —
    по документу ``document_id`` (все его задачи и необработанные замечания);
    ``scope='project'`` — по проекту ``project_id``. Доступ проверяется
    предикатами ``institute.domain.access`` (S-19).
    """
    if scope not in SCOPES:
        raise ValueError(f'Неизвестная область ведомости: {scope!r}.')
    if scope != 'task' and review_task_id is not None:
        raise ValueError('review_task_id допустим только для scope="task".')
    access.ensure_panel_access(user)

    tasks, docs, scope_id, scope_title = _scope_payload(
        user, scope, review_task_id, document_id, project_id,
    )
    task_ids = [task.pk for task in tasks]

    findings = list(
        Finding.objects.filter(task_id__in=task_ids)
        .select_related(
            'issue', 'collector_position', 'collector_skill', 'collector_step',
            'verifier_position', 'verifier_skill', 'verifier_step',
        )
        .order_by('task_id', 'created_at', 'pk')
    )
    findings_by_task = defaultdict(list)
    for finding in findings:
        findings_by_task[finding.task_id].append(finding)

    decision_rows = list(
        FindingHumanDecision.objects.filter(finding__task_id__in=task_ids)
        .select_related('author')
        .order_by('decided_at', 'pk')
    )
    decisions_by_finding = defaultdict(list)
    for decision in decision_rows:
        decisions_by_finding[decision.finding_id].append(decision)

    runs = list(
        SkillRun.objects.filter(task_id__in=task_ids)
        .order_by('task_id', 'created_at', 'pk')
    )
    runs_by_task = defaultdict(list)
    for run in runs:
        runs_by_task[run.task_id].append(run)

    run_steps = list(
        SkillRunStep.objects.filter(run_id__in=[run.pk for run in runs])
        .order_by('run_id', 'order', 'pk')
    )
    steps_by_run = defaultdict(list)
    for step in run_steps:
        steps_by_run[step.run_id].append(step)

    skill_ids = {task.skill_id for task in tasks if task.skill_id}
    skill_steps_by_skill = defaultdict(list)
    for step in (
        SkillStep.objects.filter(skill_id__in=skill_ids)
        .order_by('skill_id', 'order', 'pk')
    ):
        skill_steps_by_skill[step.skill_id].append(step)

    sections = tuple(
        _task_section(
            task,
            findings_by_task.get(task.pk, []),
            decisions_by_finding,
            runs_by_task.get(task.pk, []),
            steps_by_run,
            skill_steps_by_skill.get(task.skill_id, []),
        )
        for task in tasks
    )
    uncovered = _uncovered_issues(docs, tasks) if docs else ()

    all_views = [view for section in sections for view in section.result]
    summary = {
        'tasks': len(sections),
        'findings': len(all_views),
        'confirmed': sum(
            1 for view in all_views
            if view['candidate_status'] == CandidateStatus.CONFIRMED
        ),
        'not_confirmed': sum(
            1 for view in all_views
            if view['candidate_status'] == CandidateStatus.NOT_CONFIRMED
        ),
        'insufficient_data': sum(
            1 for view in all_views
            if view['candidate_status'] == CandidateStatus.INSUFFICIENT_DATA
        ),
        'findings_with_decision': sum(
            1 for view in all_views if view['latest_decision'] is not None
        ),
        'decisions_total': len(decision_rows),
        'accepted': sum(
            1 for item in decision_rows if item.decision == FindingDecision.ACCEPTED
        ),
        'rejected': sum(
            1 for item in decision_rows if item.decision == FindingDecision.REJECTED
        ),
        'needs_rework': sum(
            1 for item in decision_rows if item.decision == FindingDecision.NEEDS_REWORK
        ),
        'unchecked': (
            sum(len(section.unchecked) for section in sections) + len(uncovered)
        ),
    }
    return ReviewReport(
        scope=scope,
        scope_id=scope_id,
        scope_title=scope_title,
        generated_at=timezone.now(),
        generated_by=user_label(user),
        tasks=sections,
        uncovered=uncovered,
        summary=summary,
    )
