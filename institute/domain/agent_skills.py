"""Каноническая матрица навыков института (v2) — чистый домен.

Утверждённая владельцем модель (матрица v2, «ок»):

- **один агент на должность** — должность ``Position`` держит много навыков;
- **навык = функция × дисциплина × стадия**; код ``{дисциплина}-{стадия}-{функция}``
  (стадия — канонический код ``PP``/``PD``/``RD`` из ``storage.domain.stages``,
  дисциплина — код раздела проекта, функция — латинский ключ из ``FUNCTIONS``);
- функция **разработка** (ведущий) закрывается ведущей должностью дисциплины,
  **расчёт** — ``calculator`` (Расчётчик), **чертёж** — ``drafter`` (Чертёжник),
  **проверка** — ``reviewer`` (Проверяющий), **нормоконтроль** — ``normcontrol``
  (Нормоконтроль, по всем дисциплинам × стадиям);
- применимость функции: ``yes`` (✔ есть), ``partial`` (п/п — по применимости),
  ``none`` (— нет); разработка и нормоконтроль есть для каждой пары
  «дисциплина × стадия» из матрицы;
- набор навыков проекта = дисциплины его фактических активных разделов × стадия
  проекта; один агент должности держит только те из них, что назначены его
  должности, а с выдачами — ещё и аттестованные (см. адаптер
  ``institute.domain.services.agent_skills``).

Модуль без Django/ORM: его импортируют и сервисный слой, и генератор реестра,
и тесты. Границы ``institute`` запрещают импорт ``storage`` (архитектурный
тест), поэтому нормализация стадии повторена локально (``P`` → ``PD``) — при
расхождении с ``storage.domain.stages`` тесты матрицы ловят это явно.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

# --------------------------------------------------------------------------
# Стадии и функции
# --------------------------------------------------------------------------

STAGES: tuple[str, ...] = ('PP', 'PD', 'RD')
STAGE_LABELS = {'PP': 'ПП', 'PD': 'ПД', 'RD': 'РД'}
#: Legacy-алиас ПД (``P``) и русские подписи — принимаются на чтении.
_STAGE_ALIASES = {'P': 'PD', 'ПП': 'PP', 'ПД': 'PD', 'РД': 'RD'}

FUNCTIONS: tuple[str, ...] = (
    'development', 'calculation', 'drawing', 'normcontrol', 'review',
)
FUNCTION_TITLES = {
    'development': 'Разработка',
    'calculation': 'Расчёт',
    'drawing': 'Чертёж',
    'normcontrol': 'Нормоконтроль',
    'review': 'Проверка',
}
#: Должность-исполнитель функции; у разработки исполнитель — ведущий
#: дисциплины (``DisciplineSpec.leads``), поэтому её здесь нет.
FUNCTION_ROLE_POSITIONS = {
    'calculation': 'calculator',
    'drawing': 'drafter',
    'normcontrol': 'normcontrol',
    'review': 'reviewer',
}

APPLICABILITY_YES = 'yes'
APPLICABILITY_PARTIAL = 'partial'
APPLICABILITY_NONE = 'none'
APPLICABILITY_VALUES = (
    APPLICABILITY_YES, APPLICABILITY_PARTIAL, APPLICABILITY_NONE,
)
APPLICABILITY_MARKS = {
    APPLICABILITY_YES: '✔',
    APPLICABILITY_PARTIAL: 'п/п',
    APPLICABILITY_NONE: '—',
}


# --------------------------------------------------------------------------
# Должности v2: 28 (12 сохранены, 1 переименована, 3 объединены, 12 новых)
# --------------------------------------------------------------------------

POSITION_KEPT = 'kept'
POSITION_RENAMED = 'renamed'
POSITION_MERGED = 'merged'
POSITION_NEW = 'new'


@dataclass(frozen=True)
class PositionSpec:
    code: str
    title: str
    origin: str = POSITION_KEPT
    replaces: tuple[str, ...] = ()
    note: str = ''


POSITIONS: tuple[PositionSpec, ...] = (
    PositionSpec('assistant-gip', 'Ассистент ГИП', POSITION_KEPT),
    PositionSpec('brigade-dispatcher', 'Диспетчер бригады', POSITION_KEPT),
    PositionSpec('architect', 'Архитектор', POSITION_KEPT),
    PositionSpec('vk-engineer', 'Инженер ВК', POSITION_KEPT),
    PositionSpec('genplan-engineer', 'Инженер генплана', POSITION_KEPT),
    PositionSpec(
        'limit-control', 'Контроль лимитов и квот', POSITION_KEPT,
    ),
    PositionSpec(
        'structural-engineer', 'Конструктор КР/КЖ/КМ', POSITION_RENAMED,
        replaces=('Конструктор ЖБК',),
        note='Переименование: бывший «Конструктор ЖБК» ведёт КР, КЖ и КМ.',
    ),
    PositionSpec('normcontrol', 'Нормоконтроль', POSITION_KEPT),
    PositionSpec('ov-engineer', 'Инженер ОВ', POSITION_KEPT),
    PositionSpec('ss-engineer', 'Инженер СС', POSITION_KEPT),
    PositionSpec(
        'external-expertise', 'Экспертиза чужих проектов', POSITION_KEPT,
    ),
    PositionSpec('eom-engineer', 'Инженер ЭОМ', POSITION_KEPT),
    PositionSpec(
        'independent-verifier', 'Независимый верификатор', POSITION_KEPT,
    ),
    PositionSpec(
        'drafter', 'Чертёжник', POSITION_MERGED,
        replaces=('Чертёжник АР',),
        note='Слияние: один Чертёжник на все дисциплины (функция «чертёж»).',
    ),
    PositionSpec(
        'calculator', 'Расчётчик', POSITION_MERGED,
        replaces=('Расчётчик КР', 'Расчётчик ОВ'),
        note='Слияние: один Расчётчик на все дисциплины (функция «расчёт»).',
    ),
    PositionSpec(
        'reviewer', 'Проверяющий', POSITION_MERGED,
        replaces=('Проверяющий решений', 'Проверяющий расчётов'),
        note='Слияние: один Проверяющий на все дисциплины (функция «проверка»).',
    ),
    PositionSpec('technologist', 'Технолог', POSITION_NEW),
    PositionSpec(
        'automation-engineer', 'Инженер автоматизации и диспетчеризации',
        POSITION_NEW,
    ),
    PositionSpec('spa-engineer', 'Инженер СПА', POSITION_NEW),
    PositionSpec('pos-engineer', 'Инженер ПОС', POSITION_NEW),
    PositionSpec('oos-engineer', 'Инженер ООС', POSITION_NEW),
    PositionSpec('pb-engineer', 'Инженер ПБ', POSITION_NEW),
    PositionSpec('tbe-engineer', 'Инженер ТБЭ', POSITION_NEW),
    PositionSpec('odi-engineer', 'Инженер ОДИ', POSITION_NEW),
    PositionSpec('cost-engineer', 'Инженер-сметчик', POSITION_NEW),
    PositionSpec('gs-engineer', 'Инженер ГС', POSITION_NEW),
    PositionSpec('road-engineer', 'Инженер автомобильных дорог', POSITION_NEW),
    PositionSpec(
        'rail-engineer', 'Инженер железнодорожных путей', POSITION_NEW,
    ),
)

POSITION_BY_CODE: dict[str, PositionSpec] = {p.code: p for p in POSITIONS}
POSITION_CODES: tuple[str, ...] = tuple(p.code for p in POSITIONS)

#: Должности, которых в v2 быть не должно (решение владельца).
FORBIDDEN_POSITION_TITLES = (
    'Инженер линейных объектов',
    'Инженер ИД',
)


# --------------------------------------------------------------------------
# Дисциплины: 37 кодов, 53 пары «дисциплина × стадия»
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class DisciplineSpec:
    code: str
    title: str
    stages: tuple[str, ...]
    leads: tuple[str, ...]
    drawing: str = APPLICABILITY_YES
    calculation: str = APPLICABILITY_YES
    review: str = APPLICABILITY_YES
    linear: bool = False
    handbook_only: bool = False
    note: str = ''

    def applicability(self, function: str) -> str:
        if function in ('development', 'normcontrol'):
            return APPLICABILITY_YES
        if function == 'calculation':
            return self.calculation
        if function == 'drawing':
            return self.drawing
        if function == 'review':
            return self.review
        raise KeyError(f'Неизвестная функция навыка: {function!r}')


_NONE = APPLICABILITY_NONE
_PARTIAL = APPLICABILITY_PARTIAL


DISCIPLINES: tuple[DisciplineSpec, ...] = (
    DisciplineSpec(
        'ПЗ', 'Пояснительная записка', ('PP', 'PD'), ('assistant-gip',),
        drawing=_NONE, calculation=_PARTIAL, review=APPLICABILITY_YES,
    ),
    DisciplineSpec(
        'ПЗУ', 'Схема планировочной организации земельного участка',
        ('PP', 'PD'), ('genplan-engineer',),
    ),
    DisciplineSpec(
        'АР', 'Архитектурные решения', ('PP', 'PD', 'RD'), ('architect',),
    ),
    DisciplineSpec(
        'КР', 'Конструктивные решения', ('PP', 'PD', 'RD'),
        ('structural-engineer',),
    ),
    DisciplineSpec(
        'КЖ', 'Конструкции железобетонные', ('RD',),
        ('structural-engineer',),
    ),
    DisciplineSpec(
        'КМ', 'Конструкции металлические', ('RD',),
        ('structural-engineer',),
    ),
    DisciplineSpec(
        'ЭС', 'Система электроснабжения (подраздел 5.1 ИОС)',
        ('PP', 'PD'), ('eom-engineer',),
    ),
    DisciplineSpec(
        'ВС', 'Система водоснабжения (подраздел 5.2 ИОС)',
        ('PP', 'PD'), ('vk-engineer',),
    ),
    DisciplineSpec(
        'ВО', 'Система водоотведения (подраздел 5.3 ИОС)',
        ('PP', 'PD'), ('vk-engineer',),
    ),
    DisciplineSpec(
        'ОВ', 'Отопление, вентиляция и кондиционирование воздуха, тепловые сети',
        ('PP', 'PD', 'RD'), ('ov-engineer',),
    ),
    DisciplineSpec(
        'СС', 'Сети связи', ('PP', 'PD', 'RD'), ('ss-engineer',),
    ),
    DisciplineSpec(
        'ГС', 'Система газоснабжения', ('PP', 'PD'), ('gs-engineer',),
    ),
    DisciplineSpec(
        'ГСН', 'Наружные газопроводы', ('RD',), ('gs-engineer',),
        linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ГСВ', 'Газоснабжение (внутренние устройства)', ('RD',),
        ('gs-engineer',), linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ТХ', 'Технологические решения', ('PP', 'PD', 'RD'),
        ('technologist',),
    ),
    DisciplineSpec(
        'ПОС', 'Проект организации строительства', ('PD',),
        ('pos-engineer',),
    ),
    DisciplineSpec(
        'ООС', 'Мероприятия по охране окружающей среды', ('PD',),
        ('oos-engineer',), drawing=_PARTIAL, calculation=_PARTIAL,
    ),
    DisciplineSpec(
        'ПБ', 'Мероприятия по обеспечению пожарной безопасности', ('PD',),
        ('pb-engineer',),
    ),
    DisciplineSpec(
        'ТБЭ', 'Требования к обеспечению безопасной эксплуатации объектов '
               'капитального строительства',
        ('PD',), ('tbe-engineer',), drawing=_PARTIAL, calculation=_PARTIAL,
    ),
    DisciplineSpec(
        'ОДИ', 'Мероприятия по обеспечению доступа инвалидов', ('PD',),
        ('odi-engineer',), drawing=_NONE, calculation=_NONE,
    ),
    DisciplineSpec(
        'СМ', 'Смета на строительство, реконструкцию, капитальный ремонт, '
              'снос объекта капитального строительства',
        ('PD',), ('cost-engineer',), drawing=_NONE,
    ),
    DisciplineSpec(
        'ИД', 'Иная документация', ('PD',), ('assistant-gip',),
        drawing=_NONE, calculation=_NONE,
    ),
    DisciplineSpec(
        'ЭОМ', 'Силовое электрооборудование и электрическое освещение '
               '(внутреннее)',
        ('RD',), ('eom-engineer',),
    ),
    DisciplineSpec(
        'ЭВ', 'Линии электропередачи воздушные', ('RD',),
        ('eom-engineer',), linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ЭК', 'Линии электропередачи кабельные', ('RD',),
        ('eom-engineer',), linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ЭН', 'Наружное электроосвещение', ('RD',), ('eom-engineer',),
        linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ВК', 'Внутренние системы водоснабжения и канализации', ('RD',),
        ('vk-engineer',),
    ),
    DisciplineSpec(
        'НВ', 'Наружные сети водоснабжения', ('RD',), ('vk-engineer',),
        linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'НК', 'Наружные сети канализации', ('RD',), ('vk-engineer',),
        linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ТС', 'Тепломеханические решения тепловых сетей', ('RD',),
        ('ov-engineer',), linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'СПА', 'Системы пожарной автоматики', ('RD',), ('spa-engineer',),
    ),
    DisciplineSpec(
        'АК', 'Автоматизация комплексная', ('RD',),
        ('automation-engineer',),
    ),
    DisciplineSpec(
        'ПО', 'Проект полосы отвода', ('PD',), ('genplan-engineer',),
        calculation=_PARTIAL, linear=True,
    ),
    DisciplineSpec(
        'ТКР', 'Технологические и конструктивные решения линейного объекта',
        ('PD',), ('technologist', 'structural-engineer'), linear=True,
    ),
    DisciplineSpec(
        'ЗС', 'Здания, строения и сооружения, входящие в инфраструктуру '
              'линейного объекта',
        ('PD',), ('architect', 'structural-engineer'), linear=True,
    ),
    DisciplineSpec(
        'АД', 'Автомобильные дороги', ('RD',), ('road-engineer',),
        linear=True, handbook_only=True,
    ),
    DisciplineSpec(
        'ПЖ', 'Железнодорожные пути', ('RD',), ('rail-engineer',),
        linear=True, handbook_only=True,
    ),
)

DISCIPLINE_BY_CODE: dict[str, DisciplineSpec] = {
    d.code: d for d in DISCIPLINES
}
DISCIPLINE_CODES: tuple[str, ...] = tuple(d.code for d in DISCIPLINES)
_DISCIPLINE_ORDER = {code: index for index, code in enumerate(DISCIPLINE_CODES)}


# --------------------------------------------------------------------------
# Раздел/папка проекта → дисциплина (алиасы)
# --------------------------------------------------------------------------

#: Коды подразделов ИОС (``storage.domain.project_templates.subsection_code``)
#: и номера подразделов ПП № 87 → дисциплина матрицы.
SUBSECTION_ALIASES: dict[str, tuple[str, ...]] = {
    'ИОС1': ('ЭС',), 'ИОС2': ('ВС',), 'ИОС3': ('ВО',),
    'ИОС4': ('ОВ',), 'ИОС5': ('СС',), 'ИОС6': ('ГС',),
    '5.1': ('ЭС',), '5.2': ('ВС',), '5.3': ('ВО',),
    '5.4': ('ОВ',), '5.5': ('СС',), '5.6': ('ГС',),
}
#: Состав ИОС, когда в проекте есть только родительский раздел ``ИОС``
#: без строк подразделов (легаси-проекты до появления ``ИОС1…ИОС6``).
IOC_DISCIPLINES: tuple[str, ...] = ('ЭС', 'ВС', 'ВО', 'ОВ', 'СС', 'ГС')
#: Коды строк подразделов ИОС (признак «у ИОС есть фактические подразделы»).
IOC_CHILD_CODES = frozenset(
    code for code in SUBSECTION_ALIASES if code.startswith('ИОС')
)
#: Алиасы марок раздела, не совпадающих с кодом дисциплины матрицы.
SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    # Совмещённые наружные сети водоснабжения и канализации (марка В.1).
    'НВК': ('НВ', 'НК'),
    # Силовое электрооборудование / внутреннее освещение входят в ЭОМ.
    'ЭО': ('ЭОМ',),
    'ЭМ': ('ЭОМ',),
    # Архитектурно-строительные решения — агрегирующая марка АР.
    'АС': ('АР',),
}


def _upper(value) -> str:
    return str(value or '').strip().upper()


def resolve_section_disciplines(code, canonical_mark=None) -> tuple[str, ...]:
    """Дисциплины раздела по коду и/или канонической марке.

    Приоритет — ``canonical_mark``, затем ``code``; неизвестный раздел
    возвращает пустой кортеж (в матрице для него нет навыков — резолвер не
    выдаёт чужих дисциплин).
    """
    for raw in (canonical_mark, code):
        key = _upper(raw)
        if not key:
            continue
        if key in DISCIPLINE_BY_CODE:
            return (key,)
        if key in SUBSECTION_ALIASES:
            return SUBSECTION_ALIASES[key]
        if key in SECTION_ALIASES:
            return SECTION_ALIASES[key]
    return ()


@dataclass(frozen=True)
class SectionRef:
    """Ссылка на раздел проекта: код, каноническая марка, родитель, состояние."""

    code: str = ''
    canonical_mark: str | None = None
    parent_code: str | None = None
    state: str = 'active'


def coerce_section_ref(ref) -> SectionRef:
    """Привести строку/объект раздела/словарь к ``SectionRef``."""
    if isinstance(ref, SectionRef):
        return ref
    if isinstance(ref, str):
        return SectionRef(code=ref)
    if isinstance(ref, Mapping):
        return SectionRef(
            code=str(ref.get('code') or ''),
            canonical_mark=ref.get('canonical_mark'),
            parent_code=ref.get('parent_code'),
            state=str(ref.get('state') or 'active'),
        )
    return SectionRef(
        code=str(getattr(ref, 'code', '') or ''),
        canonical_mark=getattr(ref, 'canonical_mark', None),
        parent_code=getattr(ref, 'parent_code', None),
        state=str(getattr(ref, 'state', 'active') or 'active'),
    )


def resolve_project_disciplines(section_refs: Iterable) -> tuple[str, ...]:
    """Дисциплины проекта по фактическим активным разделам (в порядке матрицы).

    * архивные разделы (``state != 'active'``) не учитываются;
    * подраздел ``ИОС1…ИОС6`` даёт свою дисциплину (ЭС/ВС/ВО/ОВ/СС/ГС);
    * родительский ``ИОС`` без активных подразделов разворачивается в те же
      шесть дисциплин; если подразделы есть — они и только они дают состав;
    * служебные разделы (``COMMON``) и разделы вне матрицы дисциплин не дают.
    """
    refs = [coerce_section_ref(ref) for ref in (section_refs or ())]
    active = [ref for ref in refs if ref.state == 'active']
    has_ioc_children = any(
        _upper(ref.parent_code) == 'ИОС' or _upper(ref.code) in IOC_CHILD_CODES
        for ref in active
    )
    found: set[str] = set()
    for ref in active:
        key = _upper(ref.code)
        mark = _upper(ref.canonical_mark)
        if 'ИОС' in (key, mark):
            if not has_ioc_children:
                found.update(IOC_DISCIPLINES)
            continue
        found.update(resolve_section_disciplines(ref.code, ref.canonical_mark))
    return tuple(code for code in DISCIPLINE_CODES if code in found)


# --------------------------------------------------------------------------
# Навыки: генерация кодов и каталога
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SkillSpec:
    code: str
    discipline: str
    stage: str
    function: str
    title: str
    positions: tuple[str, ...]
    applicability: str
    linear: bool = False

    @property
    def leading(self) -> bool:
        return self.function == 'development'


def skill_code(discipline: str, stage: str, function: str) -> str:
    """Код навыка ``{дисциплина}-{стадия}-{функция}``."""
    return f'{discipline}-{stage}-{function}'


def _iter_skills():
    for discipline in DISCIPLINES:
        for stage in discipline.stages:
            for function in FUNCTIONS:
                applicability = discipline.applicability(function)
                if applicability == APPLICABILITY_NONE:
                    continue
                if function == 'development':
                    positions = discipline.leads
                else:
                    positions = (FUNCTION_ROLE_POSITIONS[function],)
                yield SkillSpec(
                    code=skill_code(discipline.code, stage, function),
                    discipline=discipline.code,
                    stage=stage,
                    function=function,
                    title=(
                        f'{FUNCTION_TITLES[function]} — {discipline.code} '
                        f'({STAGE_LABELS[stage]})'
                    ),
                    positions=positions,
                    applicability=applicability,
                    linear=discipline.linear,
                )


SKILLS: tuple[SkillSpec, ...] = tuple(_iter_skills())
SKILL_BY_CODE: dict[str, SkillSpec] = {s.code: s for s in SKILLS}
SKILL_CODES: tuple[str, ...] = tuple(s.code for s in SKILLS)


def normalize_stage(stage) -> str:
    """Канонический код стадии (``PP``/``PD``/``RD``); иначе ``ValueError``."""
    key = _upper(stage)
    if not key:
        raise ValueError('Стадия проекта не задана.')
    resolved = _STAGE_ALIASES.get(key, key)
    if resolved not in STAGES:
        raise ValueError(
            f'Неизвестная стадия проекта: {stage!r} '
            '(допустимы: PP, PD, RD; legacy-алиас P → PD).'
        )
    return resolved


def available_skill_codes(stage, section_refs: Iterable) -> tuple[str, ...]:
    """Коды всех навыков матрицы, доступных проекту: дисциплины × стадия."""
    stage_code = normalize_stage(stage)
    disciplines = set(resolve_project_disciplines(section_refs))
    return tuple(
        spec.code for spec in SKILLS
        if spec.stage == stage_code and spec.discipline in disciplines
    )


@dataclass(frozen=True)
class SkillMatch:
    """Навык, релевантный должности в контексте проекта."""

    code: str
    discipline: str
    stage: str
    function: str
    title: str
    applicability: str
    positions: tuple[str, ...]
    leading: bool = False
    linear: bool = False


def resolve_skills(
    position_code: str,
    stage,
    section_refs: Iterable,
    *,
    granted_skill_codes: Iterable[str] | None = None,
) -> tuple[SkillMatch, ...]:
    """Чистый резолвер: должность + стадия + разделы проекта → навыки.

    * навык берётся из матрицы: дисциплина входит в дисциплины активных
      разделов проекта, стадия совпадает, функция применима (не ``none``);
    * должность должна быть назначена навыку: для разработки — ведущая
      должность дисциплины (``leads``), для остальных функций — ролевая
      (``FUNCTION_ROLE_POSITIONS``);
    * ``granted_skill_codes`` — коды, реально выданные и аттестованные
      (активные выдачи). ``None`` — без фильтра по выдачам (матричный
      резолвер); пустое множество — ни одного навыка (допуск закрыт).
    * должность принимается в любой форме кода: канонический slug v2 или
      прод-код kept-должности (алиас ``position_aliases``).
    """
    from institute.domain.position_aliases import canonical_position_code

    position_code = canonical_position_code(position_code)
    stage_code = normalize_stage(stage)
    disciplines = set(resolve_project_disciplines(section_refs))
    granted = (
        None if granted_skill_codes is None
        else {str(code) for code in granted_skill_codes}
    )
    matches: list[SkillMatch] = []
    for spec in SKILLS:
        if spec.stage != stage_code or spec.discipline not in disciplines:
            continue
        if position_code not in spec.positions:
            continue
        if granted is not None and spec.code not in granted:
            continue
        matches.append(SkillMatch(
            code=spec.code,
            discipline=spec.discipline,
            stage=spec.stage,
            function=spec.function,
            title=spec.title,
            applicability=spec.applicability,
            positions=spec.positions,
            leading=spec.leading,
            linear=spec.linear,
        ))
    return tuple(matches)


def discipline_order(code: str) -> int:
    return _DISCIPLINE_ORDER.get(code, len(_DISCIPLINE_ORDER))


# --------------------------------------------------------------------------
# Самопроверка матрицы (вызывается тестами и генератором)
# --------------------------------------------------------------------------

def validate_matrix() -> list[str]:
    """Вернуть список нарушений целостности матрицы (пусто — матрица цела)."""
    problems: list[str] = []
    seen_positions: set[str] = set()
    for position in POSITIONS:
        if not position.code or not position.title:
            problems.append(f'Должность без кода/названия: {position!r}')
        if position.code in seen_positions:
            problems.append(f'Повтор кода должности: {position.code}')
        seen_positions.add(position.code)
        if position.origin not in (
            POSITION_KEPT, POSITION_RENAMED, POSITION_MERGED, POSITION_NEW,
        ):
            problems.append(
                f'Должность {position.code}: неизвестное происхождение '
                f'{position.origin!r}'
            )
        for replaced in position.replaces:
            if not replaced.strip():
                problems.append(
                    f'Должность {position.code}: пустое заменяемое название'
                )
    titles = {p.title for p in POSITIONS}
    for forbidden in FORBIDDEN_POSITION_TITLES:
        if forbidden in titles:
            problems.append(f'Запрещённая должность v2 присутствует: {forbidden}')

    seen_disciplines: set[str] = set()
    for discipline in DISCIPLINES:
        if not discipline.code or not discipline.title:
            problems.append(f'Дисциплина без кода/названия: {discipline!r}')
        if discipline.code in seen_disciplines:
            problems.append(f'Повтор кода дисциплины: {discipline.code}')
        seen_disciplines.add(discipline.code)
        if not discipline.stages:
            problems.append(f'Дисциплина {discipline.code}: нет стадий')
        for stage in discipline.stages:
            if stage not in STAGES:
                problems.append(
                    f'Дисциплина {discipline.code}: неизвестная стадия {stage!r}'
                )
            if discipline.handbook_only and stage != 'RD':
                problems.append(
                    f'Дисциплина {discipline.code}: справочная линейная марка '
                    f'РД не может быть на стадии {stage}'
                )
        if not discipline.leads:
            problems.append(f'Дисциплина {discipline.code}: нет ведущей должности')
        for lead in discipline.leads:
            if lead not in POSITION_BY_CODE:
                problems.append(
                    f'Дисциплина {discipline.code}: ведущая должность '
                    f'{lead!r} отсутствует в POSITIONS'
                )
        for function in ('drawing', 'calculation', 'review'):
            value = getattr(discipline, function)
            if value not in APPLICABILITY_VALUES:
                problems.append(
                    f'Дисциплина {discipline.code}: применимость {function} = '
                    f'{value!r} вне {APPLICABILITY_VALUES}'
                )
        for function, role_position in FUNCTION_ROLE_POSITIONS.items():
            if role_position not in POSITION_BY_CODE:
                problems.append(
                    f'Функция {function}: должность {role_position!r} '
                    'отсутствует в POSITIONS'
                )

    position_codes = set(POSITION_CODES)
    for spec in SKILLS:
        if spec.code != skill_code(spec.discipline, spec.stage, spec.function):
            problems.append(f'Навык {spec.code}: код не по схеме')
        if len(spec.code) > 64:
            problems.append(f'Навык {spec.code}: код длиннее 64 символов')
        if not spec.positions:
            problems.append(f'Навык {spec.code}: нет должности-исполнителя')
        for position in spec.positions:
            if position not in position_codes:
                problems.append(
                    f'Навык {spec.code}: должность {position!r} отсутствует'
                )
        if spec.function in FUNCTION_ROLE_POSITIONS:
            if spec.positions != (FUNCTION_ROLE_POSITIONS[spec.function],):
                problems.append(
                    f'Навык {spec.code}: неверная должность функции '
                    f'{spec.function}'
                )
    if len(SKILL_BY_CODE) != len(SKILLS):
        problems.append('Коды навыков матрицы не уникальны')
    return problems
