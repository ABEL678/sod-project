"""Выбор разделов при старте проекта: справочник набора и валидация выбора.

Набор разделов проекта задаётся парой «стадия + тип объекта» (``PRESETS``
в ``storage.domain.project_templates``) и разворачивается по ``deploy_scope``.
Здесь — единственная точка, где решается:

* какие разделы входят в набор (для чекбоксов формы создания проекта);
* допустим ли пользовательский выбор (пустой выбор и посторонние коды —
  отказ с внятным сообщением);
* допустима ли пара «область разворачивания × стадия проекта»: у стадии ПП
  области ``'full'`` (ПД+РД) нет — единственная проверка
  :func:`ensure_scope_allowed`;
* что значит «выбор не передан» — ``ALL_SECTIONS``/``None``, то есть весь
  набор (обратная совместимость вызовов из команд и тестов).
"""

from storage.domain.models import Project
from storage.domain.project_templates import (
    PD_SECTIONS,
    PRESETS,
    RD_SECTIONS,
)
from storage.domain.stages import (
    STAGE_CODES,
    STAGE_LABELS,
    STAGE_PD,
    STAGE_PP,
    STAGE_RD,
    normalize_stage,
)


class _AllSections:
    """Явный маркер «весь набор шаблона».

    Сервисы создания структуры принимают его по умолчанию, чтобы режим
    «без выбора» был объявлен в сигнатуре, а не выводился из пустой
    последовательности: пустой пользовательский выбор — это отказ.
    """

    def __repr__(self) -> str:
        return 'ALL_SECTIONS'


#: Значение ``selected_codes`` по умолчанию: создать весь набор раздела.
ALL_SECTIONS = _AllSections()

#: Допустимые области разворачивания набора (ПД / РД / ПД+РД).
PRESET_SCOPES = ('pd', 'rd', 'full')

#: Стадии набора для каждой области разворачивания.
#: Область — ось *частей шаблона*, а не стадий проекта: ``'pd'`` по-прежнему
#: означает ПД-часть. Проект стадии ПП разворачивает ПП-пресет в этой части —
#: см. :func:`preset_stages`.
PRESET_STAGES_BY_SCOPE = {
    'pd': (STAGE_PD,),
    'rd': (STAGE_RD,),
    'full': (STAGE_PD, STAGE_RD),
}

#: Области разворачивания, допустимые для стадии проекта (ключи — весь перечень
#: ``STAGE_CODES``). У стадии ПП области «ПД+РД» нет: РД-структура у проекта,
#: не дошедшего до ПД, противоречит порядку жизненного цикла ПП → ПД → РД
#: (§1.3), поэтому ``'full'`` для ПП отвергается доменом (решение владельца
#: по M4 аудита С15). Неизвестная стадия в этот словарь не попадает — за отказ
#: на ней отвечает валидатор записи ``stages.ensure_known_stage``.
PRESET_SCOPES_BY_STAGE = dict.fromkeys(STAGE_CODES, PRESET_SCOPES)
PRESET_SCOPES_BY_STAGE[STAGE_PP] = tuple(
    scope for scope in PRESET_SCOPES if scope != 'full'
)

_STAGE_LABELS = STAGE_LABELS
_OBJECT_TYPES = frozenset(value for value, _ in Project.OBJECT_TYPE_CHOICES)


def allowed_deploy_scopes(stage: str | None = None) -> tuple[str, ...]:
    """Области разворачивания, допустимые для проекта стадии ``stage``.

    ``stage=None`` (стадия неизвестна — форма выбора разделов до создания
    проекта) — весь перечень ``PRESET_SCOPES``: сужение до стадии делает
    :func:`ensure_scope_allowed` в точке, где стадия уже известна.
    """
    return PRESET_SCOPES_BY_STAGE.get(normalize_stage(stage), PRESET_SCOPES)


def ensure_scope_allowed(deploy_scope: str, stage: str | None = None) -> None:
    """Проверяет пару «область разворачивания × стадия проекта».

    Единственная проверка этой пары: её вызывают и создание проекта
    (``create_project_from_template``), и развёртывание пресета в
    существующий проект (``deploy_preset_to_project``), поэтому отказ
    одинаков во всех точках. ``'full'`` (ПД+РД) для проекта стадии ПП —
    ``ValueError``: РД-часть у ПП-проекта не предусмотрена (§1.3).
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f'Неизвестная область разворачивания: {deploy_scope!r}')
    allowed = allowed_deploy_scopes(stage)
    if deploy_scope in allowed:
        return
    raise ValueError(
        f'Область разворачивания {deploy_scope!r} недопустима для проекта '
        f'стадии {normalize_stage(stage)!r}: у стадии ПП нет РД-части '
        f'(допустимо: {", ".join(allowed)})'
    )


def preset_stages(deploy_scope: str, stage: str | None = None) -> tuple[str, ...]:
    """Стадии набора для области разворачивания с учётом стадии проекта.

    ПД-часть области разворачивается по стадии проекта: у проекта ПП состав
    берётся из ПП-пресета (§1.3.1), у проекта ПД — из ПД-пресета. Без этого
    ПП-пресет остался бы невостребованным, а проект ПП наполнялся бы 16
    разделами ПД. РД-часть от стадии проекта не зависит.

    ``stage=None`` — прежнее поведение (стадии области как есть); так вызывают
    те, кому проект неизвестен (форма выбора разделов до создания проекта).
    """
    stages = PRESET_STAGES_BY_SCOPE[deploy_scope]
    if normalize_stage(stage) != STAGE_PP:
        return stages
    return tuple(STAGE_PP if item == STAGE_PD else item for item in stages)


def is_all_sections(selected_codes) -> bool:
    """Выбор не передан: ``ALL_SECTIONS`` (по умолчанию) или ``None``."""
    return selected_codes is ALL_SECTIONS or selected_codes is None


def template_section_codes(template: dict) -> tuple[str, ...]:
    """Коды набора шаблона в порядке справочника (ПД, затем РД) без повторов."""
    codes: list[str] = []
    if template.get('pd'):
        codes.extend(item['mark'] for item in PD_SECTIONS)
    if template.get('rd'):
        codes.extend(item['mark'] for item in RD_SECTIONS)
    codes.extend(item['code'] for item in template.get('sections', ()))
    return tuple(dict.fromkeys(codes))


def _normalize(selected, allowed: tuple[str, ...], subject: str) -> tuple[str, ...]:
    """Приводит выбор к порядку справочника и проверяет его.

    Пустой выбор и коды вне ``allowed`` — ``ValueError``; порядок результата —
    порядок справочника, поэтому проект получает разделы в том же порядке,
    что и полный набор.
    """
    wanted: list[str] = []
    for raw in selected:
        code = (raw or '').strip()
        if code and code not in wanted:
            wanted.append(code)
    if not wanted:
        raise ValueError(
            f'Выберите хотя бы один раздел: пустой выбор для {subject} недопустим'
        )
    unknown = [code for code in wanted if code not in allowed]
    if unknown:
        raise ValueError(
            f'Разделы вне набора {subject}: ' + ', '.join(unknown)
        )
    return tuple(code for code in allowed if code in wanted)


def scope_section_choices(
    object_type: str | None,
    deploy_scope: str,
    stage: str | None = None,
) -> tuple[dict, ...]:
    """Разделы набора «стадия × тип объекта» для формы создания проекта.

    Возвращает кортеж словарей ``code``/``name``/``stage``/``stage_label``
    в порядке пресета (ПД, затем новые коды РД). Пустой ``object_type`` —
    набор не определён, результат пуст; неизвестные значения — ``ValueError``.

    ``stage`` — стадия проекта (для проекта ПП набор берётся из ПП-пресета);
    ``None`` — набор определяется одной областью, как до появления ПП.
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f'Неизвестный состав разделов: {deploy_scope!r}')
    if not object_type:
        return ()
    if object_type not in _OBJECT_TYPES:
        raise ValueError(f'Неизвестный тип объекта: {object_type!r}')

    choices: list[dict] = []
    seen: set[str] = set()
    for preset_stage in preset_stages(deploy_scope, stage):
        for item in PRESETS[(preset_stage, object_type)]:
            code = item['mark']
            if code in seen:
                continue
            seen.add(code)
            choices.append({
                'code': code,
                'name': item['name'],
                'stage': preset_stage,
                'stage_label': _STAGE_LABELS[preset_stage],
            })
    return tuple(choices)


def scope_section_codes(
    object_type: str | None,
    deploy_scope: str,
    stage: str | None = None,
) -> tuple[str, ...]:
    """Коды разделов набора «стадия × тип объекта» в порядке пресета."""
    return tuple(
        item['code']
        for item in scope_section_choices(object_type, deploy_scope, stage)
    )


def normalize_selected_section_codes(
    selected,
    object_type: str | None,
    deploy_scope: str,
    stage: str | None = None,
) -> tuple[str, ...]:
    """Проверяет выбор пользователя по справочнику набора (стадия × тип)."""
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f'Неизвестный состав разделов: {deploy_scope!r}')
    if not object_type:
        raise ValueError(
            'Разделы выбираются по набору «стадия × тип объекта»: '
            'укажите тип объекта'
        )
    allowed = scope_section_codes(object_type, deploy_scope, stage)
    if not allowed:
        raise ValueError(
            f'Для типа объекта {object_type!r} нет набора разделов'
        )
    subject = f'стадии {deploy_scope!r} и типа объекта {object_type!r}'
    return _normalize(selected, allowed, subject)


def normalize_template_selected_codes(selected, template: dict) -> tuple[str, ...]:
    """Проверяет выбор пользователя по набору шаблона структуры (pd/rd)."""
    allowed = template_section_codes(template)
    if not allowed:
        raise ValueError('Выбранный шаблон не содержит разделов — выбирать нечего')
    return _normalize(selected, allowed, 'шаблона структуры')


def resolve_scope_selection(
    selected_codes,
    object_type: str | None,
    deploy_scope: str,
    stage: str | None = None,
) -> tuple[str, ...] | None:
    """Выбранные коды набора «стадия × тип» или ``None`` — весь набор."""
    if is_all_sections(selected_codes):
        return None
    return normalize_selected_section_codes(
        selected_codes,
        object_type,
        deploy_scope,
        stage,
    )


def resolve_template_selection(selected_codes, template: dict) -> tuple[str, ...] | None:
    """Выбранные коды набора шаблона или ``None`` — весь набор шаблона."""
    if is_all_sections(selected_codes):
        return None
    return normalize_template_selected_codes(selected_codes, template)
