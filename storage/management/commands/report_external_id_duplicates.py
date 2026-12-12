"""``manage.py report_external_id_duplicates`` — отчёт о дублях external_id (В11).

Порядок В11 (``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §7.2): сначала отчёт о
дублях денормализованных ``external_id``, только потом ``UNIQUE``. Команда
``UNIQUE`` не вводит и ничего не пишет в базу — только читает и печатает.

Счёт — в :mod:`storage.domain.services.external_id_duplicates`; здесь только
вывод. ``NULL`` и пустые значения дублями не считаются.
"""

from django.core.management.base import BaseCommand

from storage.domain.services.external_id_duplicates import (
    collect_external_id_duplicates,
)


class Command(BaseCommand):
    help = (
        'Отчёт о дублях денормализованных external_id по четырём полям '
        '(Issue, DesignTask, RfiTask, Increment) — решение В11, §7.2.'
    )

    def handle(self, *args, **options):
        report = collect_external_id_duplicates()
        self.stdout.write('Отчёт о дублях external_id (В11, §7.2)')
        self.stdout.write(
            'Пустые и NULL значения дублями не считаются; '
            'сравнение — в пределах проекта.'
        )
        self.stdout.write(
            'Внимание (В11): у Issue граница проекта идёт через '
            'document.project — UNIQUE по такому пути в PostgreSQL невыразим, '
            'потребуется денормализованное поле project_id.'
        )
        for field in report:
            self.stdout.write('')
            self.stdout.write(f'{field.label}')
            self.stdout.write(
                f'  заполнено строк: {field.total_rows}; '
                f'повторяющихся значений: {field.duplicate_values}; '
                f'строк в дублях: {field.duplicate_rows}; '
                f'затронуто проектов: {field.affected_projects}'
            )
            if not field.has_duplicates:
                self.stdout.write('  дублей нет')
                continue
            for item in field.values:
                self.stdout.write(
                    f'  {item.project_code}: external_id={item.value!r} '
                    f'— {item.count} строки(строк)'
                )
        total_duplicate_rows = sum(field.duplicate_rows for field in report)
        self.stdout.write('')
        self.stdout.write(
            f'Итого строк в дублях по четырём полям: {total_duplicate_rows}. '
            'UNIQUE на денормализованные поля не вводится (В11).'
        )
