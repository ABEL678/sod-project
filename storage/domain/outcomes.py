"""W7: единая вердиктная система A/B/C/И — исходы и отображение (Спека 3.1, 5.0).

Модуль не зависит от Django views/почты: только модели и ORM.
`issues/services.py` реэкспортирует для обратной совместимости.
"""

from django.db.models import Count, Q

from storage.domain.models import Document

# Единое множество открытых состояний замечаний (issues/services.py:21–25).
ACTIVE_ISSUE_STATUSES = ('NEW', 'IN_PROGRESS', 'REJECTED', 'DISCUSSION')

# Итоги согласования (issues/services.py:27–29).
APPROVAL_OUTCOME_A = 'A'
APPROVAL_OUTCOME_B = 'B'
APPROVAL_OUTCOME_C = 'C'


def outcome_override_active(document) -> bool:
    """Активно ли ручное переопределение итога (B вопреки блокирующим)."""
    return bool(getattr(document, 'outcome_override', False))


def approval_outcome(document) -> str:
    """Итог согласования документа: 'A' / 'B' / 'C' (SPEC 2.0 ред. 3).

    A — нет открытых замечаний; B — открыты только неблокирующие;
    C — есть открытое (ACTIVE_ISSUE_STATUSES) замечание с блокирующим
    флагом, в том числе в DISCUSSION (уточнение владельца 25.11.2026).
    Активное переопределение ГИПа превращает C в B. Annotations
    ``open_issues_count`` / ``blocking_issues_count`` используются, если
    queryset уже их посчитал (таблица документов), иначе — два запроса.
    """
    open_count = getattr(document, 'open_issues_count', None)
    blocking_count = getattr(document, 'blocking_issues_count', None)
    if open_count is not None:
        if not open_count:
            return APPROVAL_OUTCOME_A
        if blocking_count is None:
            blocking_count = document.issues.filter(
                status__in=ACTIVE_ISSUE_STATUSES,
                is_blocking=True,
            ).count()
    else:
        open_qs = document.issues.filter(status__in=ACTIVE_ISSUE_STATUSES)
        if not open_qs.exists():
            return APPROVAL_OUTCOME_A
        blocking_count = open_qs.filter(
            status__in=ACTIVE_ISSUE_STATUSES,
            is_blocking=True,
        ).count()

    if blocking_count > 0 and not outcome_override_active(document):
        return APPROVAL_OUTCOME_C
    return APPROVAL_OUTCOME_B


def _stage(document: Document) -> str:
    """Этап для подписей: 'wip_shared' или 'published' (Спека 5.0.2)."""
    if document.state in (Document.STATE_SHARED,):
        return 'wip_shared'
    return 'published'


def suitability_code(document: Document) -> str:
    """Сырой код пригодности — единственная точка вычисления (Спека 3.2, 5.0.1).

    1) is_attached → 'И'; 2) archived → 'A'; 3) не рассматривался → ''
    (сигнал — записи журнала одобрения/вердикта; при неоднозначности
    возвращается '' и вопрос остаётся Координатору); 4) иначе живой
    approval_outcome(document).
    """
    if getattr(document, 'is_attached', False):
        return 'И'
    if document.state == Document.STATE_ARCHIVED:
        return 'A'
    if not _was_considered(document):
        return ''
    return approval_outcome(document)


def suitability_display(document: Document) -> str:
    """Подпись и цвет — только отсюда (Спека 5.0.1–5.0.3).

    Вход: сырой код (suitability_code) + этап документа. Для '' —
    прочерк, бейдж не рендерится (потребители проверяют код на '').
    """
    code = suitability_code(document)
    stage = _stage(document)
    if code == '':
        return '—'
    if code == 'И':
        return 'И — прилагаемый'
    if code == 'A':
        return 'Утверждено' if stage == 'published' else 'Согласовано'
    if code == 'B':
        return 'Утверждено с замечаниями' if stage == 'published' else 'Согласовано с замечаниями'
    if code == 'C':
        return 'Есть критические замечания'
    return code


def _was_considered(document: Document) -> bool:
    """Сигнал «рассматривался ли» (Спека 3.2).

    ИСТИНА, если хотя бы одно:
    (а) запись журнала рассмотрения/одобрения по документу — только
        ``ChangeSetEntry.entry_type`` из ('approval', 'result_override');
        запись загрузки версии ('version_release') не считается;
    (б) существует Issue по документу со статусом != 'CANCELLED'.
    """
    from storage.domain.services import ChangeSetEntry
    if ChangeSetEntry.objects.filter(
        version__document=document,
        entry_type__in=('approval', 'result_override'),
    ).exists():
        return True

    from issues.models import Issue
    return Issue.objects.filter(
        document=document,
    ).exclude(status='CANCELLED').exists()


def annotate_suitability(queryset):
    """Живая аннотация реестра (Спека 5.2): счётчики открытых блокирующих/
    неблокирующих замечаний; код вычисляется в suitability_code().
    """
    return queryset.annotate(
        open_issues_count=Count(
            'issues',
            filter=Q(issues__status__in=ACTIVE_ISSUE_STATUSES),
        ),
        blocking_issues_count=Count(
            'issues',
            filter=Q(
                issues__status__in=ACTIVE_ISSUE_STATUSES,
                issues__is_blocking=True,
            ),
        ),
    )