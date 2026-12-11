"""Выбор разделов при старте проекта: справочник набора и валидация выбора.

Набор разделов проекта задаётся парой «стадия + тип объекта» (``PRESETS``
в ``storage.domain.project_templates``) и разворачивается по ``deploy_scope``.
Здесь — единственная точка, где решается:

* какие разделы входят в набор (для чекбоксов формы создания проекта);
* допустим ли пользовательский выбор (пустой выбор и посторонние коды —
  отказ с внятным сообщением);
* что значит «выбор не передан» — ``ALL_SECTIONS``/``None``, то есть весь
  набор (обратная совместимость вызовов из команд и тестов).
"""

from storage.domain.models import Project
from storage.domain.project_templates import (
    PD_SECTIONS,
    PRESETS,
    RD_SECTIONS,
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

#: Допустимые области разворачивания набора (П / РД / П+РД).
PRESET_SCOPES = ('pd', 'rd', 'full')

#: Стадии набора для каждой области разворачивания.
PRESET_STAGES_BY_SCOPE = {
    'pd': (Project.STAGE_P,),
    'rd': (Project.STAGE_RD,),
    'full': (Project.STAGE_P, Project.STAGE_RD),
}

_STAGE_LABELS = dict(Project.STAGE_CHOICES)
_OBJECT_TYPES = frozenset(value for value, _ in Project.OBJECT_TYPE_CHOICES)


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


def scope_section_choices(object_type: str | None, deploy_scope: str) -> tuple[dict, ...]:
    """Разделы набора «стадия × тип объекта» для формы создания проекта.

    Возвращает кортеж словарей ``code``/``name``/``stage``/``stage_label``
    в порядке пресета (ПД, затем новые коды РД). Пустой ``object_type`` —
    набор не определён, результат пуст; неизвестные значения — ``ValueError``.
    """
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f'Неизвестный состав разделов: {deploy_scope!r}')
    if not object_type:
        return ()
    if object_type not in _OBJECT_TYPES:
        raise ValueError(f'Неизвестный тип объекта: {object_type!r}')

    choices: list[dict] = []
    seen: set[str] = set()
    for stage in PRESET_STAGES_BY_SCOPE[deploy_scope]:
        for item in PRESETS[(stage, object_type)]:
            code = item['mark']
            if code in seen:
                continue
            seen.add(code)
            choices.append({
                'code': code,
                'name': item['name'],
                'stage': stage,
                'stage_label': _STAGE_LABELS[stage],
            })
    return tuple(choices)


def scope_section_codes(object_type: str | None, deploy_scope: str) -> tuple[str, ...]:
    """Коды разделов набора «стадия × тип объекта» в порядке пресета."""
    return tuple(
        item['code'] for item in scope_section_choices(object_type, deploy_scope)
    )


def normalize_selected_section_codes(
    selected,
    object_type: str | None,
    deploy_scope: str,
) -> tuple[str, ...]:
    """Проверяет выбор пользователя по справочнику набора (стадия × тип)."""
    if deploy_scope not in PRESET_SCOPES:
        raise ValueError(f'Неизвестный состав разделов: {deploy_scope!r}')
    if not object_type:
        raise ValueError(
            'Разделы выбираются по набору «стадия × тип объекта»: '
            'укажите тип объекта'
        )
    allowed = scope_section_codes(object_type, deploy_scope)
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
) -> tuple[str, ...] | None:
    """Выбранные коды набора «стадия × тип» или ``None`` — весь набор."""
    if is_all_sections(selected_codes):
        return None
    return normalize_selected_section_codes(selected_codes, object_type, deploy_scope)


def resolve_template_selection(selected_codes, template: dict) -> tuple[str, ...] | None:
    """Выбранные коды набора шаблона или ``None`` — весь набор шаблона."""
    if is_all_sections(selected_codes):
        return None
    return normalize_template_selected_codes(selected_codes, template)
