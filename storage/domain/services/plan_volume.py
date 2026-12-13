"""Плановый объём работ в чел-часах по разделам и отклонение факт↔план.

**Решение владельца (дословно):** «объем работ в чел-часах вводят
Руководители разделов по результату своей оценки».

Модуль отвечает за три вещи и ничего больше:

1. **Ввод планового объёма** — только руководителем своего раздела
   (``profile.role == 'group_leader'`` плюс назначение ``SectionAssignment``
   на пару «проект × раздел») либо админом компании. Чужой раздел — отказ
   :class:`PlanVolumeAccessDenied`. ГИП отказ получает тоже: план ставит тот,
   кто оценивал работу, иначе «план» перестаёт быть оценкой исполнителя.
2. **История изменений** — append-only (``SectionPlanVolumeChange``) с автором,
   временем и прежним значением; повторная запись того же числа идемпотентна.
3. **Агрегация и отклонение** — суммарный план по проекту, циклу и этапу из
   разделов, факт из оценок заданий (``TaskEstimate``, Ф2.1) и отклонение там,
   где оно сравнимо.

Понятия названы явно, потому что «одно имя = одно число» (правило I-7):

* ``PLAN_BASIS = 'section_plan_volume'`` — план вводится **по разделу
  проекта**; по циклу и по этапу плана никто не вводит, поэтому суммы по
  циклу/этапу — агрегация плана разделов, а не отдельный источник правды;
* ``FACT_BASIS = 'task_target_section'`` — факт берётся из оценок заданий по
  **разделу-цели**: работу по заданию выполняет исполнитель принимающего
  раздела (``DesignTask.target_section``), трудозатрат источника задания в
  данных нет. Второй опоры (доля документов, доля комплектов) не заводится:
  это была бы выдумка, а не приближение.

Отклонение считается там, где план и факт относятся к одному объёму —
**по разделу и по проекту**. В разрезе цикла/этапа показываются суммы плана
и факта, но ``deviation_hours=None`` со ``state='plan_not_comparable'``:
план раздела — объём по проекту целиком, а факт цикла — его часть; вычитать
одно из другого значило бы выдать несравнимое число за отклонение.

Пустой план — не ноль. Если план раздела не введён, строка получает
``state='no_plan'`` и ``deviation_hours=None`` (а не «отклонение на весь
факт»); если план есть, а оценок заданий нет — ``state='no_fact'``
(«факт неизвестен»). Оба случая видны вызывающему: молчаливый ноль врал бы
и в отчёте, и в панели цикла (там строка
``planned_norm_hours_volume`` из ``not_available`` снимается **только** когда
план действительно есть).
"""

import logging
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.db import transaction

from storage.domain.models import DesignTask, Project, Section, User
from storage.domain.plan_volume_models import (
    PLAN_HOURS_MAX,
    PLAN_HOURS_MIN,
    PLAN_HOURS_QUANTUM,
    SectionPlanVolume,
    SectionPlanVolumeChange,
)

logger = logging.getLogger(__name__)

# Базы сравнения — вынесены в константы, чтобы панель цикла и API называли
# basis, а не пересказывали правило словами в каждом месте.
PLAN_BASIS = 'section_plan_volume'
FACT_BASIS = 'task_target_section'
UNIT = 'norm_hours'

# Аддитивность плана по разрезам (правило «одно имя = одно число/смысл», I-7):
# по разделам и по проекту план складывается честно (``PLAN_ADDITIVE``);
# по циклам и этапам план раздела учитывается целиком в каждом цикле/этапе,
# где раздел присутствует, поэтому сумма по строкам **больше** плана проекта
# при двух и более циклах/этапах с одним разделом (``PLAN_NOT_ADDITIVE``).
# Делить план разделов по циклам нечем (решения о таком делении нет), поэтому
# величина названа приближением явно, а не выдана за разбивку.
PLAN_ADDITIVE = 'additive'
PLAN_NOT_ADDITIVE = 'not_additive'

COMMENT_MAX_LENGTH = 255

# Роли, которым ввод плана не разрешён, описаны в докстроке модуля:
# ``group_leader`` — только со своим назначением, ``admin`` — в своей компании.
_ROLE_ADMIN = 'admin'
_ROLE_GROUP_LEADER = 'group_leader'

ZERO = Decimal('0.00')


class PlanVolumeInputInvalid(ValueError):
    """Недопустимое значение планового объёма, раздел или комментарий."""


class PlanVolumeAccessDenied(PermissionDenied):
    """Нет прав на ввод планового объёма этого раздела."""


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(PLAN_HOURS_QUANTUM)


def _hours_str(value) -> str | None:
    """Число нормо-часов строкой (2 знака) или ``None``."""
    if value is None:
        return None
    return str(_quantize(Decimal(value)))


def _ratio(deviation: Decimal, plan: Decimal) -> str | None:
    """Отношение отклонения к плану строкой (4 знака) — для подписи."""
    if plan is None or plan == 0:
        return None
    return str((deviation / plan).quantize(Decimal('0.0001')))


# --------------------------------------------------------------------------
# Права
# --------------------------------------------------------------------------


def _profile(user):
    return getattr(user, 'userprofile', None)


def managed_section_ids(user: User | None, project: Project) -> frozenset[int]:
    """Разделы проекта, плановый объём которых пользователь вправе вводить.

    Руководитель раздела — только свои разделы (``SectionAssignment``,
    пара «проект × раздел») и **только при** ``profile.role ==
    'group_leader'``: назначение без нужной роли прав не даёт (проверка роли
    стоит до выборки назначений). Админ компании — все разделы проекта, но
    лишь своей компании. Набор
    считается одним запросом на вызов; кэш на инстансе пользователя — тот же
    приём, что у ``_assigned_section_ids`` в ``permissions``.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return frozenset()
    if user.is_superuser:
        return frozenset(
            Section.objects.filter(project=project).values_list('pk', flat=True)
        )
    profile = _profile(user)
    if profile is None:
        return frozenset()
    if getattr(profile, 'company_id', None) != project.company_id:
        return frozenset()
    role = getattr(profile, 'role', None)
    if role == _ROLE_ADMIN:
        return frozenset(
            Section.objects.filter(project=project).values_list('pk', flat=True)
        )
    # Назначение на раздел само по себе прав не даёт: право ввода — у роли
    # ``group_leader`` плюс назначение (то же правило, что
    # ``permissions.check_write_permission`` и докстрока
    # ``waves.domain.services.assign_section_leader``). Без этой проверки
    # разработчик или ГИП с назначением сохранял бы план, хотя по решению
    # владельца план — оценка руководителя раздела.
    if role != _ROLE_GROUP_LEADER:
        return frozenset()
    # Локальный импорт: набор назначений — отдельная модель, и домену оценок
    # она нужна только при проверке прав (порядок загрузки приложений).
    from storage.domain.models import SectionAssignment

    return frozenset(
        SectionAssignment.objects.filter(
            project=project, user=user,
        ).values_list('section_id', flat=True)
    )


def can_manage_section_plan(user: User | None, project: Project, section) -> bool:
    """Вправе ли пользователь ввести плановый объём этого раздела."""
    if section is None:
        return False
    return section.pk in managed_section_ids(user, project)


def _ensure_can_manage(actor: User | None, project: Project, section) -> None:
    if not can_manage_section_plan(actor, project, section):
        raise PlanVolumeAccessDenied(
            'плановый объём вводит руководитель своего раздела '
            '(или админ компании)'
        )


# --------------------------------------------------------------------------
# Значение
# --------------------------------------------------------------------------


def parse_plan_hours(raw) -> Decimal:
    """Привести входное значение к нормо-часам с проверкой границ.

    Правила те же, что у оценки задания (``task_estimates.parse_norm_hours``),
    но сообщения говорят о плановом объёме: пользователь должен видеть, какое
    поле он ввёл неверно. Запятая как разделитель допускается — обычная
    русская запись в форме.
    """
    if isinstance(raw, Decimal):
        value = raw
    elif isinstance(raw, bool):
        raise PlanVolumeInputInvalid('плановый объём: ожидалось число')
    elif isinstance(raw, int):
        value = Decimal(raw)
    elif isinstance(raw, float):
        value = Decimal(str(raw))
    elif isinstance(raw, str):
        text = raw.strip().replace(',', '.')
        if not text:
            raise PlanVolumeInputInvalid('плановый объём: пустое значение')
        try:
            value = Decimal(text)
        except InvalidOperation:
            raise PlanVolumeInputInvalid(
                'плановый объём: ожидалось число'
            ) from None
    else:
        raise PlanVolumeInputInvalid('плановый объём: ожидалось число')

    if not value.is_finite():
        raise PlanVolumeInputInvalid('плановый объём: ожидалось конечное число')
    if value > PLAN_HOURS_MAX:
        raise PlanVolumeInputInvalid(
            f'плановый объём: максимум {PLAN_HOURS_MAX} нормо-часов'
        )
    try:
        value = _quantize(value)
    except InvalidOperation:
        raise PlanVolumeInputInvalid(
            'плановый объём: ожидалось конечное число в пределах поля '
            f'({PLAN_HOURS_MIN}…{PLAN_HOURS_MAX})'
        ) from None
    if value <= 0:
        raise PlanVolumeInputInvalid('плановый объём: должен быть больше нуля')
    if value < PLAN_HOURS_MIN:
        raise PlanVolumeInputInvalid(
            f'плановый объём: минимум {PLAN_HOURS_MIN} нормо-часа'
        )
    return value


def _normalize_comment(raw) -> str:
    if raw is None:
        return ''
    if not isinstance(raw, str):
        raise PlanVolumeInputInvalid('комментарий: ожидалась строка')
    text = raw.strip()
    if len(text) > COMMENT_MAX_LENGTH:
        raise PlanVolumeInputInvalid(
            f'комментарий: длиннее {COMMENT_MAX_LENGTH} символов'
        )
    return text


# --------------------------------------------------------------------------
# Запись и чтение плана
# --------------------------------------------------------------------------


def plan_volume_for_section(project: Project, section) -> SectionPlanVolume | None:
    """Плановый объём раздела проекта или ``None`` (плана нет)."""
    if section is None:
        return None
    return (
        SectionPlanVolume.objects.select_related('author')
        .filter(project=project, section=section)
        .first()
    )


def plan_volumes_by_section(project: Project) -> dict:
    """Планы проекта по разделам: ``{section_id: SectionPlanVolume}``."""
    rows = SectionPlanVolume.objects.select_related('author').filter(
        project=project,
    )
    return {row.section_id: row for row in rows}


def history_for_volume(volume: SectionPlanVolume):
    """История изменений плана раздела — новые сверху."""
    return volume.changes.select_related('author').all()


def set_section_plan_volume(
    *,
    actor: User | None,
    project: Project,
    section,
    plan_hours,
    comment='',
) -> SectionPlanVolume:
    """Задать или изменить плановый объём раздела (одна транзакция).

    Права: руководитель **своего** раздела либо админ компании; чужая
    попытка — :class:`PlanVolumeAccessDenied` (в том числе для ГИПа: план
    ставит тот, кто оценивал работу).

    Побочные эффекты: строка плана (с автором и временем изменения) плюс
    строка append-only истории — только при **фактическом** изменении
    значения. Повторная запись того же числа идемпотентна: ни автор, ни
    ``updated_at``, ни история не меняются, иначе журнал перестал бы
    отражать факты.
    """
    if project is None:
        raise PlanVolumeInputInvalid('проект: не указан')
    if section is None:
        raise PlanVolumeInputInvalid('раздел: не указан')
    if section.project_id != project.pk:
        raise PlanVolumeInputInvalid('раздел: относится к другому проекту')

    _ensure_can_manage(actor, project, section)
    value = parse_plan_hours(plan_hours)
    note = _normalize_comment(comment)

    with transaction.atomic():
        volume = (
            SectionPlanVolume.objects.select_for_update()
            .filter(project=project, section=section)
            .first()
        )
        if volume is None:
            volume = SectionPlanVolume.objects.create(
                project=project,
                section=section,
                plan_hours=value,
                author=actor,
                comment=note,
            )
            SectionPlanVolumeChange.objects.create(
                volume=volume,
                plan_hours_old=None,
                plan_hours_new=value,
                author=actor,
                comment=note,
            )
            logger.info(
                'плановый объём раздела %s/%s задан: %s н/ч (автор %s)',
                project.pk, section.pk, value, getattr(actor, 'pk', None),
            )
            return volume

        old_value = volume.plan_hours
        if old_value == value:
            # Идемпотентный повтор: значение не изменилось — автора и истории
            # не трогаем.
            return volume

        volume.plan_hours = value
        volume.author = actor
        volume.comment = note
        volume.save(update_fields=['plan_hours', 'author', 'comment', 'updated_at'])
        SectionPlanVolumeChange.objects.create(
            volume=volume,
            plan_hours_old=old_value,
            plan_hours_new=value,
            author=actor,
            comment=note,
        )
        logger.info(
            'плановый объём раздела %s/%s изменён: %s → %s н/ч (автор %s)',
            project.pk, section.pk, old_value, value, getattr(actor, 'pk', None),
        )
        return volume


# --------------------------------------------------------------------------
# Агрегация и отклонение
# --------------------------------------------------------------------------


def _fact_maps(project: Project):
    """Факт по оценкам заданий: по разделам и по циклам (два прохода, 2 запроса).

    ``DesignTask`` даёт знаменатель («сколько заданий у раздела»), а
    ``TaskEstimate`` — числитель («у скольких есть оценка»): разница между
    ними и есть честный маркер неполноты факта, а не тишина.
    """
    section_fact = defaultdict(lambda: ZERO)
    section_tasks = Counter()
    section_estimated = Counter()
    wave_fact = defaultdict(lambda: ZERO)
    wave_tasks = Counter()
    wave_estimated = Counter()
    wave_sections = defaultdict(set)

    for task_id, section_id, wave_id in (
        DesignTask.objects.filter(project=project)
        .values_list('pk', 'target_section_id', 'wave_id')
    ):
        section_tasks[section_id] += 1
        if wave_id is not None:
            wave_tasks[wave_id] += 1
            wave_sections[wave_id].add(section_id)

    from storage.domain.estimate_models import TaskEstimate

    for task_id, section_id, wave_id, norm_hours in (
        TaskEstimate.objects.filter(project=project)
        .values_list('task_id', 'task__target_section_id', 'task__wave_id',
                     'norm_hours')
    ):
        section_fact[section_id] += norm_hours
        section_estimated[section_id] += 1
        if wave_id is not None:
            wave_fact[wave_id] += norm_hours
            wave_estimated[wave_id] += 1
            wave_sections[wave_id].add(section_id)

    return {
        'section_fact': section_fact,
        'section_tasks': section_tasks,
        'section_estimated': section_estimated,
        'wave_fact': wave_fact,
        'wave_tasks': wave_tasks,
        'wave_estimated': wave_estimated,
        'wave_sections': wave_sections,
    }


def _section_row(section, volume, facts) -> dict:
    """Строка «раздел: план, факт, отклонение» с маркерами достоверности."""
    plan = None if volume is None else volume.plan_hours
    fact = facts['section_fact'].get(section.pk, ZERO)
    tasks = facts['section_tasks'].get(section.pk, 0)
    estimated = facts['section_estimated'].get(section.pk, 0)

    row = {
        'section_id': section.pk,
        'section_code': section.code,
        'section_name': section.name,
        'plan_hours': _hours_str(plan),
        'plan_author_id': None if volume is None else volume.author_id,
        'plan_author_name': None if volume is None else volume.author_name,
        'plan_updated_at': None if volume is None else volume.updated_at.isoformat(),
        'fact_hours': _hours_str(fact),
        'tasks_count': tasks,
        'tasks_with_estimate': estimated,
        'deviation_hours': None,
        'deviation_ratio': None,
        'state': 'no_plan',
        'reason': None,
        'approximation': False,
        'plan_additivity': PLAN_ADDITIVE,
    }

    if plan is None:
        row['reason'] = (
            'плановый объём раздела не введён руководителем раздела — '
            'отклонение не считается (это не ноль плана)'
        )
        return row

    if estimated == 0:
        row['state'] = 'no_fact'
        row['reason'] = (
            'у раздела нет ни одной оценки задания в нормо-часах — '
            'факт неизвестен, отклонение не считается'
        )
        return row

    deviation = fact - plan
    row['deviation_hours'] = _hours_str(deviation)
    row['deviation_ratio'] = _ratio(deviation, plan)
    if estimated < tasks:
        row['state'] = 'partial_fact'
        row['approximation'] = True
        row['reason'] = (
            f'оценено {estimated} из {tasks} заданий раздела — факт неполон, '
            'отклонение приблизительное'
        )
    else:
        row['state'] = 'ok'
    return row


def _project_block(rows) -> dict:
    """Сводка по проекту: сравниваются только разделы с введённым планом."""
    planned = [row for row in rows if row['plan_hours'] is not None]
    without_plan = [
        row['section_code'] for row in rows if row['plan_hours'] is None
    ]
    block = {
        'plan_hours': None,
        'fact_hours': None,
        'fact_hours_all_sections': _hours_str(sum(
            (Decimal(row['fact_hours']) for row in rows), start=ZERO,
        )),
        'deviation_hours': None,
        'deviation_ratio': None,
        'sections_total': len(rows),
        'sections_with_plan': len(planned),
        'sections_without_plan': without_plan,
        'complete': not without_plan,
        'state': 'no_plan',
        'reason': None,
        'approximation': False,
        'plan_additivity': PLAN_ADDITIVE,
    }
    if not planned:
        block['reason'] = (
            'плановый объём не введён ни одним руководителем раздела — '
            'сравнивать не с чем'
        )
        return block

    plan_sum = sum((Decimal(row['plan_hours']) for row in planned), start=ZERO)
    fact_sum = sum((Decimal(row['fact_hours']) for row in planned), start=ZERO)
    block['plan_hours'] = _hours_str(plan_sum)
    block['fact_hours'] = _hours_str(fact_sum)
    block['deviation_hours'] = _hours_str(fact_sum - plan_sum)
    block['deviation_ratio'] = _ratio(fact_sum - plan_sum, plan_sum)
    block['approximation'] = bool(without_plan) or any(
        row['approximation'] for row in planned
    )
    if fact_sum == 0:
        block['state'] = 'no_fact'
        block['deviation_hours'] = None
        block['deviation_ratio'] = None
        block['reason'] = (
            'план есть, но ни одно задание оценённых разделов не имеет '
            'оценки — факт неизвестен'
        )
        return block
    block['state'] = 'partial' if without_plan else 'ok'
    if without_plan:
        block['reason'] = (
            'сравниваются только разделы с введённым планом; без плана: '
            + ', '.join(without_plan)
        )
    return block


def _cycle_rows(project: Project, facts, volumes, wave_ids=None) -> list:
    """Суммы по циклам: план — по разделам цикла, факт — задания цикла."""
    from waves.domain.models import Wave

    waves = Wave.objects.filter(project=project)
    if wave_ids is not None:
        waves = waves.filter(pk__in=wave_ids)
    rows = []
    for wave in waves.order_by('number'):
        section_ids = sorted(facts['wave_sections'].get(wave.pk, set()))
        planned = [
            volumes[sid] for sid in section_ids if sid in volumes
        ]
        plan_sum = (
            sum((item.plan_hours for item in planned), start=ZERO)
            if planned else None
        )
        fact_sum = facts['wave_fact'].get(wave.pk, ZERO)
        sections_without_plan = [
            sid for sid in section_ids if sid not in volumes
        ]
        row = {
            'wave_id': wave.pk,
            'wave_number': wave.number,
            'section_ids': section_ids,
            'plan_hours': _hours_str(plan_sum),
            'fact_hours': _hours_str(fact_sum),
            'tasks_count': facts['wave_tasks'].get(wave.pk, 0),
            'tasks_with_estimate': facts['wave_estimated'].get(wave.pk, 0),
            'sections_without_plan': sections_without_plan,
            'deviation_hours': None,
            'deviation_ratio': None,
            'comparable': False,
            # План раздела учтён здесь **целиком**, поэтому сумма плана по
            # циклам не равна плану проекта: это приближение, а не разбивка.
            'plan_additivity': PLAN_NOT_ADDITIVE,
            'state': 'no_plan',
            'reason': None,
        }
        if not planned:
            row['reason'] = (
                'ни у одного раздела цикла плановый объём не введён'
            )
            rows.append(row)
            continue
        row['state'] = 'plan_not_comparable'
        row['reason'] = (
            'план раздела — объём по проекту целиком и учтён в каждом цикле, '
            'где есть задания раздела, поэтому план по циклам не суммируется '
            'в план проекта (приближение); факт цикла — только часть объёма '
            'раздела, вычитать нельзя: отклонение считается по разделу и '
            'проекту'
        )
        rows.append(row)
    return rows


def _stage_rows(project: Project, facts, volumes, wave_ids=None) -> list:
    """Суммы по этапам выпуска: план — по разделам области этапа.

    Область этапа (``section_scope``) — список кодов разделов; ``None``
    означает «этап по всем разделам проекта». Циклы этапа берутся по
    привязке ``Wave.release_stage_external_id`` (контракт К2, §5).
    """
    from storage.domain.spine_models import SpineReleaseStage
    from waves.domain.models import Wave
    from waves.domain.release_stage_grouping import section_code_key

    stages = SpineReleaseStage.objects.filter(project=project).order_by('name')
    waves = Wave.objects.filter(project=project)
    if wave_ids is not None:
        waves = waves.filter(pk__in=wave_ids)
    waves_by_stage = defaultdict(list)
    for wave in waves.only('pk', 'release_stage_external_id'):
        if wave.release_stage_external_id:
            waves_by_stage[wave.release_stage_external_id].append(wave.pk)

    rows = []
    for stage in stages:
        scope = stage.section_scope
        scope_keys = None if scope is None else {
            section_code_key(code) for code in scope
        }
        # Разделы области ищем по модели Section: код сравнивается той же
        # нормализацией, что при приёме этапа (В3).
        in_scope = [
            section for section in Section.objects.filter(project=project)
            if scope_keys is None
            or section_code_key(section.code) in scope_keys
        ]
        planned = [
            volumes[section.pk] for section in in_scope
            if section.pk in volumes
        ]
        plan_sum = (
            sum((item.plan_hours for item in planned), start=ZERO)
            if planned else None
        )
        stage_waves = waves_by_stage.get(stage.external_id, [])
        fact_sum = ZERO
        for wave_id in stage_waves:
            fact_sum += facts['wave_fact'].get(wave_id, ZERO)
        rows.append({
            'external_id': stage.external_id,
            'name': stage.name,
            'stage': stage.stage,
            'status': stage.status,
            'section_codes': [section.code for section in in_scope],
            'wave_ids': stage_waves,
            'plan_hours': _hours_str(plan_sum),
            'fact_hours': _hours_str(fact_sum),
            'deviation_hours': None,
            'deviation_ratio': None,
            'comparable': False,
            # Та же оговорка, что у циклов: план области этапа — сумма планов
            # разделов целиком, а не доля этапа.
            'plan_additivity': PLAN_NOT_ADDITIVE,
            'state': 'plan_not_comparable' if planned else 'no_plan',
            'reason': (
                'план раздела — объём по проекту целиком, и раздел входит в '
                'каждый этап своей области, поэтому план по этапам не '
                'суммируется в план проекта (приближение); факт этапа — часть '
                'объёма: отклонение считается по разделу и проекту'
                if planned else
                'ни у одного раздела области этапа плановый объём не введён'
            ),
        })
    return rows


def plan_volume_report(project: Project, wave_ids=None) -> dict:
    """Агрегат «план ↔ факт» по разделам, проекту, циклам и этапам.

    Один проход по заданиям и оценкам (:func:`_fact_maps`), затем строки:
    разделы (план и отклонение), проект (сводка по разделам с планом),
    циклы и этапы (суммы плана и факта, отклонение помечено
    ``comparable=False`` — см. докстроку модуля).
    """
    volumes = plan_volumes_by_section(project)
    facts = _fact_maps(project)
    sections = list(Section.objects.filter(project=project)
                    .order_by('order', 'pk'))
    rows = [
        _section_row(section, volumes.get(section.pk), facts)
        for section in sections
    ]
    report = {
        'project_id': project.pk,
        'plan_basis': PLAN_BASIS,
        'fact_basis': FACT_BASIS,
        'unit': UNIT,
        'sections': rows,
        'project': _project_block(rows),
        # Аддитивность названа рядом с числами: сумма плана по циклам/этапам
        # **не равна** плану проекта (раздел учтён целиком в каждом из них) —
        # это приближение, и оно помечено, а не выдано за разбивку.
        'plan_additivity': {
            'sections': PLAN_ADDITIVE,
            'project': PLAN_ADDITIVE,
            'cycles': PLAN_NOT_ADDITIVE,
            'stages': PLAN_NOT_ADDITIVE,
        },
        'cycles': _cycle_rows(project, facts, volumes, wave_ids=wave_ids),
        'stages': _stage_rows(project, facts, volumes, wave_ids=wave_ids),
    }
    return report


def plan_volume_not_available_reason(report: dict) -> str | None:
    """Причина «плана нет вовсе» для панели цикла или ``None``, если план есть.

    Строка ``not_available`` в панели снимается, как только план введён хотя
    бы по одному разделу: дальше отклонение считается, и держать запись
    «не считается» было бы враньём. Пока плана нет — строка остаётся, но с
    причиной, которая видна пользователю.
    """
    block = report['project']
    if block['sections_with_plan']:
        return None
    return (
        'отклонения по объёму нет: плановый объём (нормо-часы «план») не введён '
        'ни одним руководителем раздела — сравнивать не с чем. Отклонение '
        'считается по датам, база — Wave.end_date'
    )


__all__ = [
    'FACT_BASIS',
    'PLAN_ADDITIVE',
    'PLAN_BASIS',
    'PLAN_NOT_ADDITIVE',
    'UNIT',
    'PlanVolumeAccessDenied',
    'PlanVolumeInputInvalid',
    'can_manage_section_plan',

    'history_for_volume',
    'managed_section_ids',
    'parse_plan_hours',
    'plan_volume_for_section',
    'plan_volume_not_available_reason',
    'plan_volume_report',
    'plan_volumes_by_section',
    'set_section_plan_volume',
]
