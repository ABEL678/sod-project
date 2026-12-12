"""Группировка циклов по принятому этапу выпуска — §5.3 шаг 5 и §5.3.1 (пакет С5).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.3 шаг 5
(«СОД относит к этапу циклы, попадающие в рамку по пересечению дат; если
область задана — только циклы, у которых хотя бы один раздел входит в
``section_scope``»), §5.3.1 (правило **OR** для мультираздельного цикла и
приоритет ручного решения лида), §5.4 (жизненный цикл этапа: ``accepted`` /
``closed`` — новые циклы не привязываются, ``cancelled`` — отвязка в ``null``).

Модуль отдельный, а не часть ``waves.domain.services``: правило репозитория
«файл ≤ 800 строк», и это отдельная тема — связь контура циклов со спайном, а
не статусная машина цикла. Модуль доменный: ни вьюх, ни почты, ни схем — только
модели и один явный вход :func:`group_waves`.

**Что такое раздел цикла (В3, решение владельца 12.12.2026).** Раздел цикла —
это разделы документов в комплектах этого цикла, **независимо от статуса
комплекта**, включая ``draft``. Комплект в статусе ``draft`` уже описывает, что
цикл собирается предъявить, поэтому его разделы — факт планирования, а не
обещание. Коды разделов сравниваются после нормализации по тем же правилам, что
и область этапа (``spine_stage_scope.normalize_section_scope``: обрезка
пробелов), и без учёта регистра: ``"АР"`` и ``" ар "`` — один код.

**Автоматика не трогает чужое (В2).** Цикл с непустым
``release_stage_external_id`` автоматика не переотносит никогда — независимо от
того, кто его туда поставил (приём этапа или лид вручную). Признака
происхождения (``auto``/``manual``) в модели нет и не вводится: различать
источник — значит хранить вторую правду о том же факте.

**Ручное решение лида приоритетнее (В6, §5.3.1).** Параметр ``decision``
(:class:`LeadDecision`) позволяет интерфейсу ручного отнесения встать сверху
без переделки сервиса: лид относит конкретные циклы и снимает конкретные циклы.
Ручное отнесение заполняет **пустую** привязку и не отбирает цикл у другого
этапа (перевешивание личности этапа в v1 не поддержано — §5.4).

**Группировка выполняется только при приёме этапа (В4).** Отдельного
пересчёта вне приёма контракт не вводит: функция — чистая доменная операция с
явными параметрами (этап, рамка, область, решение лида), не завязанная на
транзакцию приёма. Следствие: цикл, созданный **после** приёма этапа, сам к
нему не привяжется — его относит лид вручную (``decision.attach``).

**Порядок захвата блокировок.** Пути записи волн уже установили порядок
«строка проекта → строки циклов»: ``waves.domain.services.create_wave`` берёт
``select_for_update()`` по строке ``Project`` (``_allocate_wave_number``) до
вставки цикла; смена статуса цикла (``start_cycle`` и далее) блокирует только
строку цикла и строку проекта не трогает; приём этапа
(``apply_release_stage``) блокирует строку проекта первой, затем запись этапа и
вехи. Группировка встаёт в этот же порядок: внутри своей транзакции она
**первой** берёт блокировку строки проекта и только потом обновляет строки
циклов — иначе приём этапа (проект уже заблокирован) и создание цикла
(проект → цикл) могли бы взяться за те же строки в разном порядке. Цикл
ожиданий при таком порядке невозможен: путь смены статуса берёт один ресурс
(строку цикла) и на проект не претендует. ``transaction.atomic()`` внутри —
вложенный, если функция вызвана из транзакции приёма (savepoint, блокировка
проекта повторно не берётся — она уже наша).
"""

import logging
from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from storage.domain.models import Project
from storage.domain.spine_models import SpineReleaseStage
from waves.domain.models import IncrementItem, Wave

logger = logging.getLogger(__name__)

# Статусы этапа берутся с модели записи этапа — второго словаря не заводим.
STATUS_CANCELLED = SpineReleaseStage.STATUS_CANCELLED
STATUS_ACCEPTED = SpineReleaseStage.STATUS_ACCEPTED
STATUS_CLOSED = SpineReleaseStage.STATUS_CLOSED

# §5.4: этап в этих статусах закрыт для новых циклов (привязанные остаются).
CLOSED_STAGE_STATUSES = frozenset({STATUS_ACCEPTED, STATUS_CLOSED})

# Код замечания успешного ответа приёма (§5.2.1, механизм уже есть).
# Владельцем предписано (В1): этап без плановых дат ничего не относит, но
# молчать об этом запрещено — ГИП считал бы группировку выполненной.
WARNING_FRAME_NOT_SET = 'release_stage_frame_missing'

def _empty_binding():
    """Условие «цикл ни к какому этапу не отнесён».

    Поле nullable, поэтому пустая строка трактуется так же, как ``NULL``:
    привязки нет. Свежий ``Q`` на каждый вызов — один объект условия не
    переиспользуется между запросами.
    """
    return Q(release_stage_external_id__isnull=True) | Q(
        release_stage_external_id=''
    )


@dataclass(frozen=True)
class LeadDecision:
    """Ручное решение лида по конкретным циклам (В5, В6, §5.3.1).

    ``attach`` — PK циклов, которые лид относит к этапу вручную: заполняется
    только **пустая** привязка (цикл другого этапа не отбирается). ``detach`` —
    PK циклов, которые лид снимает с этапа: цикл становится свободным и в этом
    же вызове автоматикой не переотносится.

    Пустое решение — штатный вызов автоматики при приёме этапа: интерфейс
    ручного отнесения использует тот же вход, ничего в сервисе не переделывая.
    """

    attach: tuple = ()
    detach: tuple = ()


@dataclass(frozen=True)
class WaveGroupingResult:
    """Итог группировки — диагностика для ответа приёма и журнала.

    ``grouped`` — PK циклов, отнесённых к этапу этим вызовом (автоматика плюс
    ручное отнесение); ``detached`` — PK освобождённых циклов (``cancelled``);
    ``skipped_assigned`` — сколько кандидатов пропущено, потому что цикл уже
    отнесён (к этому или другому этапу, В2); ``warnings`` — коды замечаний для
    ``details.warnings[]`` (§5.2.1); ``frame_applied`` — сработала ли рамка
    (``False`` у отмены, у закрытого этапа и у этапа без плановых дат).
    """

    grouped: tuple = ()
    detached: tuple = ()
    skipped_assigned: int = 0
    warnings: tuple = ()
    frame_applied: bool = False

    @property
    def grouped_count(self):
        return len(self.grouped)

    @property
    def detached_count(self):
        return len(self.detached)

    def warning_list(self):
        """Коды замечаний как список — для ``details.warnings[]`` (§5.2.1)."""
        return list(self.warnings)


def _code_key(code):
    """Ключ сравнения кодов разделов (В3).

    Те же правила, что в ``spine_stage_scope.normalize_section_scope`` (код
    обрезается по пробелам), плюс нечувствительность к регистру: «АР» и
    « ар » — один код. Регистр не значим потому, что код приходит из двух
    контуров (ГИП и СОД) и разошёлся бы в написании, не разойдясь в смысле.
    """
    return str(code or '').strip().casefold()


def _scope_keys(section_scope):
    """Ключи области этапа; ``None`` — этап по всем разделам (§5.2.1)."""
    if section_scope is None:
        return None
    return {_code_key(code) for code in section_scope}


def _wave_section_keys(wave_ids):
    """Разделы циклов: коды разделов документов в комплектах (В3).

    Статус комплекта не фильтруется сознательно: ``draft`` — тоже факт
    планирования. Комплект без позиций состава разделов не добавляет.
    """
    by_wave = defaultdict(set)
    rows = (
        IncrementItem.objects
        .filter(increment__wave_id__in=wave_ids)
        .values_list(
            'increment__wave_id',
            'document_version__document__section__code',
        )
    )
    for wave_id, code in rows:
        if code is None:
            continue
        by_wave[wave_id].add(_code_key(code))
    return by_wave


def _bind_waves(wave_ids, external_id):
    """Записать привязку пачкой; возвращает PK фактически изменённых строк.

    ``QuerySet.update()`` не проводит строки через ``Wave.save()``: статусная
    машина цикла не затрагивается (статус здесь не меняется), а ``updated_at``
    с ``auto_now`` при массовом обновлении не пересчитывается — поэтому момент
    ставится явно.
    """
    ids = sorted(set(wave_ids))
    if not ids:
        return ()
    Wave.objects.filter(pk__in=ids).update(
        release_stage_external_id=external_id,
        updated_at=timezone.now(),
    )
    return tuple(ids)


def _detach_waves(wave_ids):
    """Отвязка пачкой в ``null`` (§5.4): циклы не удаляются."""
    ids = sorted(set(wave_ids))
    if not ids:
        return ()
    Wave.objects.filter(pk__in=ids).update(
        release_stage_external_id=None,
        updated_at=timezone.now(),
    )
    return tuple(ids)


def _lock_project(project):
    """Блокировка строки проекта — первая в порядке «проект → циклы».

    См. докстроку модуля: порядок совпадает с ``create_wave`` (номер цикла
    выдаётся под блокировкой проекта) и с приёмом этапа. Вызывать только
    внутри ``transaction.atomic()``, иначе PostgreSQL снимет блокировку сразу.
    """
    Project.objects.select_for_update().only('pk').get(pk=project.pk)


def group_waves(
    *,
    project,
    external_id,
    status,
    planned_start_date=None,
    planned_end_date=None,
    section_scope=None,
    decision=None,
):
    """Отнести циклы проекта к этапу по §5.3 шаг 5 и вернуть итог.

    Параметры — явные (В5): ``project`` и ``external_id`` (этап), рамка
    ``planned_start_date..planned_end_date`` (§5.3 шаг 5), ``section_scope``
    (нормализованный список кодов либо ``None``) и ``decision``
    (:class:`LeadDecision`) — решение лида. Транзакция приёма этапа сюда не
    входит: сервис сам держит свою транзакцию и порядок блокировок, поэтому
    ручное отнесение вызывает его напрямую.

    Правила в порядке применения:

    1. ``cancelled`` (§5.4): циклы этого этапа отвязываются в ``null``, не
       удаляются. Циклы **других** этапов не трогаются — ручные решения не
       затираются, и в этом же вызове ничего не переотносится.
    2. ``accepted`` / ``closed`` (§5.4): новые циклы не привязываются,
       привязанные остаются как есть.
    3. Рамка не задана (нет одной из плановых дат, В1): ничего не относим,
       замечание :data:`WARNING_FRAME_NOT_SET` — в ответ приёма и в журнал.
       Даты обязательными не делаются: этап без дат — законный факт ГИП.
    4. Автоматика: пересечение дат **включительно** (касание границ —
       пересечение) и, если область задана, хотя бы один раздел цикла в
       области (правило OR, §5.3.1: мультираздельный цикл считается в каждый
       свой раздел). Уже отнесённые циклы пропускаются (В2).
    5. Ручное решение лида применяется поверх: ``detach`` снимает, ``attach``
       заполняет пустую привязку.
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise ValueError('group_waves: не указан проект')
    if not external_id:
        raise ValueError('group_waves: не указан external_id этапа')
    decision = decision or LeadDecision()

    with transaction.atomic():
        _lock_project(project)

        if status == STATUS_CANCELLED:
            return _cancel_stage(project, external_id, decision)

        if status in CLOSED_STAGE_STATUSES:
            logger.info(
                'группировка этапа %r проекта %s: статус %r — новые циклы '
                'не привязываются (§5.4)',
                external_id, project.code, status,
            )
            return WaveGroupingResult()

        if planned_start_date is None or planned_end_date is None:
            logger.warning(
                'группировка этапа %r проекта %s: рамка не задана — циклы '
                'не отнесены (§5.3 шаг 5, В1)',
                external_id, project.code,
            )
            return WaveGroupingResult(
                warnings=(WARNING_FRAME_NOT_SET,),
            )

        return _group_by_frame(
            project=project,
            external_id=external_id,
            planned_start_date=planned_start_date,
            planned_end_date=planned_end_date,
            section_scope=section_scope,
            decision=decision,
        )


def _cancel_stage(project, external_id, decision):
    """``cancelled``: отвязка циклов **этого** этапа в ``null`` (§5.4).

    Фильтр строго по ``external_id`` отменяемого этапа: циклы других этапов
    (в том числе отнесённые лидом вручную) остаются нетронутыми, а
    освобождённые циклы в этом же вызове ни к какому этапу не переотносится.
    ``decision.detach`` здесь ничего не добавляет: отменяются все циклы этапа,
    а снять с отменённого этапа уже нечего.
    """
    bound = Wave.objects.filter(
        project=project,
        release_stage_external_id=external_id,
    ).values_list('pk', flat=True)
    detached = _detach_waves(bound)
    logger.info(
        'группировка этапа %r проекта %s: этап отменён — отвязано циклов %s '
        '(циклы не удалены, другие этапы не тронуты; §5.4)',
        external_id, project.code, len(detached),
    )
    return WaveGroupingResult(detached=detached)


def _group_by_frame(
    *,
    project,
    external_id,
    planned_start_date,
    planned_end_date,
    section_scope,
    decision,
):
    """Автоматика по рамке плюс ручное решение лида (§5.3 шаг 5, §5.3.1)."""
    detach_ids = set(decision.detach)

    # Уже отнесённые циклы (§5.3 шаг 5): пустая привязка — единственный
    # кандидат автоматики. Признака происхождения нет (В2).
    candidates = list(
        Wave.objects
        .filter(project=project)
        .filter(_empty_binding())
        # Пересечение включительно: касание границ — тоже пересечение.
        .filter(
            start_date__lte=planned_end_date,
            end_date__gte=planned_start_date,
        )
        .exclude(pk__in=detach_ids)
        .values_list('pk', flat=True)
    )

    scope_keys = _scope_keys(section_scope)
    if scope_keys is None:
        selected = set(candidates)
    else:
        sections = _wave_section_keys(candidates)
        selected = {
            wave_id for wave_id in candidates
            if sections.get(wave_id, set()) & scope_keys
        }

    manual = _manual_attach(project, external_id, decision, detach_ids)
    skipped_assigned = _already_assigned_count(
        project, decision, detach_ids,
    )
    # Ручное снятие: снимается только цикл **этого** этапа — привязку другого
    # этапа лид через этот вход не трогает.
    detached = _detach_waves(
        Wave.objects
        .filter(project=project, pk__in=detach_ids)
        .filter(release_stage_external_id=external_id)
        .values_list('pk', flat=True)
    )

    grouped = _bind_waves(selected | set(manual), external_id)
    logger.info(
        'группировка этапа %r проекта %s: рамка %s..%s, область %s, '
        'кандидатов %s, отнесено %s (вручную %s), снято вручную %s, '
        'уже отнесено и пропущено %s',
        external_id, project.code, planned_start_date, planned_end_date,
        'все разделы' if scope_keys is None else sorted(scope_keys),
        len(candidates), len(grouped), len(manual), len(detached),
        skipped_assigned,
    )
    return WaveGroupingResult(
        grouped=grouped,
        detached=detached,
        skipped_assigned=skipped_assigned,
        frame_applied=True,
    )


def _manual_attach(project, external_id, decision, detach_ids):
    """Ручное отнесение лида: заполняет **пустую** привязку (В5, В6).

    Цикл другого этапа не отбирается: перевешивание решения запрещено
    принципом «ручное решение приоритетнее автоматики» — иначе одно ручное
    действие молча отменяло бы другое.
    """
    ids = [pk for pk in decision.attach if pk not in detach_ids]
    if not ids:
        return ()
    allowed = list(
        Wave.objects
        .filter(project=project, pk__in=ids)
        .filter(_empty_binding())
        .values_list('pk', flat=True)
    )
    logger.info(
        'группировка этапа %r проекта %s: ручное отнесение лида — циклов %s',
        external_id, project.code, len(allowed),
    )
    return tuple(allowed)


def _already_assigned_count(project, decision, detach_ids):
    """Сколько ручных кандидатов пропущено: цикл уже отнесён (В2)."""
    ids = [pk for pk in decision.attach if pk not in detach_ids]
    if not ids:
        return 0
    free = Wave.objects.filter(project=project, pk__in=ids).filter(
        _empty_binding(),
    ).count()
    return len(ids) - free


__all__ = [
    'CLOSED_STAGE_STATUSES',
    'STATUS_ACCEPTED',
    'STATUS_CANCELLED',
    'STATUS_CLOSED',
    'WARNING_FRAME_NOT_SET',
    'LeadDecision',
    'WaveGroupingResult',
    'group_waves',
]
