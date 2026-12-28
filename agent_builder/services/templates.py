"""Встроенные шаблоны графов (единый загрузчик для К7 и страниц СОД).

Единственный источник данных для глобальных файловых шаблонов — библиотека
шаблонов острова ``frontend/agent-builder-editor/src/templates/data/*.json``
(её же проверяет ``agent_builder/tests/test_template_library.py``). Сервер
читает файлы на чтении и отдаёт их как глобальные шаблоны (``builtin: true``);
моделей «шаблон компании» в СОД нет — собственных шаблонов компании загрузчик
не выдумывает и чужих данных не отдаёт. Недоступный каталог шаблонов
деградирует до пустого списка с предупреждением в лог.

Волна 2 ``institute-agent-skills``: к трём файловым builtin-шаблонам
добавляются шаблоны должностей института — по одному на должность-исполнителя
навыков матрицы v2 (должности с навыками; должности без навыков шаблона не
получают). id — ``institute:<position_code>``, метаданные (``metadata``):
``position_code``, ``title``, ``origin``, ``functions``, ``disciplines``,
``stages``, ``catalog_url``. Граф — валидный workflow ``start → llm → end``:
LLM-узел с роль-промптом должности (модель — ``PROPOSAL_PRIMARY_MODEL``,
``GigaChat-4-708B-A41``; резерв политики — ``GigaChat-2-Max``), без инструментов (allowlist должности пуст — fail-closed),
без guardrail/HITL: опасных действий и инструментов в шаблоне нет. Контракт
ответа К7 не меняется (тот же список карточек); существующие три
builtin-шаблона остаются.

Модуль вынесен из ``external_api/k7_templates.py`` (волна 7): страница
«Графы агентов» и внешний К7 API используют один и тот же загрузчик.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from django.conf import settings
from django.urls import reverse

from institute.domain import agent_registry
from institute.domain import agent_skills as matrix

__all__ = [
    'builtin_templates',
    'institute_templates',
    'position_template',
    'institute_position_code_for_document',
]

logger = logging.getLogger(__name__)

_TEMPLATES_DIR = (
    Path(settings.BASE_DIR) / 'frontend' / 'agent-builder-editor' / 'src' / 'templates' / 'data'
)

#: Префикс id шаблонов должностей института (волна 2).
INSTITUTE_TEMPLATE_PREFIX = 'institute:'
#: Лимиты узлов/графа шаблона должности — как у файловых workflow-шаблонов.
_NODE_LIMITS = {
    'max_steps': 20,
    'max_tokens': 20000,
    'timeout_ms': 60000,
    'retries': 1,
}
_GRAPH_SETTINGS = {
    **_NODE_LIMITS,
    'max_handoffs': 5,
    'max_cost': None,
    'stop_rule': None,
}


def _position_skills(position_code: str) -> tuple:
    """Навыки матрицы, назначенные должности (порядок матрицы)."""
    return tuple(
        skill for skill in matrix.SKILLS if position_code in skill.positions
    )


def _position_profile(position_code: str) -> dict:
    skills = _position_skills(position_code)
    return {
        'functions': [
            matrix.FUNCTION_TITLES[function]
            for function in matrix.FUNCTIONS
            if any(skill.function == function for skill in skills)
        ],
        'disciplines': [
            discipline.code
            for discipline in matrix.DISCIPLINES
            if any(skill.discipline == discipline.code for skill in skills)
        ],
        'stages': [
            matrix.STAGE_LABELS[stage]
            for stage in matrix.STAGES
            if any(skill.stage == stage for skill in skills)
        ],
    }


def _position_role_text(spec: matrix.PositionSpec, profile: dict) -> str:
    """Роль-промпт должности для LLM-узла (заглушка: без промптов навыков)."""
    functions = ', '.join(profile['functions']) or '—'
    disciplines = ', '.join(profile['disciplines']) or '—'
    stages = ', '.join(profile['stages']) or '—'
    return (
        f'Ты — ИИ-агент должности «{spec.title}» (код {spec.code}) '
        f'института проектной компании. Функции должности: {functions}. '
        f'Дисциплины: {disciplines}. Стадии: {stages}. '
        'Навыки должности подгружаются по стадии и дисциплинам проекта '
        '(матрица навыков v2). Статусы замечаний и документов не меняй; '
        'выдача и аттестация навыков — только человеком.'
    )


def position_graph_document(spec: matrix.PositionSpec) -> dict:
    """Валидный граф шаблона должности: ``start → llm (роль) → end``."""
    profile = _position_profile(spec.code)
    name = f'Агент должности: {spec.title}'
    return {
        'schema_version': 1,
        'name': name,
        'mode': 'workflow',
        'nodes': [
            {
                'id': 'start_1', 'type': 'start', 'data': dict(_NODE_LIMITS),
                'position': {'x': 80, 'y': 160},
            },
            {
                'id': 'llm_1', 'type': 'llm',
                'data': {
                    'model': agent_registry.PROPOSAL_PRIMARY_MODEL,
                    'system_prompt': _position_role_text(spec, profile),
                    'prompt': (
                        f'Выполни поручение по должности «{spec.title}»: '
                        '{{ query }}'
                    ),
                    'temperature': 0.2,
                    **_NODE_LIMITS,
                },
                'position': {'x': 360, 'y': 160},
            },
            {
                'id': 'end_1', 'type': 'end', 'data': dict(_NODE_LIMITS),
                'position': {'x': 660, 'y': 160},
            },
        ],
        'edges': [
            {
                'id': 'edge_1', 'source': 'start_1', 'target': 'llm_1',
                'condition': None, 'label': None,
            },
            {
                'id': 'edge_2', 'source': 'llm_1', 'target': 'end_1',
                'condition': None, 'label': None,
            },
        ],
        'settings': dict(_GRAPH_SETTINGS),
    }


def position_template(spec: matrix.PositionSpec) -> dict:
    """Карточка шаблона должности в формате списка шаблонов (как builtin)."""
    profile = _position_profile(spec.code)
    description = (
        f'Шаблон графа должности «{spec.title}» (код {spec.code}): '
        'start → llm (роль-промпт должности) → end. Инструменты не выданы '
        '(fail-closed); политика — проект v2: модель '
        f'{agent_registry.PROPOSAL_PRIMARY_MODEL}, лимиты '
        f'{agent_registry.PROPOSAL_TASK_COST_LIMIT} / '
        f'{agent_registry.PROPOSAL_TASK_TIME_LIMIT_SECONDS} с / '
        f'{agent_registry.PROPOSAL_PARALLEL_TASKS}.'
    )
    return {
        'id': f'{INSTITUTE_TEMPLATE_PREFIX}{spec.code}',
        'name': f'Агент должности: {spec.title}',
        'description': description,
        'mode': 'workflow',
        'builtin': True,
        'graph_json': position_graph_document(spec),
        'metadata': {
            'position_code': spec.code,
            'title': spec.title,
            'origin': spec.origin,
            'functions': profile['functions'],
            'disciplines': profile['disciplines'],
            'stages': profile['stages'],
            'catalog_url': reverse('institute:agent_detail', args=[spec.code]),
        },
    }


def institute_templates() -> list[dict]:
    """Шаблоны должностей института: по одному на должность с навыками матрицы."""
    return [
        position_template(spec)
        for spec in matrix.POSITIONS
        if _position_skills(spec.code)
    ]


def institute_position_code_for_document(graph_document):
    """Код должности ``institute:<code>``, если документ — граф этого шаблона.

    MAJOR-1 ревизии волны 4: привязка графа к должности должна работать не
    только в веб-форме, но и там, где клиент (внутренний API, К7) присылает
    только ``graph_json`` без id/метаданных шаблона. Поэтому шаблон узнаётся
    по нормализованному документу: ``normalize_graph`` подставляет дефолты,
    ``project_known_graph`` оставляет только известные ключи (сравнение
    устойчиво к порядку ключей, канонизации чисел и сохранённым расширениям
    ``settings``/``data``). Возвращает ``metadata.position_code`` шаблона
    ``institute:<code>`` или ``None`` для builtin- и обычных графов.
    """
    if not isinstance(graph_document, dict):
        return None
    from agent_builder.domain.graph_schema import (
        GraphSchemaError,
        normalize_graph,
        project_known_graph,
    )

    try:
        checked = project_known_graph(normalize_graph(graph_document))
    except GraphSchemaError:
        return None
    for template in institute_templates():
        template_document = template.get('graph_json')
        try:
            candidate = project_known_graph(normalize_graph(template_document))
        except GraphSchemaError:  # pragma: no cover - шаблоны валидны по тестам
            continue
        if candidate == checked:
            return (template.get('metadata') or {}).get('position_code') or None
    return None


def _file_templates(folder: Path) -> list[dict]:
    """Файловые builtin-шаблоны острова (как прежде; каталог → warning/[])."""
    if not folder.is_dir():
        logger.warning('Каталог шаблонов агентов недоступен: %s', folder)
        return []
    templates = []
    for path in sorted(folder.glob('*.json')):
        try:
            document = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            logger.warning('Шаблон %s пропущен: %s', path.name, exc)
            continue
        if not isinstance(document, dict):
            continue
        templates.append({
            'id': f'builtin:{path.stem}',
            'name': str(document.get('name') or path.stem),
            'description': str(document.get('description') or ''),
            'mode': str(document.get('mode') or 'workflow'),
            'builtin': True,
            'graph_json': document,
        })
    return templates


def builtin_templates(directory=None):
    """Глобальные шаблоны: файловые builtin-шаблоны + шаблоны должностей института.

    ``directory`` — явный каталог файловых шаблонов (тесты/переопределение):
    в этом случае отдаются только файлы каталога; шаблоны института
    добавляются к штатному набору (``directory is None``).
    """
    folder = Path(directory) if directory is not None else _TEMPLATES_DIR
    templates = _file_templates(folder)
    if directory is None:
        templates.extend(institute_templates())
    return templates
