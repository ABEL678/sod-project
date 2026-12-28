"""Генератор и валидатор конфигурации реестра института v2 (волна 1).

Документ совместим с импортёром ``institute_seed`` (``institute.domain.services.seed``):
верхний уровень — ``version``, ``meta``, ``notes``, ``positions``, ``skills``,
``grants``; должности и навыки проходят те же инварианты И1–И8
(``validate_position`` / ``validate_skill``).

Состав документа v2 (по умолчанию):

* должности — новые (12), объединённые (3: Чертёжник, Расчётчик, Проверяющий)
  и переименованная (Конструктор КР/КЖ/КМ); 12 сохранённых должностей в файл
  не попадают — они уже в реестре и seed-импорт сверил бы их поле в поле;
* навыки — все 258 навыков матрицы (``agent_skills.SKILLS``) версии 1 в
  статусе ``draft``: базовый промпт функции + профиль «дисциплина × стадия»;
* выдачи (``grants``) — пусто: аттестация навыков остаётся за человеком.

Политика должности (модель, лимиты И8, инструменты, полномочия) — ПРОЕКТ
волны 2 (``PROPOSAL_*``). Решение владельца (26.12.2026): приоритетная модель
агентов v2 — ``GigaChat-4-708B-A41`` (доступна на Cloud.ru в тестовом
бесплатном режиме), резервная — прежняя ``GigaChat-2-Max``; лимиты 150.00 /
1800 с / 3 — не выше аналогов прод-реестра. Инструменты и полномочия не
выданы (``tools=[]``, ``propose_artifacts=[]`` — fail-closed: доступа нет).
Статус политики остаётся ``proposal``: ждёт финального утверждения владельцем;
в прод YAML не импортируется. Валидатор по-прежнему распознаёт саму заглушку
``policy-pending`` (счётчик ``policy_pending`` и предупреждение) — если кто-то
вернёт её в файл.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from institute.domain import agent_prompts_v2 as prompts
from institute.domain import agent_tools
from institute.domain import research_cards_v2 as research
from institute.domain import agent_skills as matrix
from institute.domain.invariant_config import (
    PositionConfig,
    SkillConfig,
    SkillStepConfig,
    validate_position,
    validate_skill,
)

REGISTRY_VERSION = 2
DRAFT_OWNER = prompts.OWNER_PENDING
POSITION_DEPARTMENT = 'Институт'
#: Сентинел старой заглушки политики: валидатор распознаёт его и предупреждает.
POLICY_PENDING_MODEL = 'policy-pending'
#: Проект политики должностей v2 (волна 2). Решение владельца (26.12.2026):
#: приоритетная модель — GigaChat-4-708B-A41 (Cloud.ru, тестовый бесплатный
#: режим), резервная — прежняя GigaChat-2-Max. Ждёт финального утверждения
#: владельца; в прод не импортируется (design D5/волна 2).
PROPOSAL_PRIMARY_MODEL = 'GigaChat-4-708B-A41'
PROPOSAL_FALLBACK_MODEL = 'GigaChat-2-Max'
PROPOSAL_TASK_COST_LIMIT = '150.00'
PROPOSAL_TASK_TIME_LIMIT_SECONDS = 1800
PROPOSAL_PARALLEL_TASKS = 3
#: Инструменты — минимальные allowlist-наборы по должностям (волна 4, только
#: реальные адаптеры); полномочия (propose_artifacts) остаются пустыми.
PROPOSAL_TOOLS: tuple[str, ...] = agent_tools.GRANTED_TOOL_NAMES
PROPOSAL_ARTIFACTS: tuple[str, ...] = ()

_ALLOWED_TOP_KEYS = frozenset({
    'positions', 'skills', 'grants', 'meta', 'notes', 'version',
})
_SLUG_RE = re.compile(r'^[a-z][a-z0-9]*(-[a-z0-9]+)*$')
_SKILL_CODE_RE = re.compile(
    r'^[А-ЯЁA-Z0-9]+-(PP|PD|RD)-(development|calculation|drawing|normcontrol|review)$'
)

#: Базовые промпты пяти функций (черновики волны 4, наполнены Институтом;
#: владелец-человек и eval_ref ожидаются — см. ``agent_prompts_v2``).
FUNCTION_BASE_PROMPTS = prompts.FUNCTION_BASE_PROMPTS

FUNCTION_INPUTS = {
    'development': ('project_assignment', 'source_data', 'section_documents'),
    'calculation': ('project_assignment', 'source_data', 'design_scheme'),
    'drawing': ('section_artifact', 'calculation_note'),
    'normcontrol': ('section_artifact', 'drawing_set'),
    'review': ('section_artifact', 'calculation_note', 'drawing_set'),
}
FUNCTION_OUTPUTS = {
    'development': ('section_artifact',),
    'calculation': ('calculation_note',),
    'drawing': ('drawing_set',),
    'normcontrol': ('normcontrol_findings',),
    'review': ('review_findings',),
}
FUNCTION_ACCEPTANCE = {
    'development': ('norm_compliance', 'traceability_to_assignment'),
    'calculation': ('methodology_fixed', 'result_verifiable'),
    'drawing': ('gost_formatting', 'consistency_with_calculation'),
    'normcontrol': ('citation_full', 'norm_reference'),
    'review': ('citation_full', 'abstention_on_insufficient_data'),
}
_CITATION_FUNCTIONS = ('normcontrol', 'review')


# --------------------------------------------------------------------------
# Генерация
# --------------------------------------------------------------------------

def seed_positions() -> tuple[matrix.PositionSpec, ...]:
    """Должности, попадающие в seed-файл v2: новые, объединённые, переименованные."""
    return tuple(
        p for p in matrix.POSITIONS if p.origin != matrix.POSITION_KEPT
    )


def build_position_entry(spec: matrix.PositionSpec) -> dict:
    """Запись должности для ``institute_seed`` (политика — проект волны 2)."""
    origin_note = {
        matrix.POSITION_NEW: 'новая должность v2',
        matrix.POSITION_MERGED: 'объединённая должность v2',
        matrix.POSITION_RENAMED: 'переименованная должность v2',
    }.get(spec.origin, spec.origin)
    note_parts = [f'Реестр института v2, волна 1: {origin_note}.']
    if spec.replaces:
        note_parts.append(f'Заменяет: {", ".join(spec.replaces)}.')
    if spec.note:
        note_parts.append(spec.note)
    tools = list(agent_tools.POSITION_TOOLS.get(spec.code, ()))
    note_parts.append(
        'Политика должности — проект v2 (волны 2 и 4): модели и лимиты И8 '
        'требуют подтверждения владельца; инструменты — минимальный allowlist '
        f'по функции должности ({", ".join(tools) or "пусто — fail-closed"}); '
        'адаптеров норм/CAD/Office нет, http_request не выдаётся; полномочия '
        'пусты (агент только предлагает результат); навыки не выданы '
        '(аттестация — человек); в прод не импортировано.'
    )
    return {
        'code': spec.code,
        'title': spec.title,
        'department': POSITION_DEPARTMENT,
        'status': 'active',
        'primary_model': PROPOSAL_PRIMARY_MODEL,
        'fallback_model': PROPOSAL_FALLBACK_MODEL,
        'propose_artifacts': list(PROPOSAL_ARTIFACTS),
        'tools': tools,
        'task_cost_limit': PROPOSAL_TASK_COST_LIMIT,
        'task_time_limit_seconds': PROPOSAL_TASK_TIME_LIMIT_SECONDS,
        'parallel_tasks': PROPOSAL_PARALLEL_TASKS,
        'memory_personal': False,
        'memory_department': '',
        'notes': ' '.join(note_parts),
    }


def build_skill_entry(spec: matrix.SkillSpec) -> dict:
    """Запись навыка (версия 1, draft): промпт из исследовательской карточки.

    Тексты (``description``, ``inputs``/``outputs``, ``acceptance_criteria``,
    ``citation_rules``/``abstention_rules``) наполнены реальным содержанием
    карточки ``institute/data/research_v2/cards/<code>.yaml``; статус остаётся
    ``draft``, ``grants`` пусты, владелец и ``eval_ref`` — «ожидает человека».
    Нормативные ориентиры карточки (все с ``TODO: проверить``) в промпте
    помечены как НЕ подтверждённые; в ``research`` — метаданные для владельца.
    """
    card = research.load_cards().get(spec.code)
    if card is None:
        raise KeyError(f'Нет исследовательской карточки для навыка {spec.code}')
    description = prompts.build_skill_description(spec)
    card_file = research.card_file_by_code().get(spec.code, f'{spec.code}.yaml')
    norms = [item for item in (card.get('norms') or []) if isinstance(item, dict)]
    unverified_norms = sum(
        1 for item in norms if prompts._norm_is_unverified(item)
    )
    requested_tools = prompts._clean_list(card.get('tools'))
    allowed_tools = [
        name for name in requested_tools
        if any(name in agent_tools.POSITION_TOOLS.get(code, ()) for code in spec.positions)
    ]
    adapter_needed = [name for name in requested_tools if name not in allowed_tools]
    return {
        'code': spec.code,
        'title': spec.title,
        'version': 1,
        'status': 'draft',
        'owner': DRAFT_OWNER,
        'description': description,
        'changelog': (
            'v1: черновик v2 (матрица института); промпт навыка наполнен из '
            f'исследовательской карточки {spec.code} '
            f'(institute/data/research_v2/cards/{card_file}): роль и границы, '
            'входы/выходы, метод, чек-лист, критерии приёмки, цитирование и '
            'воздержание; нормативные ориентиры помечены «TODO: проверить» и '
            'НЕ являются подтверждёнными; статус draft, не аттестован; '
            'владелец-человек и eval_ref ожидают человека — D-08/S-43a, И6'
        ),
        # eval_ref заполняет только человек при утверждении (approve_skill, И6);
        # «ожидает человека» отмечено в changelog и owner.
        'eval_ref': '',
        'inputs': (
            prompts._clean_list(card.get('inputs'))
            or list(FUNCTION_INPUTS[spec.function])
        ),
        'outputs': (
            prompts._clean_list(card.get('outputs'))
            or list(FUNCTION_OUTPUTS[spec.function])
        ),
        'acceptance_criteria': (
            prompts._clean_list(card.get('acceptance_criteria'))
            or list(FUNCTION_ACCEPTANCE[spec.function])
        ),
        'citation_rules': {
            'mode': 'verbatim',
            'rules': prompts._clean_list(card.get('citation_rules')),
        },
        'abstention_rules': {
            'default': 'insufficient_data',
            'rules': prompts._clean_list(card.get('abstention_rules')),
        },
        'steps': [{
            'step_id': 's1',
            'order': 0,
            'kind': 'llm',
            'prompt_ref': f'{spec.code}/s1-v1',
            'tools': [],
            'requires_citations': spec.function in _CITATION_FUNCTIONS,
            'description': (
                f'Черновик промпта функции «{matrix.FUNCTION_TITLES[spec.function]}» '
                f'({spec.discipline} / {spec.stage}), наполнен из '
                f'исследовательской карточки {spec.code}: роль, границы, '
                'входы/выходы, метод, чек-лист, критерии приёмки, '
                'цитирование, воздержание и эскалация человеку; ждёт '
                'владельца-человека (D-08/S-43a) и eval_ref.'
            ),
        }],
        # Метаданные матрицы — для ревью и трассировки; institute_seed их
        # игнорирует (читает только известные поля записи).
        'discipline': spec.discipline,
        'stage': spec.stage,
        'function': spec.function,
        'positions': list(spec.positions),
        'applicability': spec.applicability,
        'linear': spec.linear,
        # Метаданные исследования — для владельца и аудита; institute_seed
        # читает только известные поля записи и их игнорирует.
        'research': {
            'card': f'institute/data/research_v2/cards/{card_file}',
            'schema_version': str(card.get('schema_version') or ''),
            'readiness': str(card.get('readiness') or 'draft'),
            'needs_owner_review': bool(card.get('needs_owner_review', True)),
            'purpose': str(card.get('purpose') or ''),
            'scope_boundaries': str(card.get('scope_boundaries') or ''),
            'checklist': prompts._clean_list(card.get('checklist')),
            'method': prompts._clean_list(card.get('method')),
            'tools_requested': requested_tools,
            'tools_allowed_by_policy': allowed_tools,
            'tools_adapter_needed': adapter_needed,
            'tools_policy_note': (
                'Фактически доступны только инструменты allowlist должности по '
                'политике v2 (search_project_documents — у должностей с '
                'навыками; calculator — только calculator/cost-engineer); '
                'прочие заявленные карточкой инструменты не выданы — нужен '
                'адаптер.'
            ),
            'norms_total': len(norms),
            'norms_unverified_todo': unverified_norms,
            'norms_status': 'unverified_landmarks_todo',
            'norms_note': (
                'Нормативные пункты карточки помечены «TODO: проверить пункт» '
                'и статусом «реквизиты/редакция требуют проверки перед '
                'применением»; в промпте они подаются только как ориентиры, '
                'подлежащие проверке, не как подтверждённые нормы.'
            ),
            'gaps': prompts._clean_list(card.get('gaps')),
            'sources_count': len(card.get('sources') or []),
            'examples_count': len(card.get('examples') or []),
            'generated_at': str(card.get('generated_at') or ''),
        },
    }


def build_registry_document(*, include_all_positions: bool = False) -> dict:
    """Собрать seed-совместимый документ реестра v2 (детерминированно)."""
    positions = (
        matrix.POSITIONS if include_all_positions else seed_positions()
    )
    return {
        'version': REGISTRY_VERSION,
        'meta': {
            'name': 'institute-agent-skills-v2',
            'wave': 4,
            'source': 'institute.domain.agent_skills (матрица v2, утв. владельцем)',
            'generated_by': 'manage.py institute_registry_v2 generate',
            'stages': list(matrix.STAGES),
            'functions': list(matrix.FUNCTIONS),
            'positions_total': len(matrix.POSITIONS),
            'positions_in_file': len(positions),
            'positions_new': sum(
                1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_NEW
            ),
            'positions_merged': sum(
                1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_MERGED
            ),
            'positions_renamed': sum(
                1 for p in matrix.POSITIONS if p.origin == matrix.POSITION_RENAMED
            ),
            'skills_total': len(matrix.SKILLS),
            'grants': 0,
            'policy_pending_positions': 0,
            'policy_status': 'proposal',
            'policy_proposal': {
                'primary_model': PROPOSAL_PRIMARY_MODEL,
                'fallback_model': PROPOSAL_FALLBACK_MODEL,
                'task_cost_limit': PROPOSAL_TASK_COST_LIMIT,
                'task_time_limit_seconds': PROPOSAL_TASK_TIME_LIMIT_SECONDS,
                'parallel_tasks': PROPOSAL_PARALLEL_TASKS,
                'tools': list(PROPOSAL_TOOLS),
                'tools_by_position': {
                    code: list(tools)
                    for code, tools in agent_tools.POSITION_TOOLS.items()
                },
                'tools_note': (
                    'Минимальные allowlist-наборы: search_project_documents — '
                    'чтение документов проекта; calculator — расчётчик и '
                    'сметчик; адаптеров норм/CAD/Office нет, http_request не '
                    'выдаётся; неизвестные имена отбрасываются (fail-closed).'
                ),
                'propose_artifacts': list(PROPOSAL_ARTIFACTS),
                'note': (
                    'Проект политики волны 2: требует подтверждения владельца; '
                    'в прод не импортировать до утверждения.'
                ),
            },
            'draft_only': True,
            'prompts_status': 'draft',
            'prompts_owner': 'pending_human',
            'eval_ref': 'pending_human',
            'prompts_source': (
                'исследовательские карточки института v2: '
                'institute/data/research_v2/cards/*.yaml (258 шт., read-only)'
            ),
            'prompts_source_cards': len(research.load_cards()),
            'prompts_norms_status': 'unverified_landmarks_todo',
        },
        'notes': [
            'Черновик реестра института v2 (волна 1; политика — проект волны 2). Должности: новые, '
            'объединённые и переименованная; сохранённые должности v2 в файл '
            'не входят — они уже в реестре.',
            'Политика должностей — ПРОЕКТ волн 2 и 4: приоритетная модель '
            'GigaChat-4-708B-A41 (решение владельца; доступна на Cloud.ru в '
            'тестовом бесплатном режиме), резервная — GigaChat-2-Max; лимиты '
            '150.00 / 1800 с / 3 (не выше действующих аналогов '
            'прод-реестра); инструменты — минимальный allowlist по функции '
            'должности (search_project_documents — чтение проекта, calculator — '
            'расчётчик и сметчик; пусто — fail-closed), полномочия не выданы. '
            'Требует финального подтверждения владельца — до '
            'утверждения импортировать в прод нельзя.',
            'Навыки — только черновики (draft) версии 1: промпт каждого из '
            '258 навыков наполнен из исследовательской карточки '
            '(institute/data/research_v2/cards/<code>.yaml): роль и границы, '
            'входы/выходы, пошаговый метод, чек-лист, критерии приёмки, '
            'правила цитирования и воздержания («недостаточно данных», '
            'эскалация человеку), инструменты по политике должности; выдачи '
            'не создаются.',
            'Нормативные ориентиры из карточек помечены «TODO: проверить '
            'пункт» / «реквизиты/редакция требуют проверки перед '
            'применением»: в промпте они подаются ТОЛЬКО как ориентиры, '
            'подлежащие проверке по актуальным редакциям, НЕ как '
            'подтверждённые нормы; полный перечень пробелов — GAPS.md, '
            'источников — SOURCES.md в institute/data/research_v2/.',
            'Промпты — черновики волны 4: владелец-человек (D-08/S-43a) и '
            'eval_ref ожидаются; аттестация и утверждение — только человек '
            '(И6). Наполнение из открытых источников требует проверки '
            'владельцами (readiness: draft, needs_owner_review: true).',
        ],
        'positions': [build_position_entry(p) for p in positions],
        'skills': [build_skill_entry(s) for s in matrix.SKILLS],
        'grants': [],
    }


# --------------------------------------------------------------------------
# Валидация
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class RegistryValidation:
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    positions: int = 0
    skills: int = 0
    grants: int = 0
    policy_pending: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        state = 'ok' if self.ok else f'ошибок: {len(self.errors)}'
        return (
            f'{state}; должностей: {self.positions} '
            f'(заглушек политики: {self.policy_pending}); '
            f'навыков: {self.skills}; выдач: {self.grants}; '
            f'предупреждений: {len(self.warnings)}'
        )


def _as_decimal(value):
    if value is None or value == '':
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _validate_position_entry(entry, index: int, errors: list[str]) -> int:
    """Проверить запись должности; вернуть 1, если политика — заглушка."""
    if not isinstance(entry, dict):
        errors.append(f'positions[{index}]: запись не объект')
        return 0
    code = str(entry.get('code') or '').strip()
    if not code:
        errors.append(f'positions[{index}]: нет кода')
        return 0
    if not _SLUG_RE.match(code):
        errors.append(
            f'Должность {code}: код не slug (латиница/цифры/дефис)'
        )
    if not str(entry.get('title') or '').strip():
        errors.append(f'Должность {code}: пустое название')
    config = PositionConfig(
        code=code,
        status=str(entry.get('status') or ''),
        primary_model=str(entry.get('primary_model') or ''),
        fallback_model=str(entry.get('fallback_model') or ''),
        change_status='none',
        propose_artifacts=tuple(entry.get('propose_artifacts') or ()),
        tools=tuple(entry.get('tools') or ()),
        task_cost_limit=_as_decimal(entry.get('task_cost_limit')),
        task_time_limit_seconds=entry.get('task_time_limit_seconds'),
        parallel_tasks=entry.get('parallel_tasks'),
    )
    for violation in validate_position(config):
        errors.append(f'Должность {code}: [{violation.code}] {violation.message}')
    for message in agent_tools.validate_position_tools(
        code, entry.get('tools') if isinstance(entry.get('tools'), list) else [],
    ):
        errors.append(message)
    pending = 0
    if config.primary_model == POLICY_PENDING_MODEL:
        pending = 1
    elif config.primary_model:
        pending = 0
    return pending


def _validate_skill_entry(entry, index: int, errors: list[str]) -> None:
    if not isinstance(entry, dict):
        errors.append(f'skills[{index}]: запись не объект')
        return
    code = str(entry.get('code') or '').strip()
    if not code:
        errors.append(f'skills[{index}]: нет кода')
        return
    spec = matrix.SKILL_BY_CODE.get(code)
    if spec is None:
        errors.append(f'Навык {code}: кода нет в матрице v2')
    if not _SKILL_CODE_RE.match(code):
        errors.append(f'Навык {code}: код не по схеме {{дисциплина}}-{{стадия}}-{{функция}}')
    version = entry.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        errors.append(f'Навык {code}: версия должна быть целым числом (v1)')
        version = 0
    if version != 1:
        errors.append(f'Навык {code}: реестр v2 генерирует только версию 1')
    if str(entry.get('status') or '') != 'draft':
        errors.append(f'Навык {code}: статус должен быть draft')
    if not str(entry.get('owner') or '').strip():
        errors.append(f'Навык {code}: не указан владелец (owner)')
    if not str(entry.get('description') or '').strip():
        errors.append(f'Навык {code}: пустое описание (базовый промпт функции)')
    steps = entry.get('steps') or []
    if not isinstance(steps, list) or not steps:
        errors.append(f'Навык {code}: нет шагов')
        steps = []
    step_configs = []
    for step in steps:
        if not isinstance(step, dict):
            errors.append(f'Навык {code}: шаг не объект')
            continue
        step_configs.append(SkillStepConfig(
            step_id=str(step.get('step_id') or ''),
            kind=str(step.get('kind') or ''),
            action=str(step.get('action') or ''),
            prompt_ref=str(step.get('prompt_ref') or ''),
            tools=tuple(step.get('tools') or ()),
            requires_citations=bool(step.get('requires_citations', False)),
        ))
    if spec is not None:
        for step in steps:
            if not isinstance(step, dict):
                continue
            for message in agent_tools.validate_skill_step_tools(
                spec.positions, step.get('tools') or (),
            ):
                errors.append(
                    f'Навык {code}: шаг {step.get("step_id") or "?"}: {message}'
                )
    if step_configs and not step_configs[0].prompt_ref:
        errors.append(f'Навык {code}: модельный шаг без prompt_ref (заготовка)')
    config = SkillConfig(
        code=code,
        version=version,
        status=str(entry.get('status') or ''),
        owner=str(entry.get('owner') or ''),
        eval_ref=str(entry.get('eval_ref') or ''),
        steps=tuple(step_configs),
    )
    for violation in validate_skill(config):
        errors.append(f'Навык {code}: [{violation.code}] {violation.message}')
    if spec is None:
        return
    if str(entry.get('discipline') or '') != spec.discipline:
        errors.append(f'Навык {code}: discipline не совпадает с матрицей')
    if str(entry.get('stage') or '') != spec.stage:
        errors.append(f'Навык {code}: stage не совпадает с матрицей')
    if str(entry.get('function') or '') != spec.function:
        errors.append(f'Навык {code}: function не совпадает с матрицей')
    if list(entry.get('positions') or ()) != list(spec.positions):
        errors.append(f'Навык {code}: positions не совпадают с матрицей')
    if str(entry.get('applicability') or '') != spec.applicability:
        errors.append(f'Навык {code}: applicability не совпадает с матрицей')
    if str(entry.get('title') or '') != spec.title:
        errors.append(f'Навык {code}: title не совпадает с матрицей')


def validate_registry_document(doc) -> RegistryValidation:
    """Полная проверка seed-документа реестра v2 (структура + инварианты)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(doc, dict):
        return RegistryValidation(errors=('Корень документа должен быть объектом.',))
    unknown = set(doc) - _ALLOWED_TOP_KEYS
    if unknown:
        errors.append(
            f'Неизвестные разделы верхнего уровня: {sorted(unknown)}'
        )
    if doc.get('version') != REGISTRY_VERSION:
        errors.append(f'version должен быть {REGISTRY_VERSION}')

    positions = doc.get('positions')
    if not isinstance(positions, list):
        errors.append('positions должен быть списком')
        positions = []
    seen_positions: set[str] = set()
    policy_pending = 0
    for index, entry in enumerate(positions):
        code = (
            str(entry.get('code') or '').strip()
            if isinstance(entry, dict) else ''
        )
        if code and code in seen_positions:
            errors.append(f'Должность {code}: повтор кода')
        if code:
            seen_positions.add(code)
        pending = _validate_position_entry(entry, index, errors)
        if pending:
            policy_pending += 1
    non_kept = {p.code for p in seed_positions()}
    missing_positions = sorted(non_kept - seen_positions)
    if missing_positions:
        errors.append(
            f'В файле нет обязательных должностей v2: {missing_positions}'
        )
    unknown_positions = sorted(seen_positions - set(matrix.POSITION_CODES))
    if unknown_positions:
        errors.append(f'Должности вне матрицы v2: {unknown_positions}')

    skills = doc.get('skills')
    if not isinstance(skills, list):
        errors.append('skills должен быть списком')
        skills = []
    seen_skills: set[str] = set()
    for index, entry in enumerate(skills):
        code = (
            str(entry.get('code') or '').strip()
            if isinstance(entry, dict) else ''
        )
        if code and code in seen_skills:
            errors.append(f'Навык {code}: повтор кода')
        if code:
            seen_skills.add(code)
        _validate_skill_entry(entry, index, errors)
    matrix_codes = set(matrix.SKILL_CODES)
    missing_skills = sorted(matrix_codes - seen_skills)
    extra_skills = sorted(seen_skills - matrix_codes)
    if missing_skills:
        errors.append(
            f'Нет навыков матрицы v2: {len(missing_skills)} '
            f'(например, {missing_skills[:3]})'
        )
    if extra_skills:
        errors.append(
            f'Навыки вне матрицы v2: {len(extra_skills)} '
            f'(например, {extra_skills[:3]})'
        )

    grants = doc.get('grants')
    if not isinstance(grants, list):
        errors.append('grants должен быть списком')
        grants = []
    if grants:
        errors.append(
            'Реестр v2 не создаёт выдач: grants должен быть пустым '
            '(аттестация — человек)'
        )

    if policy_pending:
        warnings.append(
            f'{policy_pending} должностей с заглушками политики '
            f'(primary_model={POLICY_PENDING_MODEL!r}, лимиты И8): до решения '
            'владельца импорт в прод запрещён'
        )
    return RegistryValidation(
        errors=tuple(errors),
        warnings=tuple(warnings),
        positions=len(positions),
        skills=len(skills),
        grants=len(grants),
        policy_pending=policy_pending,
    )
