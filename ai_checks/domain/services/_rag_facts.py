"""Типизированные факты «Матрицы заданий» для RAG-контекста (S-23, FR-11).

Читает структурированные данные детерминированно (``tasks_matrix_for_project``
и ``DesignTask``) и отдаёт список фактов
``{id, label, value, unit, source, kind}``. Блок в промпте — не свободный
текст «автосводки», а построчный JSON фактов с идентификатором и
источником: числа в ответе модели сверяются с полями ``value`` этих
фактов (``ai_checks.domain.rag_numbers``). Вынесено из ``_rag.py`` (S-21).
"""

from __future__ import annotations

from django.db import models as db_models

from ai_checks.domain.rag_numbers import render_facts_block
from storage.domain.models import DesignTask

MATRIX_FACTS_SOURCE = 'tasks_matrix_for_project'
MATRIX_FACTS_HEADER = 'Матрица заданий (структурированные факты)'

# M6.1 (решение Управляющего): построчный список заданий в блоке
# автосводки матрицы — модель отвечает о конкретных заданиях, а не
# только об агрегатах («2 задачи, 1 в работе»).
RAG_MATRIX_TASK_LINE_LIMIT = 30


def _alpha_index(index: int) -> str:
    """0→a, 25→z, 26→aa… — id фактов без цифр (их не спутать со значением)."""
    letters = ''
    value = index
    while True:
        value, rem = divmod(value, 26)
        letters = chr(ord('a') + rem) + letters
        if value == 0:
            return letters
        value -= 1


def _matrix_tasks(project) -> tuple[int, list]:
    """Задания проекта для построчного списка фактов (M6.1).

    Универсум — как у агрегатов матрицы: CANCELLED вне решётки
    (non_cancelled), диагональ и пары с COMMON в решётку не попадают
    (tasks_matrix_for_project) — те же фильтры, чтобы строки сходились
    с числами агрегатов. Порядок по id — детерминированный. Больше
    RAG_MATRIX_TASK_LINE_LIMIT строк — первые 30 и «скрытый остаток».
    """
    tasks = (
        DesignTask.objects.filter(project=project)
        .exclude(status=DesignTask.Status.CANCELLED)
        .exclude(source_section=db_models.F('target_section'))
        .exclude(source_section__code='COMMON')
        .exclude(target_section__code='COMMON')
        .order_by('id')
        .select_related('source_section', 'target_section')
    )
    total = tasks.count()
    return total, list(tasks[:RAG_MATRIX_TASK_LINE_LIMIT])


def _matrix_task_lines_text(project) -> str:
    """Построчный список заданий проекта (совместимость публичного API S-21).

    Одна строка на задание — «источник → цель — статус» (лейбл Status).
    Формат сохранён для внешних вызывающих; в промпт RAG теперь идёт
    типизированный блок фактов (build_matrix_facts).
    """
    total, tasks = _matrix_tasks(project)
    if total == 0:
        return ''
    status_labels = dict(DesignTask.Status.choices)
    lines = [
        f'- {task.source_section.code} → {task.target_section.code}'
        f' — {status_labels.get(task.status, task.status)}'
        for task in tasks
    ]
    hidden = total - len(lines)
    if hidden:
        lines.append(f'…и ещё {hidden}')
    return '\n'.join(['Задания:'] + lines)


def _fact(facts, fid, label, value, unit='', source=MATRIX_FACTS_SOURCE,
          kind='count'):
    facts.append({
        'id': fid,
        'label': label,
        'value': value,
        'unit': unit,
        'source': source,
        'kind': kind,
    })


def build_matrix_facts(project) -> list[dict]:
    """Типизированные факты «Матрицы заданий» проекта (S-23).

    Ноль новых моделей/миграций: источник — существующие
    tasks_matrix_for_project и DesignTask. Проект без заданий в решётке
    (как и build_ai_summary) → пустой список: контур ИИ ничего не
    встраивает. Значения (value) — те же детерминированные агрегаты и
    строки заданий, что раньше попадали в текст автосводки.
    """
    from storage.domain.services import tasks_matrix_for_project
    from storage.domain.tasks_matrix import (
        CELL_STATUSES,
        CELL_STATUS_LABELS,
        matrix_sum,
        matrix_summary,
        visible_cells,
    )

    matrix = tasks_matrix_for_project(project)
    sections = matrix.get('sections') or []
    cells = matrix.get('cells') or {}
    visible = visible_cells(sections, cells)
    summary = matrix_summary(sections, cells)
    sums = matrix_sum(visible)
    if summary['total_tasks'] == 0:
        return []

    facts: list[dict] = []
    _fact(facts, 'matrix.tasks.total', 'Задач всего',
          sums['total'], 'задач')
    _fact(facts, 'matrix.tasks.in_progress', 'Задач в работе',
          sums['in_progress'], 'задач')
    _fact(facts, 'matrix.tasks.overdue', 'Задач просрочено',
          sums['overdue'], 'задач')
    _fact(facts, 'matrix.tasks.done', 'Задач завершено',
          sums['done'], 'задач')
    _fact(facts, 'matrix.pairs.total', 'Пар с заданиями',
          len(visible), 'пар')
    _fact(facts, 'matrix.pairs.overdue', 'Пар с просрочкой',
          summary['overdue_pairs'], 'пар')
    _fact(facts, 'matrix.pairs.rework_wait',
          'Пар в доработке или паузе',
          summary['rework_wait_pairs'], 'пар')
    status_counts = {
        status: sum(1 for cell in visible if cell['status'] == status)
        for status in CELL_STATUSES
    }
    for status in CELL_STATUSES:
        _fact(
            facts,
            f'matrix.status.{status.lower()}',
            f'Пар со статусом «{CELL_STATUS_LABELS[status]}»',
            status_counts[status],
            'пар',
        )
    by_id = {section.pk: section for section in sections}
    overdue_pairs = [cell for cell in visible if cell['overdue'] >= 1]
    for position, cell in enumerate(overdue_pairs):
        tag = _alpha_index(position)
        source_section = by_id[cell['source_section_id']]
        target_section = by_id[cell['target_section_id']]
        pair_label = f'{source_section.code} → {target_section.code}'
        _fact(
            facts,
            f'matrix.pair.{tag}.overdue',
            f'Пара {pair_label}: просрочено',
            cell['overdue'],
            'задач',
        )
        _fact(
            facts,
            f'matrix.pair.{tag}.total',
            f'Пара {pair_label}: всего заданий',
            cell['total'],
            'задач',
        )

    total_tasks, tasks = _matrix_tasks(project)
    status_labels = dict(DesignTask.Status.choices)
    for position, task in enumerate(tasks):
        tag = _alpha_index(position)
        source_code = task.source_section.code
        target_code = task.target_section.code
        status_label = status_labels.get(task.status, task.status)
        _fact(
            facts,
            f'matrix.row.{tag}',
            f'Задание {source_code} → {target_code}',
            f'{source_code} → {target_code} — {status_label}',
            '',
            'DesignTask',
            'text',
        )
    hidden = total_tasks - len(tasks)
    if hidden > 0:
        _fact(
            facts,
            'matrix.rows.hidden',
            'Заданий сверх лимита списка',
            hidden,
            'заданий',
        )
    return facts


def render_matrix_facts_block(facts: list[dict]) -> str:
    """Построчный JSON фактов для контекста LLM (id + источник + value)."""
    return render_facts_block(MATRIX_FACTS_HEADER, facts)
