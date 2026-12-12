"""Отчёт о дублях денормализованных ``external_id`` — решение В11 (§7.2).

Проверяется три состояния, обещанных отчётом: дубли есть, дублей нет,
``NULL`` и пустая строка дублями не считаются. Плюс — границы проекта:
один и тот же ``external_id`` в двух разных проектах конфликтом не является,
потому что будущее ограничение вводится в пределах проекта.

Здесь же проверяется вывод management-команды
``report_external_id_duplicates``: отчёт обязан **печататься**, а не только
считаться. ``UNIQUE`` на денормализованные поля по В11 не вводится, поэтому
тестов на падение миграции нет — есть тест на отсутствие ограничения.
"""

from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import TestCase

from issues.models import Issue
from storage.domain.models import (
    Company,
    DesignTask,
    Document,
    Project,
    RfiTask,
    Section,
    UserProfile,
)
from storage.domain.services import collect_external_id_duplicates
from waves.domain.models import Increment, Wave

User = get_user_model()

DUPLICATE = 'VITRO-DUP'
UNIQUE = 'VITRO-UNIQ'


class DuplicatesReportTestBase(TestCase):
    """Фикстуры: два проекта, по одной строке каждого из четырёх полей."""

    def setUp(self):
        self.company = Company.objects.create(name='Dup Co')
        self.user = User.objects.create_user('dup_gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.user,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.project = self._project('DUP-1')
        self.other_project = self._project('DUP-2')
        self.section = Section.objects.create(
            project=self.project, code='АР', name='АР', order=1,
        )
        self.other_section = Section.objects.create(
            project=self.other_project, code='АР', name='АР', order=1,
        )
        self.document = self._document(self.project, self.section, 'DOC-1')
        self.other_document = self._document(
            self.other_project, self.other_section, 'DOC-1',
        )
        self.wave = Wave.objects.create(
            project=self.project,
            number=1,
            goal='Цикл',
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            status=Wave.Status.PLANNED,
            created_by=self.user,
        )
        self.other_wave = Wave.objects.create(
            project=self.other_project,
            number=1,
            goal='Цикл',
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            status=Wave.Status.PLANNED,
            created_by=self.user,
        )

    def _project(self, code):
        return Project.objects.create(
            company=self.company,
            code=code,
            name=code,
            status='active',
            created_by=self.user,
        )

    def _document(self, project, section, code):
        return Document.objects.create(
            project=project,
            section=section,
            code=code,
            name=f'Документ {code}',
            doc_type='drawing',
            state=Document.STATE_WIP_DRAFT,
            created_by=self.user,
        )

    def _issue(self, external_id, document=None, author=None):
        return Issue.objects.create(
            document=document or self.document,
            author=author or self.user,
            description='Замечание',
            external_id=external_id,
        )

    def _design_task(self, external_id):
        return DesignTask.objects.create(
            project=self.project,
            title='Задание',
            description='Текст',
            source_section=self.section,
            target_section=self.section,
            author=self.user,
            external_id=external_id,
        )

    def _rfi(self, external_id, number):
        return RfiTask.objects.create(
            project=self.project,
            number=number,
            subject='RFI',
            reason='Причина',
            author=self.user,
            external_id=external_id,
        )

    def _increment(self, external_id, number):
        return Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=number,
            name=f'Комплект {number}',
            created_by=self.user,
            external_id=external_id,
        )

    def _report(self):
        return {field.label: field for field in collect_external_id_duplicates()}


class DuplicatesReportTests(DuplicatesReportTestBase):
    """Счёт дублей по четырём полям §7.2."""

    def test_report_covers_all_four_fields(self):
        report = self._report()

        self.assertEqual(
            set(report),
            {
                'Issue.external_id',
                'DesignTask.external_id',
                'RfiTask.external_id',
                'Increment.external_id',
            },
        )

    def test_no_duplicates_reports_zero(self):
        self._issue(UNIQUE)
        self._design_task(UNIQUE)
        self._rfi(UNIQUE, number=1)
        self._increment(UNIQUE, number=1)

        report = self._report()

        for label, field in report.items():
            with self.subTest(field=label):
                self.assertEqual(field.total_rows, 1)
                self.assertEqual(field.duplicate_values, 0)
                self.assertEqual(field.duplicate_rows, 0)
                self.assertEqual(field.affected_projects, 0)
                self.assertFalse(field.has_duplicates)

    def test_duplicates_are_counted_per_field(self):
        self._issue(DUPLICATE)
        self._issue(DUPLICATE)

        issue_report = self._report()['Issue.external_id']

        self.assertTrue(issue_report.has_duplicates)
        self.assertEqual(issue_report.total_rows, 2)
        self.assertEqual(issue_report.duplicate_values, 1)
        self.assertEqual(issue_report.duplicate_rows, 2)
        self.assertEqual(issue_report.affected_projects, 1)
        self.assertEqual(issue_report.values[0].value, DUPLICATE)
        self.assertEqual(issue_report.values[0].project_code, 'DUP-1')
        self.assertEqual(issue_report.values[0].count, 2)

    def test_duplicates_in_design_task_rfi_and_increment(self):
        self._design_task(DUPLICATE)
        self._design_task(DUPLICATE)
        self._rfi(DUPLICATE, number=1)
        self._rfi(DUPLICATE, number=2)
        self._increment(DUPLICATE, number=1)
        self._increment(DUPLICATE, number=2)

        report = self._report()

        for label in (
            'DesignTask.external_id',
            'RfiTask.external_id',
            'Increment.external_id',
        ):
            with self.subTest(field=label):
                self.assertEqual(report[label].duplicate_values, 1)
                self.assertEqual(report[label].duplicate_rows, 2)

    def test_null_and_empty_are_not_duplicates(self):
        for _ in range(3):
            self._issue(None)
            self._issue('')

        issue_report = self._report()['Issue.external_id']

        self.assertEqual(issue_report.total_rows, 0)
        self.assertEqual(issue_report.duplicate_values, 0)

    def test_same_external_id_in_two_projects_is_not_a_duplicate(self):
        """Граница проекта: ограничение будет вводиться по проекту."""
        self._issue(DUPLICATE)
        self._issue(DUPLICATE, document=self.other_document)

        issue_report = self._report()['Issue.external_id']

        self.assertEqual(issue_report.total_rows, 2)
        self.assertEqual(issue_report.duplicate_values, 0)

    def test_duplicates_across_projects_are_grouped_separately(self):
        for _ in range(2):
            self._issue(DUPLICATE)
        self._issue(DUPLICATE, document=self.other_document)
        self._issue(DUPLICATE, document=self.other_document)

        issue_report = self._report()['Issue.external_id']

        self.assertEqual(issue_report.duplicate_values, 2)
        self.assertEqual(issue_report.duplicate_rows, 4)
        self.assertEqual(issue_report.affected_projects, 2)

    def test_denormalized_fields_have_no_unique_constraint(self):
        """В11: ``UNIQUE`` на четыре поля не вводится — отчёт лишь показывает дубли.

        Проверяется не только ``field.unique`` (это поймало бы лишь
        однопольное ограничение), но и **фактический** DDL таблицы: любой
        уникальный индекс или констрейнт, покрывающий ``external_id`` — одно-
        или многопольный. Будущий шаг В11 — как раз ``UNIQUE (project,
        external_id)``, и он должен красить этот тест, а не проходить мимо.
        """
        for model, field_name in (
            (Issue, 'external_id'),
            (DesignTask, 'external_id'),
            (RfiTask, 'external_id'),
            (Increment, 'external_id'),
        ):
            with self.subTest(model=model.__name__):
                field = model._meta.get_field(field_name)
                self.assertFalse(field.unique)
                # 1. Ограничения модели: никакое уникальное не упоминает поле.
                unique_field_sets = [
                    list(constraint.fields)
                    for constraint in model._meta.constraints
                    if getattr(constraint, 'fields', None)
                ]
                for fields in unique_field_sets:
                    self.assertNotIn(field_name, fields)
                # 2. Фактический DDL: ни один уникальный индекс таблицы не
                #    покрывает колонку (учитывает и multi-column UNIQUE).
                with connection.cursor() as cursor:
                    db_constraints = connection.introspection.get_constraints(
                        cursor, model._meta.db_table,
                    )
                covering = sorted(
                    name
                    for name, constraint in db_constraints.items()
                    if constraint.get('unique')
                    and field.column in (constraint.get('columns') or ())
                )
                self.assertEqual(
                    covering, [],
                    f'{model.__name__}.{field_name}: в БД появилась '
                    f'уникальность {covering}, а по В11 её вводить нельзя',
                )


class ReportCommandTests(DuplicatesReportTestBase):
    """Вывод команды: числа и конкретные значения видны человеку."""

    def _run(self):
        out = StringIO()
        call_command('report_external_id_duplicates', stdout=out)
        return out.getvalue()

    def test_command_prints_all_fields_and_duplicates(self):
        self._issue(DUPLICATE)
        self._issue(DUPLICATE)

        output = self._run()

        for label in (
            'Issue.external_id',
            'DesignTask.external_id',
            'RfiTask.external_id',
            'Increment.external_id',
        ):
            self.assertIn(label, output)
        self.assertIn(DUPLICATE, output)
        self.assertIn('— 2 строки', output)
        self.assertIn('UNIQUE на денормализованные поля не вводится', output)
        self.assertIn('у Issue граница проекта идёт через document.project', output)

    def test_command_reports_absence_of_duplicates(self):
        output = self._run()

        self.assertEqual(output.count('дублей нет'), 4)
        self.assertIn('Итого строк в дублях по четырём полям: 0', output)
