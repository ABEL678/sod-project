"""Отчёт о дублях денормализованных ``external_id`` — решение В11 (§7.2).

В11 (11–12.12.2026): ``UNIQUE`` на существующие четыре поля вводится **не
сразу**. Порядок — сначала отчёт о дублях по ``Issue`` / ``DesignTask`` /
``RfiTask`` / ``Increment`` (сколько строк затронуто, какие пары конфликтуют),
затем ограничение. Причина: на живых данных миграция с ``UNIQUE`` может
упасть. Промежуточное состояние без ``UNIQUE`` — допустимое и не считается
нарушением контракта.

Модуль считает **только отчёт**: ни ``UNIQUE``, ни миграции данных здесь нет.
Печать — ``manage.py report_external_id_duplicates`` (тонкая обёртка над
:func:`collect_external_id_duplicates`), чтобы логика была тестируемой.

Правила счёта:

* ``NULL`` и пустая строка дублями **не считаются** — это «внешнего ID нет»,
  а не повтор значения;
* сравнение — в пределах проекта: будущее ограничение вводится по
  ``(project, external_id)``, поэтому один и тот же ``external_id`` в двух
  разных проектах конфликтом не является;
* граница проекта у каждой модели своя: ``Issue`` не имеет FK на проект —
  он принадлежит проекту через документ (``document.project``), так же как
  его ищет синхронизация (``services/api_gateway.sync_issues``); у
  ``DesignTask`` / ``RfiTask`` / ``Increment`` проект — прямое поле.
  **Следствие для следующего шага В11:** ``UNIQUE`` по такому пути в
  PostgreSQL невыразим — для ``Issue`` потребуется денормализованное поле
  ``project_id`` (или expression-index по ``document.project_id``). Отчёт об
  этом предупреждает отдельной строкой вывода, чтобы ограничение не начали
  вводить «в лоб».
"""

from dataclasses import dataclass

from django.db.models import Count


@dataclass(frozen=True)
class DuplicateValue:
    """Повторяющееся значение ``external_id`` в одном проекте."""

    value: str
    project_code: str
    count: int


@dataclass(frozen=True)
class FieldDuplicates:
    """Итог по одному денормализованному полю."""

    label: str
    total_rows: int
    duplicate_values: int
    duplicate_rows: int
    affected_projects: int
    values: tuple

    @property
    def has_duplicates(self):
        return self.duplicate_values > 0


@dataclass(frozen=True)
class _Target:
    """Описание проверяемого поля: модель и пути к проекту через ORM."""

    label: str
    model: object
    project_id_path: str
    project_code_path: str


def _targets():
    """Четыре поля ``external_id`` из §7.2 (В11).

    Импорты внутри функции: ``issues`` и ``waves`` импортируют модели
    ``storage``, поэтому импорт на уровне модуля замкнул бы цепочку при
    загрузке приложений. Здесь же он безопасен — модели уже загружены.
    """
    from issues.models import Issue
    from storage.domain.models import DesignTask, RfiTask
    from waves.domain.models import Increment

    return (
        _Target(
            'Issue.external_id', Issue,
            'document__project_id', 'document__project__code',
        ),
        _Target(
            'DesignTask.external_id', DesignTask, 'project_id', 'project__code',
        ),
        _Target('RfiTask.external_id', RfiTask, 'project_id', 'project__code'),
        _Target(
            'Increment.external_id', Increment, 'project_id', 'project__code',
        ),
    )


def _non_empty(queryset):
    """Строки с заполненным ``external_id``: ``NULL`` и ``''`` — не дубли."""
    return queryset.exclude(external_id__isnull=True).exclude(external_id='')


def _duplicates_for(target):
    """Дубли одного поля: значения с ``count > 1`` внутри проекта."""
    rows = (
        _non_empty(target.model.objects)
        .values(
            target.project_id_path,
            target.project_code_path,
            'external_id',
        )
        .annotate(count=Count('id'))
        .filter(count__gt=1)
        .order_by('-count', 'external_id')
    )
    values = []
    seen_projects = set()
    for row in rows:
        project_code = row[target.project_code_path]
        values.append(
            DuplicateValue(
                value=row['external_id'],
                project_code=project_code,
                count=row['count'],
            )
        )
        seen_projects.add(project_code)
    return FieldDuplicates(
        label=target.label,
        total_rows=_non_empty(target.model.objects).count(),
        duplicate_values=len(values),
        duplicate_rows=sum(item.count for item in values),
        affected_projects=len(seen_projects),
        values=tuple(values),
    )


def collect_external_id_duplicates():
    """Отчёт по всем четырём полям §7.2 в порядке ``Issue`` → … → ``Increment``."""
    return tuple(_duplicates_for(target) for target in _targets())
