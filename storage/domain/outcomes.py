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

# Финальные статусы рассмотрения — дословно по решению владельца от
# 16.12.2026 (формулировка зафиксирована в `_analysis/sod_presentation_abc.md`
# и в доменной документации `docs/ARCHITECTURE.md`):
#
#   «А — согласовано без замечаний (все замечания к документу сняты или
#   аннулированы); В — согласовано с замечаниями (речь о неблокирующих
#   замечаниях, которые не отмечены флагом "блокирующее"); С — не
#   согласовано/на доработку (имеются блокирующие замечания)».
STATUS_A = APPROVAL_OUTCOME_A
STATUS_B = APPROVAL_OUTCOME_B
STATUS_C = APPROVAL_OUTCOME_C

#: Промежуточные состояния комплектов/томов (то же решение владельца):
#: «на согласовании» и «аннулирован». У документов и листов свои
#: промежуточные состояния уже есть в кодовых статусных машинах
#: (``Document.state``, реестр листов) — вторых значений здесь не заводим.
STATUS_IN_REVIEW = 'in_review'
STATUS_ANNULLED = 'annulled'

#: Финальные статусы в порядке возрастания «плохости».
FINAL_STATUSES = (STATUS_A, STATUS_B, STATUS_C)

#: Ранг для агрегации: наихудший статус = максимум ранга.
STATUS_RANK = {STATUS_A: 1, STATUS_B: 2, STATUS_C: 3}

STATUS_LABELS = {
    STATUS_A: 'Согласовано без замечаний',
    STATUS_B: 'Согласовано с замечаниями',
    STATUS_C: 'Не согласовано (на доработку)',
    STATUS_IN_REVIEW: 'На согласовании',
    STATUS_ANNULLED: 'Аннулирован',
}


#: Переопределение итога — отдельный явный случай C → B (решение владельца
#: 21.12.2026: «переопределение оставить, но считать его отдельным явным
#: случаем с обязательным обоснованием и пометкой в карточке»).
OVERRIDE_FROM_STATUS = STATUS_C
OVERRIDE_TO_STATUS = STATUS_B

#: Текст отказа при попытке переопределения без обоснования — единая
#: формулировка для сервиса, API и формы.
OVERRIDE_JUSTIFICATION_REQUIRED = (
    "Обоснование переопределения обязательно: переопределение итога — "
    "отдельный явный случай C → B и без причины не применяется"
)


def outcome_override_active(document) -> bool:
    """Активно ли ручное переопределение итога (B вопреки блокирующим)."""
    return bool(getattr(document, 'outcome_override', False))


def outcome_override_in_effect(document) -> bool:
    """Действует ли переопределение **сейчас** (B-6, аудит 15.12.2026).

    Переопределение — «B вопреки блокирующим». Если открытых блокирующих
    замечаний у документа больше нет, пометка «переопределено» начала бы
    утверждать неактуальное (после снятия блокирующих итог и так A/B).
    Поэтому пометка живёт только пока есть открытые блокирующие; снятие
    флага в БД делает сервис (`sync_outcome_override`), а здесь — страховка
    для путей, идущих мимо сервисов (shell, admin, прямой ORM).
    """
    if not outcome_override_active(document):
        return False
    return open_blocking_issues_count(document) > 0


def outcome_override_info(document) -> dict | None:
    """Пометка «итог переопределён» для карточки и реестра.

    Возвращает ``None``, если переопределения нет или оно уже не действует
    (B-6: не показываем пометку, которая утверждает C → B там, где
    блокирующих замечаний не осталось; история остаётся в журнале
    ``ChangeSetEntry('result_override')``). Иначе — кто, когда,
    с какого статуса на какой и обоснование: этого достаточно, чтобы
    человек в карточке увидел явный признак, а не строчку в журнале.
    """
    if not outcome_override_in_effect(document):
        return None
    author = getattr(document, 'outcome_override_by', None)
    # B-1: автор берётся из живого FK, а если пользователь удалён — из
    # снимка имени, сделанного на момент переопределения.
    snapshot = (getattr(document, 'outcome_override_by_name', '') or '').strip()
    if author is not None:
        author_name = (
            getattr(author, 'get_full_name', lambda: '')() or author.username
        )
        author_retained = False
    elif snapshot:
        author_name = snapshot
        author_retained = True
    else:
        author_name = ''
        author_retained = False
    moment = getattr(document, 'outcome_override_at', None)
    return {
        'from_status': OVERRIDE_FROM_STATUS,
        'to_status': OVERRIDE_TO_STATUS,
        'from_label': STATUS_LABELS[OVERRIDE_FROM_STATUS],
        'to_label': STATUS_LABELS[OVERRIDE_TO_STATUS],
        'by': author_name,
        'by_label': author_name or 'не указан',
        'by_retained': author_retained,
        'at': moment,
        'justification': (getattr(document, 'outcome_override_text', '') or ''),
    }


def document_status(open_issues_count: int, blocking_issues_count: int) -> str:
    """Статус документа по формулировке владельца — единственная точка правила.

    Чистая функция без ORM: на вход — число открытых замечаний (замечание
    «снято», если статус DONE/CLOSED, и «аннулировано», если CANCELLED —
    такие в ``open_issues_count`` не попадают) и число открытых замечаний с
    флагом «блокирующее».

    - нет открытых замечаний (все сняты/аннулированы) → ``A``;
    - открыты только неблокирующие (без флага «блокирующее») → ``B``;
    - есть хотя бы одно открытое блокирующее → ``C``.
    """
    if open_issues_count <= 0:
        return STATUS_A
    if blocking_issues_count > 0:
        return STATUS_C
    return STATUS_B


def aggregate_status(statuses) -> str:
    """Наихудший статус комплекта / раздела / тома по набору статусов.

    Формулировка владельца: «если есть хотя бы один С — значит весь комплект
    С; если есть хотя бы один В, но нет С — весь комплект В; если все А — то
    А». Правило одно и то же для любого уровня (комплект → раздел → том),
    поэтому функция чистая и не знает про модели.

    Промежуточные состояния: аннулированные документы/комплекты в агрегат не
    входят (аннулирование снимает объект из рассмотрения); если финальных
    статусов не осталось, но есть «на согласовании» — агрегат
    ``in_review``; если вообще ничего, кроме аннулированного — ``annulled``.
    Пустой набор → ``''`` (статуса нет).
    """
    worst = None
    seen_in_review = False
    seen_annulled = False
    for status in statuses:
        if not status:
            continue
        if status == STATUS_ANNULLED:
            seen_annulled = True
            continue
        if status == STATUS_IN_REVIEW:
            seen_in_review = True
            continue
        if status not in STATUS_RANK:
            raise ValueError(f'Неизвестный статус рассмотрения: {status}')
        if worst is None or STATUS_RANK[status] > STATUS_RANK[worst]:
            worst = status
    if worst is not None:
        return worst
    if seen_in_review:
        return STATUS_IN_REVIEW
    if seen_annulled:
        return STATUS_ANNULLED
    return ''


def status_label(status: str) -> str:
    """Подпись статуса для UI (финальные и промежуточные — один словарь)."""
    return STATUS_LABELS.get(status, status)


def documents_status(documents) -> str:
    """Наихудший статус по набору документов (комплект, раздел, том).

    ``documents`` — queryset ``Document``; аннотации
    ``annotate_suitability`` добавляются здесь, если их ещё нет, чтобы не
    делать по два запроса на документ.
    """
    queryset = documents
    if queryset.query.annotations.get('open_issues_count') is None:
        queryset = annotate_suitability(queryset)
    return aggregate_status(
        approval_outcome(document) for document in queryset
    )


def section_status(section) -> str:
    """Статус раздела (тома) — наихудший статус входящих документов.

    Раздел — верхний уровень агрегации, предусмотренный решением владельца
    («Комплекты или разделы/тома получают статус по признаку наличия
    наихудшего статуса документа в этом комплекте/томе»). Отдельной модели
    тома в коде нет: том — это раздел проекта (``Section``).
    """
    return documents_status(section.documents.all())


def approval_outcome(document) -> str:
    """Итог согласования документа: 'A' / 'B' / 'C' (SPEC 2.0 ред. 3).

    Считается по тому же правилу, что :func:`document_status`: нет открытых
    замечаний — A, только неблокирующие — B, есть блокирующее — C.
    Единственное отличие — **явно оформленное переопределение ГИПа**
    (``outcome_override``, SPEC 2.0 ред. 3, п. 6): оно превращает C в B и
    остаётся осознанным исключением из правила, вопрос вынесен в записку
    ``_analysis/sod_presentation_abc.md`` §5. Annotations
    ``open_issues_count`` / ``blocking_issues_count`` используются, если
    queryset уже их посчитал (таблица документов), иначе — запросы.
    """
    open_count = getattr(document, 'open_issues_count', None)
    blocking_count = getattr(document, 'blocking_issues_count', None)
    if open_count is None:
        open_count = document.issues.filter(
            status__in=ACTIVE_ISSUE_STATUSES,
        ).count()
        blocking_count = None if not open_count else document.issues.filter(
            status__in=ACTIVE_ISSUE_STATUSES,
            is_blocking=True,
        ).count()
    elif open_count and blocking_count is None:
        blocking_count = document.issues.filter(
            status__in=ACTIVE_ISSUE_STATUSES,
            is_blocking=True,
        ).count()

    status = document_status(open_count, blocking_count or 0)
    if status == STATUS_C and outcome_override_active(document):
        return STATUS_B
    return status


def open_blocking_issues_count(document) -> int:
    """Открытые замечания с блокирующим флагом — число для плашки карточки.

    Набор «открытых» — тот же ``ACTIVE_ISSUE_STATUSES``, что у
    ``approval_outcome``; литерал статусов не дублируется. Аннотация
    ``blocking_issues_count`` (реестр документов) используется, если
    queryset уже её посчитал; иначе — один COUNT-запрос.
    """
    annotated = getattr(document, 'blocking_issues_count', None)
    if annotated is not None:
        return annotated
    return document.issues.filter(
        status__in=ACTIVE_ISSUE_STATUSES,
        is_blocking=True,
    ).count()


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
    """Подпись вердикта — только отсюда (Спека 5.0.1–5.0.3).

    Словарь вердиктов единый для всех этапов (правка по решению
    Координатора, приёмка 29.11.2026): A «Согласовано», B «Согласовано
    с замечаниями», C «Есть критические замечания», И «Прилагаемый».
    Слово «утверждено» в подписи вердикта не используется: оно остаётся
    только за результатом действия утверждения («Утвердить»).
    Для '' — прочерк, бейдж не рендерится (потребители проверяют код на '').
    """
    code = suitability_code(document)
    if code == '':
        return '—'
    if code == 'И':
        return 'Прилагаемый'
    if code == 'A':
        return 'Согласовано'
    if code == 'B':
        return 'Согласовано с замечаниями'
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

    В реестре документов оба признака уже посчитаны аннотациями
    ``has_approval_entry`` / ``has_active_issue`` (см.
    ``get_project_documents_queryset``) — тогда ORM-запросов нет.
    """
    has_approval_entry = getattr(document, 'has_approval_entry', None)
    has_active_issue = getattr(document, 'has_active_issue', None)
    if has_approval_entry is not None and has_active_issue is not None:
        return bool(has_approval_entry or has_active_issue)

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