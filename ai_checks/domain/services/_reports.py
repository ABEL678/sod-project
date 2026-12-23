"""Отчёты ГИПа по замечаниям проекта: агрегаты и резюме LLM (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.utils import timezone

from ai_checks.domain.models import GeneratedReport, LLMCallLog
from ai_checks.domain.rag_numbers import (
    render_facts_block,
    unverified_numbers_answer,
    verify_numeric_claims,
)

from ._common import logger
from ._rag_facts import _alpha_index

GIP_REPORT_PROMPT_VERSION = 'gip-report@4'
GIP_REPORT_FACTS_HEADER = 'Отчёт ГИПа: структурированные факты'


# Группировка статусов замечаний (Issue) для отчёта ГИПу.
ISSUE_STATUS_GROUPS = {
    'NEW': 'open',
    'REJECTED': 'open',
    'IN_PROGRESS': 'progress',
    'DISCUSSION': 'progress',
    'DONE': 'review',
    'CLOSED': 'closed',
    'CANCELLED': 'closed',
}
ISSUE_GROUP_ORDER = ('open', 'progress', 'review', 'closed')
ISSUE_GROUP_LABELS = {
    'open': 'Открыто',
    'progress': 'В работе',
    'review': 'На проверке',
    'closed': 'Закрыто',
}
ISSUE_STATUS_LABELS = {
    'NEW': 'Новое',
    'IN_PROGRESS': 'Принято в работу',
    'REJECTED': 'Не принято',
    'DISCUSSION': 'К обсуждению',
    'DONE': 'Выполнено',
    'CLOSED': 'Закрыто',
    'CANCELLED': 'Аннулировано',
}
LLM_ERROR_SUMMARY = 'Резюме недоступно (ошибка LLM)'


def _issue_group(status: str) -> str:
    return ISSUE_STATUS_GROUPS.get(status, 'open')


def _user_label(user) -> str:
    if user is None:
        return 'Без ответственного'
    return user.get_full_name() or user.username


def _report_issues(project, period_start, period_end) -> list:
    """Замечания проекта (Issue) за период — основа отчёта ГИПу."""
    from issues.models import Issue

    return list(
        Issue.objects
        .filter(
            document__project=project,
            document__is_deleted=False,
            created_at__date__gte=period_start,
            created_at__date__lte=period_end,
        )
        .select_related('document', 'assignee')
        .order_by('created_at', 'pk')
    )


def _gip_report_context(project, period_start, period_end, aggregates) -> str:
    """Контекст отчёта — типизированные факты (S-23), не свободный текст."""
    return render_facts_block(
        GIP_REPORT_FACTS_HEADER,
        _report_facts(project, period_start, period_end, aggregates),
    )


def _report_facts(project, period_start, period_end, aggregates) -> list[dict]:
    """Типизированные факты отчёта: те же детерминированные агрегаты.

    Значения (value) — ровно то, что раньше шло в текст промпта; теперь
    каждое число — value факта с id/источником, и резюме модели сверяется
    с этими фактами (rag_numbers.verify_numeric_claims).
    """
    facts: list[dict] = []

    def fact(fid, label, value, unit='', source='generate_gip_report',
             kind='count'):
        facts.append({
            'id': fid, 'label': label, 'value': value, 'unit': unit,
            'source': source, 'kind': kind,
        })

    fact('report.project', 'Проект',
         f'{project.name} ({project.code})', '', 'storage.Project', 'text')
    fact('report.period', 'Период отчёта',
         f'{period_start.isoformat()} — {period_end.isoformat()}',
         '', 'generate_gip_report', 'text')
    fact('report.total_issues', 'Всего замечаний',
         aggregates['total_issues'], 'замечаний')
    fact('report.overdue_count', 'Просрочено замечаний',
         aggregates['overdue_count'], 'замечаний')
    for group in ISSUE_GROUP_ORDER:
        fact(
            f'report.status.{group}',
            f'Замечаний в группе «{ISSUE_GROUP_LABELS[group]}»',
            aggregates['by_status'].get(group, 0),
            'замечаний',
        )
    for position, (name, count) in enumerate(
        list(aggregates['by_assignee'].items())[:15],
    ):
        fact(
            f'report.assignee.{_alpha_index(position)}',
            f'Замечаний у ответственного {name}',
            count, 'замечаний', 'Issue',
        )
    for position, issue in enumerate(aggregates['top_issues']):
        parts = [issue['document'], issue['status']]
        if issue.get('due_date'):
            parts.append(f'срок {issue["due_date"]}')
        fact(
            f'report.issue.{_alpha_index(position)}',
            'Основная проблема',
            '; '.join(parts) + f': {issue["message"][:200]}',
            '', 'Issue', 'text',
        )
    return facts


@dataclass(frozen=True)
class GipReportResult:
    """Результат ``generate_gip_report``: сохранённый отчёт + транзиентное резюме.

    ``summary_text`` — текст резюме модели ТЕКУЩЕГО вызова (только в
    памяти, в БД/логи не пишется, FR-9). Пустая строка, если резюме не
    сформировано (ошибка провайдера или останов по лимиту): причина —
    в статусе ``report.llm_call``.
    """

    report: GeneratedReport
    summary_text: str = ''
    # S-23 (FR-11): вердикт детерминированной сверки чисел резюме
    # (policy/ok/status/checked/claims/violations) — в БД не хранится.
    number_check: dict | None = None


def generate_gip_report(
    project,
    period_start,
    period_end,
    user,
    llm_provider=None,
    model: str | None = None,
) -> GipReportResult:
    """Сводка ЗАМЕЧАНИЙ проекта для ГИПа за период (Issue, не находки ИИ).

    payload: {total_issues, by_status (open/progress/review/closed),
    overdue_count, by_assignee, by_document, top_issues} — только
    детерминированные агрегаты. Вызов LLM ведёт журнал LLMCallLog
    (учёт/лимиты, llm_call), но текст его резюме не хранится (FR-9):
    ключей summary/llm_summary в payload нет. Резюме возвращается
    вызывающему как транзиентный ``summary_text`` текущего запроса
    (вариант A S-03): при успешном вызове — текст модели, при
    сбое/останове — пустая строка (причина — в llm_call).
    """
    if period_start > period_end:
        raise ValueError('Начало периода позже конца')

    issues = _report_issues(project, period_start, period_end)
    today = timezone.localdate()

    by_status = {group: 0 for group in ISSUE_GROUP_ORDER}
    by_assignee: dict[str, int] = {}
    by_document: dict[str, int] = {}
    overdue_count = 0
    prioritized = []
    for issue in issues:
        group = _issue_group(issue.status)
        by_status[group] += 1
        assignee_label = _user_label(issue.assignee)
        by_assignee[assignee_label] = by_assignee.get(assignee_label, 0) + 1
        document_code = issue.document.code or issue.document.name
        by_document[document_code] = by_document.get(document_code, 0) + 1
        is_overdue = bool(
            issue.due_date
            and issue.due_date < today
            and issue.status not in ('CLOSED', 'CANCELLED')
        )
        if is_overdue:
            overdue_count += 1
        prioritized.append((
            0 if is_overdue else 1,
            ISSUE_GROUP_ORDER.index(group),
            issue.due_date or today.replace(year=today.year + 100),
            issue.pk,
            issue,
        ))
    prioritized.sort(key=lambda item: item[:4])

    top_issues = []
    # Блок 6: топ-10 ключевых проблем в отчёте (было 7).
    for _overdue, _group, _due, _pk, issue in prioritized[:10]:
        top_issues.append({
            'message': issue.description,
            'document': issue.document.code or issue.document.name,
            'status': ISSUE_STATUS_LABELS.get(
                issue.status, issue.status,
            ),
            'due_date': (
                issue.due_date.isoformat() if issue.due_date else ''
            ),
            'assignee': _user_label(issue.assignee),
            'page': issue.page_number,
        })

    aggregates = {
        'total_issues': len(issues),
        'by_status': by_status,
        'overdue_count': overdue_count,
        'by_assignee': by_assignee,
        'by_document': by_document,
        'top_issues': top_issues,
    }

    from ai_checks.domain import llm_journal

    company_id = project.company_id
    # S-33: production-путь (llm_provider не передан) идёт через routed-слой —
    # РФ-only, класс данных проекта, реестр моделей и настроенный провайдер.
    # Явный llm_provider — DI-шов тестов/команд.
    route = None
    route_denied = None
    if llm_provider is None:
        from institute.domain.llm_routing import RouteDenied
        from institute.domain.services.llm_routing_gate import (
            route_for_plain_call,
        )

        try:
            route = route_for_plain_call(
                purpose='report_generation',
                primary_model=model or '',
                company_id=company_id,
                project=project,
            )
        except RouteDenied as exc:
            route_denied = exc

    report_facts = _report_facts(project, period_start, period_end, aggregates)
    context_text = render_facts_block(GIP_REPORT_FACTS_HEADER, report_facts)
    messages = [
        {
            'role': 'system',
            'content': (
                'Ты — помощник ГИПа. Составь краткое деловое резюме для '
                'ГИПа по замечаниям проекта за период, используя только '
                'переданные типизированные факты (JSON: id, label, value, '
                'unit, source). Начни со строк: «Всего замечаний: X '
                '[report.total_issues]. Просрочено: Y '
                '[report.overdue_count]. В работе: Z '
                '[report.status.progress].» — числа X, Y, Z бери ТОЛЬКО '
                'из value фактов report.total_issues, '
                'report.overdue_count и report.status.progress. Для '
                'КАЖДОГО числа указывай id факта в квадратных скобках '
                'сразу после числа; число без [id], с несуществующим id '
                'или с id другого факта считается неподтверждённым. '
                'Перечисли основные проблемы по фактам report.issue.* без '
                'чисел из свободного текста. Не складывай, не вычитай и '
                'не пересчитывай числа: любое число резюме должно быть '
                'value факта со ссылкой на его id. Без выдумок.'
            ),
        },
        {'role': 'user', 'content': context_text},
    ]
    # S-01/S-02: единый конвейер guard → вызов → журнал → лимиты; один
    # correlation_id на операцию «отчёт ГИПу».
    llm_call = None
    response = None
    limit_violation = None
    error = None
    if route_denied is not None:
        # S-33: провайдер не вызывается, LLMCallLog не пишется; отчёт с
        # детерминированными агрегатами сохраняется, резюме — отказ/manual.
        logger.warning(
            'Отчёт ГИПа: резюме LLM остановлено маршрутом (%s): %s',
            route_denied.code, ', '.join(route_denied.reasons),
        )
    else:
        get_provider = None
        if route is not None:
            from ai_checks.adapters.llm_http import get_llm_provider

            get_provider = get_llm_provider
        llm_call, response, limit_violation, error = (
            llm_journal.complete_routed(
                get_provider,
                messages,
                route=route,
                provider=llm_provider,
                purpose=LLMCallLog.Purpose.GIP_REPORT,
                prompt_version=GIP_REPORT_PROMPT_VERSION,
                model_arg=model,
                user=user,
                company_id=company_id,
                company=project.company,
            )
        )
        if limit_violation is not None:
            logger.warning(
                'Отчёт ГИПа остановлен лимитом (%s)', limit_violation.code,
            )

    # S-03/FR-9: сырой текст резюме модели в payload не сохраняется —
    # только детерминированные агрегаты; метаданные вызова — в llm_call.
    payload = dict(aggregates)
    report = GeneratedReport.objects.create(
        project=project,
        period=f'{period_start.isoformat()}..{period_end.isoformat()}',
        payload=payload,
        llm_call=llm_call,
        created_by=user,
    )
    # Вариант A S-03: резюме текущего запроса отдаём вызывающему в памяти,
    # но только при успешном вызове — при ошибке/останове по лимиту
    # результат потребителю не отдаётся (см. complete_and_log).
    summary_text = ''
    number_check = None
    if route_denied is not None:
        summary_text = (
            'Формирование ИИ-резюме остановлено: маршрут LLM не разрешён '
            f'({route_denied.code}); требуется ручная проверка.'
        )
    elif (
        llm_call is not None
        and llm_call.status == LLMCallLog.Status.OK
        and limit_violation is None
        and error is None
        and response is not None
    ):
        summary_text = (getattr(response, 'text', '') or '').strip()
        # S-23 (FR-11): числа резюме модели сверяются с типизированными
        # фактами отчёта; неподтверждённое резюме не отдаётся как
        # подтверждённое — явное предупреждение + запись в лог.
        number_check = verify_numeric_claims(summary_text, facts=report_facts)
        if not number_check['ok']:
            logger.warning(
                'Резюме отчёта ГИПа не подтверждено: '
                'неподтверждённых чисел — %d',
                len(number_check['violations']),
            )
            summary_text = unverified_numbers_answer(
                number_check['violations'],
            )
    return GipReportResult(
        report=report, summary_text=summary_text,
        number_check=number_check,
    )


def _report_period(report) -> tuple:
    start_text, end_text = report.period.split('..')
    from datetime import date as _date

    return _date.fromisoformat(start_text), _date.fromisoformat(end_text)


def _report_rows(report) -> list[list[str]]:
    """Полный список замечаний: №, документ, лист, статус, срок,
    ответственный, текст (блок 6: приложение отчёта)."""
    period_start, period_end = _report_period(report)
    rows = []
    for index, issue in enumerate(
        _report_issues(report.project, period_start, period_end), start=1,
    ):
        rows.append([
            str(index),
            issue.document.code or issue.document.name,
            str(issue.page_number) if issue.page_number else '—',
            ISSUE_STATUS_LABELS.get(issue.status, issue.status),
            issue.due_date.strftime('%d.%m.%Y') if issue.due_date else '—',
            _user_label(issue.assignee),
            issue.description,
        ])
    return rows


def _report_document_breakdown(report) -> list[dict]:
    """Разбивка замечаний по документам со статусами (блок 6).

    [{document, total, statuses}] — statuses в виде «Открыто: 2, В работе: 1».
    """
    period_start, period_end = _report_period(report)
    breakdown: dict[str, dict[str, int]] = {}
    order: list[str] = []
    for issue in _report_issues(report.project, period_start, period_end):
        code = issue.document.code or issue.document.name
        if code not in breakdown:
            breakdown[code] = {}
            order.append(code)
        status = ISSUE_STATUS_LABELS.get(issue.status, issue.status)
        breakdown[code][status] = breakdown[code].get(status, 0) + 1
    return [
        {
            'document': code,
            'total': sum(breakdown[code].values()),
            'statuses': ', '.join(
                f'{name}: {count}'
                for name, count in breakdown[code].items()
            ),
        }
        for code in order
    ]


def _report_title(report) -> str:
    period_start, period_end = _report_period(report)
    return (
        f'Отчет ГИПа по проекту {report.project.name} '
        f'({report.project.code}) за период '
        f'{period_start.strftime("%d.%m.%Y")} — '
        f'{period_end.strftime("%d.%m.%Y")}'
    )


def _report_conclusions(report) -> list[str]:
    """Выводы для экспорта (треб. 12): короткие тезисы из агрегатов.

    Детерминированные (без LLM) — чтобы PDF/Word не зависели от сбоев
    синтеза; сырой текст резюме LLM в отчёте не хранится и не печатается
    (FR-9), поэтому экспорт опирается только на агрегаты.
    """
    payload = report.payload or {}
    conclusions: list[str] = []
    total = payload.get('total_issues', 0)
    by_status = payload.get('by_status', {})
    if not total:
        conclusions.append(
            'За период замечания не регистрировались — внимание к '
            'документам проекта не требуется.'
        )
        return conclusions
    conclusions.append(f'За период зарегистрировано замечаний: {total}.')
    overdue = payload.get('overdue_count', 0)
    if overdue:
        conclusions.append(
            f'Просрочено {overdue} замечаний — требуется контроль сроков.'
        )
    else:
        conclusions.append('Просроченных замечаний нет.')
    progress = by_status.get('progress', 0) + by_status.get('open', 0)
    if progress:
        conclusions.append(
            f'Незавершённые замечания: {progress} '
            '(открытые и в работе).'
        )
    if payload.get('by_assignee'):
        top_name, top_count = max(
            payload['by_assignee'].items(), key=lambda kv: kv[1],
        )
        conclusions.append(
            f'Больше всего замечаний у исполнителя {top_name}: {top_count}.'
        )
    if payload.get('top_issues'):
        conclusions.append(
            'Наиболее значимые замечания перечислены в таблице выше.'
        )
    return conclusions
