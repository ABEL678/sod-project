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

**Ручное ``attach`` областью не сужается — и счётчик пропусков это учитывает
(С5-2, дополнение MINOR).** Ручной ``attach`` — явный перечень лида, а не
кандидат автоматики, поэтому область этапа его не отсекает: решение лида
приоритетнее области (§5.3.1), и поведение от этой правки не меняется. Но
диагностика обязана быть честной: циклы ручного ``attach``, у которых
привязка уже занята и которые при этом **вне области** этапа (разделы есть и
ни один не входит в ``section_scope``), — не «пропущенные кандидаты», а
циклы вне области. Они считаются отдельным счётчиком
:attr:`WaveGroupingResult.manual_out_of_scope` и в ``skipped_assigned`` не
входят; правило «доказательства нет» то же, что у ``out_of_scope_waves``
(§5.8.1 п. 8): цикл без разделов «вне области» не считается.

**Смена границ после группировки (§5.4).** Приём с изменёнными плановыми
датами уже сгруппированные циклы **не** переотносит (§5.4, строка «Смена
границ (даты)»), но и молчать об этом нельзя: иначе ГИП увидит новые границы и
посчитает, что циклы отнесены по ним. Прежние даты записи этапа приходят
параметром ``previous_frame`` (снимаются до перезаписи записи) и при
фактическом изменении дают замечание :data:`WARNING_FRAME_CHANGED` в
:attr:`WaveGroupingResult.warnings` и запись в журнал.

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

# §5.4, строка «Смена границ (даты)»: рамка изменена после группировки.
# Переотнесения нет — и ровно поэтому расхождение обязано быть видимым.
WARNING_FRAME_CHANGED = 'release_stage_frame_changed'

# Ручное решение лида при отменённом этапе не применяется (§5.4) и не
# теряется молча (m-5 аудита С5): код замечания вместо тишины.
WARNING_DECISION_IGNORED = 'release_stage_decision_ignored'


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

    ``grouped`` — PK циклов, к которым этим вызовом применена привязка
    (автоматика плюс ручное отнесение); ``detached`` — PK освобождённых циклов
    (``cancelled``); ``skipped_assigned`` — сколько кандидатов пропущено,
    потому что цикл уже отнесён (к этому или другому этапу, В2): циклы рамки с
    непустой привязкой (при заданной области — только те, чьи разделы в неё
    входят, С5-2) плюс ручные ``attach``, не заполнившиеся из-за занятой
    привязки и **входящие** в область (без двойного счёта);
    ``manual_out_of_scope`` — ручные ``attach`` с занятой привязкой, которые
    при этом **вне** области этапа (разделы есть и ни один не входит в
    ``section_scope``): это не пропуск кандидата, а цикл вне области, и в
    ``skipped_assigned`` он не входит (учёт «вне области», §5.8.1 п. 8);
    ``warnings`` — коды замечаний для ``details.warnings[]`` (§5.2.1);
    ``frame_applied`` — сработала ли рамка (``False`` у отмены, у закрытого
    этапа и у этапа без плановых дат).
    """

    grouped: tuple = ()
    detached: tuple = ()
    skipped_assigned: int = 0
    manual_out_of_scope: int = 0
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


def section_code_key(code):
    """Публичное имя нормализации кодов разделов (В3) — для К3 (§5.8).

    Одна функция на оба контура: отнесение цикла к этапу (этот модуль) и
    отчёт о покрытии К3 (``waves.domain.k3_sets``). Второй копии правила не
    заводится — требование i-1 аудита пакета С5 и записи
    ``docs/MASTER_SPEC_4.0.md`` (пакеты С6/С13): иначе «АР» и « ар » совпали бы
    при отнесении и разошлись в покрытии, и раздел с отнесённым циклом попал
    бы в ``uncovered_sections`` (§5.8.1 правило 4).
    """
    return _code_key(code)


def no_stage_binding():
    """Публичное имя условия «цикл ни к какому этапу не отнесён».

    Нужно снимку К3 для счётчика ``unassigned_increments`` (§5.6: считаются
    комплекты, чей цикл не отнесён ни к одному этапу **по проекту**). Условие
    то же, что использует группировка: пустая строка трактуется как ``NULL``.
    """
    return _empty_binding()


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
    """Записать привязку пачкой; вернуть PK циклов, к которым она применена.

    Возвращаются **запрошенные** PK, а не результат сверки с ``rowcount``:
    цикл мог быть удалён конкурентной транзакцией (удаление волны блокировку
    проекта не берёт), и фактически изменённых строк тогда меньше. Число из
    ``update()`` уходит в журнал как диагностика: построчная сверка ради
    точного перечня стоила бы отдельного запроса, а привязка здесь пакетная.

    ``QuerySet.update()`` не проводит строки через ``Wave.save()``: статусная
    машина цикла не затрагивается (статус здесь не меняется), а ``updated_at``
    с ``auto_now`` при массовом обновлении не пересчитывается — поэтому момент
    ставится явно.
    """
    ids = sorted(set(wave_ids))
    if not ids:
        return ()
    updated = Wave.objects.filter(pk__in=ids).update(
        release_stage_external_id=external_id,
        updated_at=timezone.now(),
    )
    if updated != len(ids):
        logger.warning(
            'группировка этапа %r: привязка применена к %s строкам из %s '
            'запрошенных (циклы удалены параллельно?)',
            external_id, updated, len(ids),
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
    previous_frame=None,
):
    """Отнести циклы проекта к этапу по §5.3 шаг 5 и вернуть итог.

    Параметры — явные (В5): ``project`` и ``external_id`` (этап), рамка
    ``planned_start_date..planned_end_date`` (§5.3 шаг 5), ``section_scope``
    (нормализованный список кодов либо ``None``), ``decision``
    (:class:`LeadDecision`) — решение лида и ``previous_frame`` — прежние
    плановые даты записи этапа ``(start, end)``, снятые до её перезаписи
    (``None`` — этап принимается впервые; §5.4 «Смена границ»). Транзакция
    приёма этапа сюда не входит: сервис сам держит свою транзакцию и порядок
    блокировок, поэтому ручное отнесение вызывает его напрямую.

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

    Во всех ветках, кроме отмены, при изменённой рамке и уже отнесённых циклах
    добавляется :data:`WARNING_FRAME_CHANGED`: циклы при этом не
    переотносится (§5.4), но расхождение видно ГИПу.
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise ValueError('group_waves: не указан проект')
    if not external_id:
        raise ValueError('group_waves: не указан external_id этапа')
    decision = decision or LeadDecision()

    with transaction.atomic():
        _lock_project(project)

        # Отмена отвязывает циклы — предупреждать «рамка изменена после
        # группировки» не о чем: сгруппированного после вызова не остаётся.
        if status == STATUS_CANCELLED:
            return _cancel_stage(project, external_id, decision)

        frame_warnings = _frame_change_warnings(
            project, external_id, previous_frame,
            planned_start_date, planned_end_date,
        )
        if status in CLOSED_STAGE_STATUSES:
            logger.info(
                'группировка этапа %r проекта %s: статус %r — новые циклы '
                'не привязываются (§5.4)',
                external_id, project.code, status,
            )
            return WaveGroupingResult(warnings=frame_warnings)

        if planned_start_date is None or planned_end_date is None:
            logger.warning(
                'группировка этапа %r проекта %s: рамка не задана — циклы '
                'не отнесены (§5.3 шаг 5, В1)',
                external_id, project.code,
            )
            return WaveGroupingResult(
                warnings=frame_warnings + (WARNING_FRAME_NOT_SET,),
            )

        return _group_by_frame(
            project=project,
            external_id=external_id,
            planned_start_date=planned_start_date,
            planned_end_date=planned_end_date,
            section_scope=section_scope,
            decision=decision,
            frame_warnings=frame_warnings,
        )


def _frame_change_warnings(project, external_id, previous_frame, start, end):
    """Замечание «рамка изменена после группировки» (§5.4) либо пустой набор.

    Сравниваются **прежние** плановые даты записи этапа с датами принимаемого
    конверта. Замечание нужно, только если рамка действительно изменилась и к
    этапу уже отнесены циклы: привязки при смене границ не переотносится
    (§5.4), поэтому без диагностики расхождение «границы новые, циклы по
    старым» прошло бы молча. Отсутствие ``previous_frame`` — этап принимается
    впервые, группировать было нечего. Пара ``(None, None)`` — тот же случай:
    ``apply_record`` для **новой** записи этапа возвращает обе даты ``None``
    (``spine_release_stage_record.py``), то есть запись существовала, а рамки
    не было. Считать это «рамка изменилась» — ложное срабатывание, если цикл
    был привязан вручную до первого приёма с датами (С5-1).
    """
    if previous_frame is None or tuple(previous_frame) == (None, None):
        return ()
    if tuple(previous_frame) == (start, end):
        return ()
    if not Wave.objects.filter(
        project=project,
        release_stage_external_id=external_id,
    ).exists():
        return ()
    logger.warning(
        'группировка этапа %r проекта %s: рамка изменена после группировки — '
        'было %s..%s, стало %s..%s; отнесённые циклы не переотнесены (§5.4)',
        external_id, project.code, previous_frame[0], previous_frame[1],
        start, end,
    )
    return (WARNING_FRAME_CHANGED,)


def _cancel_stage(project, external_id, decision):
    """``cancelled``: отвязка циклов **этого** этапа в ``null`` (§5.4).

    Фильтр строго по ``external_id`` отменяемого этапа: циклы других этапов
    (в том числе отнесённые лидом вручную) остаются нетронутыми, а
    освобождённые циклы в этом же вызове ни к какому этапу не переотносится.

     ``decision`` при отмене не применяется: снимать с отменённого этапа
     нечего (отвязывается всё), а относить к нему — противоречит §5.4. Непустое
     решение при этом не теряется молча (m-5 аудита С5): в результат уходит
     замечание :data:`WARNING_DECISION_IGNORED`, в журнал — предупреждение.
     """
    bound = Wave.objects.filter(
        project=project,
        release_stage_external_id=external_id,
    ).values_list('pk', flat=True)
    detached = _detach_waves(bound)
    warnings = ()
    if decision.attach or decision.detach:
        logger.warning(
            'группировка этапа %r проекта %s: этап отменён — ручное решение '
            'лида (attach %s, detach %s) не применено (§5.4)',
            external_id, project.code, len(decision.attach),
            len(decision.detach),
        )
        warnings = (WARNING_DECISION_IGNORED,)
    logger.info(
        'группировка этапа %r проекта %s: этап отменён — отвязано циклов %s '
        '(циклы не удалены, другие этапы не тронуты; §5.4)',
        external_id, project.code, len(detached),
    )
    return WaveGroupingResult(detached=detached, warnings=warnings)


def _group_by_frame(
    *,
    project,
    external_id,
    planned_start_date,
    planned_end_date,
    section_scope,
    decision,
    frame_warnings=(),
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
    skipped_assigned, manual_out_of_scope = _already_assigned_count(
        project, decision, detach_ids,
        (planned_start_date, planned_end_date),
        scope_keys,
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
        'уже отнесено и пропущено %s (вне области, не пропуск: %s)',
        external_id, project.code, planned_start_date, planned_end_date,
        'все разделы' if scope_keys is None else sorted(scope_keys),
        len(candidates), len(grouped), len(manual), len(detached),
        skipped_assigned, manual_out_of_scope,
    )
    return WaveGroupingResult(
        grouped=grouped,
        detached=detached,
        skipped_assigned=skipped_assigned,
        manual_out_of_scope=manual_out_of_scope,
        warnings=frame_warnings,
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


def _already_assigned_count(project, decision, detach_ids, frame, scope_keys=None):
    """Сколько кандидатов пропущено: цикл уже отнесён (В2, §5.3 шаг 5).

    Возвращает пару ``(skipped, manual_out_of_scope)``: ``skipped`` — сколько
    кандидатов пропущено (в ответ приёма и в журнал), ``manual_out_of_scope`` —
    сколько циклов ручного ``attach`` не посчитано пропуском, потому что они
    вне области этапа.

    Считаются оба вида пропуска, без двойного счёта: циклы рамки с непустой
    привязкой (автоматика их не переотносит) и циклы из ручного ``attach``,
    у которых привязка уже занята. Снятые (``detach``) в счёт не идут — снятый
    цикл не пропущен, он освобождён.

    Область этапа (``scope_keys``) сужает циклы рамки тем же фильтром, что
    отбирает кандидатов автоматики (:func:`_group_by_frame`): пропущенным
    считается только то, что автоматика действительно рассматривала. Без этого
    счётчик при заданной области завышался на циклы, кандидатами не бывшие, —
    в том числе отнесённые к другим этапам вне области (С5-2).

    Ручной ``attach`` областью **не сужается** — ни здесь, ни в
    :func:`_manual_attach`: это явный перечень лида, а ручное решение
    приоритетнее области (§5.3.1), поэтому поведение от учёта не меняется.
    Но считать такие циклы «пропущенными кандидатами» неверно: цикл, чьи
    разделы все вне области, пропуском этапа не был. Он уходит в отдельный
    счётчик ``manual_out_of_scope`` — учёт «вне области», а не «пропущено».
    Правило «доказательства нет» то же, что у ``out_of_scope_waves``
    (§5.8.1 п. 8): цикл **без** разделов вне области не считается — пустое
    множество разделов не доказывает, что он вне области.
    """
    start, end = frame
    assigned = set(
        Wave.objects
        .filter(project=project)
        .exclude(_empty_binding())
        .filter(start_date__lte=end, end_date__gte=start)
        .exclude(pk__in=detach_ids)
        .values_list('pk', flat=True)
    )
    if scope_keys is not None and assigned:
        sections = _wave_section_keys(assigned)
        assigned = {
            wave_id for wave_id in assigned
            if sections.get(wave_id, set()) & scope_keys
        }
    manual = [pk for pk in decision.attach if pk not in detach_ids]
    manual_out_of_scope = 0
    if manual:
        manual_bound = set(
            Wave.objects
            .filter(project=project, pk__in=manual)
            .exclude(_empty_binding())
            .values_list('pk', flat=True)
        )
        if scope_keys is not None and manual_bound:
            # Разделы есть и ни один не в области — только это «вне области».
            manual_sections = _wave_section_keys(manual_bound)
            outside = {
                wave_id for wave_id in manual_bound
                if manual_sections.get(wave_id)
                and not (manual_sections.get(wave_id) & scope_keys)
            }
            manual_out_of_scope = len(outside)
            manual_bound -= outside
        assigned.update(manual_bound)
    return len(assigned), manual_out_of_scope


__all__ = [
    'CLOSED_STAGE_STATUSES',
    'STATUS_ACCEPTED',
    'STATUS_CANCELLED',
    'STATUS_CLOSED',
    'WARNING_DECISION_IGNORED',
    'WARNING_FRAME_CHANGED',
    'WARNING_FRAME_NOT_SET',
    'LeadDecision',
    'WaveGroupingResult',
    'group_waves',
    'no_stage_binding',
    'section_code_key',
]
