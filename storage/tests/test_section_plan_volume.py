"""Плановый объём работ в чел-часах по разделам и отклонение факт↔план.

Решение владельца (дословно): «объем работ в чел-часах вводят Руководители
разделов по результату своей оценки».

Покрывает: ввод только руководителем **своего** раздела (чужая попытка и
ГИП — отказ), админ компании — любой раздел; автор, время и прежнее значение
в истории (append-only); идемпотентный повтор; отклонение по разделу и
проекту; «нет плана» — честный маркер, а не ноль; суммы по циклам и этапам;
снятие строки ``planned_norm_hours_volume`` из ``not_available`` панели цикла,
когда план введён; страница и JSON-API.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from storage.domain.models import (
    Company,
    DesignTask,
    Project,
    ProjectMembership,
    Section,
    SectionAssignment,
    UserProfile,
)
from storage.domain.plan_volume_models import (
    PlanVolumeHistoryImmutable,
    SectionPlanVolume,
    SectionPlanVolumeChange,
)
from storage.domain.services import (
    PlanVolumeAccessDenied,
    PlanVolumeInputInvalid,
    can_manage_section_plan,
    history_for_volume,
    managed_section_ids,
    parse_plan_hours,
    plan_volume_for_section,
    plan_volume_report,
    set_section_plan_volume,
)
from storage.domain.estimate_models import TaskEstimate
from waves.domain.cycle_panel import cycle_panel
from waves.domain.models import Wave

User = get_user_model()

TODAY = date(2026, 12, 20)


class PlanVolumeTestBase(TestCase):
    """Фикстуры: компания, проект, два раздела, руководители, задания, оценки."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания плана')
        self.other_company = Company.objects.create(name='Чужая компания')

        self.gip = User.objects.create_user('gip_pv', password='pass')
        self._profile(self.gip, 'gip')
        self.admin = User.objects.create_superuser('admin_pv', 'ap@a.ru', 'pass')
        self.leader_a = User.objects.create_user('leader_a', password='pass')
        self._profile(self.leader_a, 'group_leader')
        self.leader_b = User.objects.create_user('leader_b', password='pass')
        self._profile(self.leader_b, 'group_leader')
        self.dev = User.objects.create_user('dev_pv', password='pass')
        self._profile(self.dev, 'developer')
        self.outsider = User.objects.create_user('outsider_pv', password='pass')
        self._profile(self.outsider, 'group_leader', company=self.other_company)

        self.project = Project.objects.create(
            company=self.company,
            code='PV-1',
            name='Проект планового объёма',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        for user in (self.leader_a, self.leader_b, self.dev):
            ProjectMembership.objects.update_or_create(
                project=self.project, user=user,
                defaults={'role_in_project': 'developer'},
            )

        self.section_a = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения', order=1,
        )
        self.section_b = Section.objects.create(
            project=self.project, code='КР', name='Конструктивные решения', order=2,
        )
        # Руководитель раздела действует только в рамках пары (проект × раздел).
        SectionAssignment.objects.create(
            project=self.project, section=self.section_a,
            user=self.leader_a, created_by=self.gip,
        )
        SectionAssignment.objects.create(
            project=self.project, section=self.section_b,
            user=self.leader_b, created_by=self.gip,
        )

        self.wave_1 = Wave.objects.create(
            project=self.project, number=1, goal='Первый комплект',
            start_date=TODAY, end_date=date(2027, 1, 10), created_by=self.gip,
        )
        self.task_a = self._task('Задание АР', self.section_a, self.wave_1)
        self.task_b = self._task('Задание КР', self.section_b, self.wave_1)

        self.foreign_project = Project.objects.create(
            company=self.company,
            code='PV-2',
            name='Другой проект',
            status='active',
            created_by=self.gip,
        )
        self.foreign_section = Section.objects.create(
            project=self.foreign_project, code='ОВ', name='Отопление', order=1,
        )

    def _profile(self, user, role, company=None):
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': company or self.company},
        )

    def _task(self, title, section, wave=None):
        return DesignTask.objects.create(
            project=self.project,
            wave=wave,
            source_section=section,
            target_section=section,
            author=self.gip,
            title=title,
            description=f'Суть: {title}',
        )

    def _estimate(self, task, hours):
        return TaskEstimate.objects.create(
            project=task.project, task=task, norm_hours=Decimal(hours),
        )


class PlanVolumeServiceTests(PlanVolumeTestBase):
    """Ввод только своим разделом, история с автором, границы значений."""

    def test_leader_sets_plan_for_own_section(self):
        volume = set_section_plan_volume(
            actor=self.leader_a,
            project=self.project,
            section=self.section_a,
            plan_hours='120,5',
            comment='оценка по составу работ',
        )

        self.assertEqual(volume.plan_hours, Decimal('120.50'))
        self.assertEqual(volume.author, self.leader_a)
        self.assertEqual(volume.comment, 'оценка по составу работ')
        self.assertIsNotNone(volume.updated_at)

        history = list(history_for_volume(volume))
        self.assertEqual(len(history), 1)
        self.assertIsNone(history[0].plan_hours_old)
        self.assertEqual(history[0].plan_hours_new, Decimal('120.50'))
        self.assertEqual(history[0].author, self.leader_a)

    def test_change_keeps_previous_value_and_author(self):
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='100',
        )
        volume = set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='150',
        )

        self.assertEqual(volume.plan_hours, Decimal('150.00'))
        history = list(history_for_volume(volume))
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].plan_hours_old, Decimal('100.00'))
        self.assertEqual(history[0].plan_hours_new, Decimal('150.00'))
        self.assertEqual(history[0].author, self.leader_a)

    def test_same_value_is_idempotent(self):
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='90',
        )
        volume = set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='90.00',
        )

        self.assertEqual(SectionPlanVolume.objects.count(), 1)
        self.assertEqual(SectionPlanVolumeChange.objects.count(), 1)

    def test_foreign_section_is_denied(self):
        # Руководитель АР пытается ввести план раздела КР.
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=self.leader_a, project=self.project,
                section=self.section_b, plan_hours='10',
            )
        self.assertFalse(
            SectionPlanVolume.objects.filter(section=self.section_b).exists()
        )

    def test_gip_cannot_set_plan(self):
        # Решение владельца: объём вводит руководитель раздела. ГИП видит
        # план и отклонение, но не подменяет оценку исполнителя.
        self.assertFalse(
            can_manage_section_plan(self.gip, self.project, self.section_a)
        )
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=self.gip, project=self.project,
                section=self.section_a, plan_hours='10',
            )

    def test_developer_cannot_set_plan(self):
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=self.dev, project=self.project,
                section=self.section_a, plan_hours='10',
            )

    def test_admin_sets_plan_for_any_section(self):
        volume = set_section_plan_volume(
            actor=self.admin, project=self.project,
            section=self.section_b, plan_hours='55',
        )
        self.assertEqual(volume.plan_hours, Decimal('55.00'))
        self.assertEqual(volume.author, self.admin)

    def test_developer_with_assignment_is_denied(self):
        # Назначение `SectionAssignment` само по себе прав не даёт: по
        # решению владельца план вводит руководитель раздела, поэтому
        # разработчик с назначением получает отказ (аудит 2026-12-15, I-1).
        # Раздел без руководителя — назначение на него не конфликтует с
        # ограничением «один руководитель на раздел».
        section = Section.objects.create(
            project=self.project, code='ВК', name='Водоснабжение', order=3,
        )
        SectionAssignment.objects.create(
            project=self.project, section=section,
            user=self.dev, created_by=self.gip,
        )
        self.assertEqual(
            managed_section_ids(self.dev, self.project), frozenset(),
        )
        self.assertFalse(
            can_manage_section_plan(self.dev, self.project, section)
        )
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=self.dev, project=self.project,
                section=section, plan_hours='10',
            )
        self.assertFalse(
            SectionPlanVolume.objects.filter(
                project=self.project, section=section,
            ).exists()
        )

    def test_gip_with_assignment_is_denied(self):
        # Тот же случай для ГИПа: назначение не заменяет роль `group_leader`
        # («ГИП плана не вводит» — запись в docs/PROGRESS.md).
        section = Section.objects.create(
            project=self.project, code='ВК', name='Водоснабжение', order=3,
        )
        SectionAssignment.objects.create(
            project=self.project, section=section,
            user=self.gip, created_by=self.gip,
        )
        self.assertEqual(
            managed_section_ids(self.gip, self.project), frozenset(),
        )
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=self.gip, project=self.project,
                section=section, plan_hours='10',
            )
        # Настоящий руководитель своего раздела план поставить может.
        volume = set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='10',
        )
        self.assertEqual(volume.plan_hours, Decimal('10.00'))
        self.assertEqual(volume.author, self.leader_a)

    def test_admin_role_without_superuser_sets_plan_for_any_section(self):
        # Ветка `role == 'admin'` (не суперпользователь) — отдельный путь
        # прав: админ компании вводит план любого раздела своего проекта.
        admin = User.objects.create_user('company_admin_pv', password='pass')
        self._profile(admin, 'admin')

        self.assertEqual(
            managed_section_ids(admin, self.project),
            frozenset({self.section_a.pk, self.section_b.pk}),
        )
        volume = set_section_plan_volume(
            actor=admin, project=self.project,
            section=self.section_b, plan_hours='70',
        )
        self.assertEqual(volume.plan_hours, Decimal('70.00'))
        self.assertEqual(volume.author, admin)

    def test_admin_of_other_company_is_denied(self):
        # Админ чужой компании — не админ этого проекта: компания админа
        # сверяется с компанией проекта.
        foreign_admin = User.objects.create_user('foreign_admin_pv', password='pass')
        self._profile(foreign_admin, 'admin', company=self.other_company)

        self.assertEqual(
            managed_section_ids(foreign_admin, self.project), frozenset(),
        )
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=foreign_admin, project=self.project,
                section=self.section_a, plan_hours='10',
            )
        self.assertFalse(
            SectionPlanVolume.objects.filter(project=self.project).exists()
        )

    def test_leader_of_other_company_is_denied(self):
        with self.assertRaises(PlanVolumeAccessDenied):
            set_section_plan_volume(
                actor=self.outsider, project=self.project,
                section=self.section_a, plan_hours='10',
            )

    def test_foreign_project_section_is_rejected(self):
        with self.assertRaises(PlanVolumeInputInvalid):
            set_section_plan_volume(
                actor=self.leader_a, project=self.project,
                section=self.foreign_section, plan_hours='10',
            )

    def test_invalid_values_are_rejected(self):
        for raw in ('', 'нет', '0', '-5', 'inf', '1e100'):
            with self.subTest(raw=raw):
                with self.assertRaises(PlanVolumeInputInvalid):
                    parse_plan_hours(raw)

    def test_bounds_are_accepted(self):
        self.assertEqual(parse_plan_hours('0.01'), Decimal('0.01'))
        self.assertEqual(parse_plan_hours('99999.99'), Decimal('99999.99'))

    def test_managed_section_ids_is_scoped_by_assignment(self):
        self.assertEqual(
            managed_section_ids(self.leader_a, self.project),
            frozenset({self.section_a.pk}),
        )
        self.assertEqual(
            managed_section_ids(self.dev, self.project), frozenset(),
        )
        self.assertEqual(
            managed_section_ids(self.gip, self.project), frozenset(),
        )
        self.assertEqual(
            managed_section_ids(self.admin, self.project),
            frozenset({self.section_a.pk, self.section_b.pk}),
        )

    def test_history_is_append_only(self):
        volume = set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='100',
        )
        change = volume.changes.first()
        with self.assertRaises(PlanVolumeHistoryImmutable):
            SectionPlanVolumeChange.objects.filter(pk=change.pk).update(
                plan_hours_new=Decimal('1.00'),
            )
        with self.assertRaises(PlanVolumeHistoryImmutable):
            SectionPlanVolumeChange.objects.filter(pk=change.pk).delete()
        with self.assertRaises(PlanVolumeHistoryImmutable):
            change.comment = 'подмена'
            change.save()


class PlanVolumeAggregationTests(PlanVolumeTestBase):
    """Агрегация по разделам, проекту, циклам и этапам; маркеры честности."""

    def test_section_and_project_deviation(self):
        self._estimate(self.task_a, '100')
        self._estimate(self.task_b, '50')
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )
        set_section_plan_volume(
            actor=self.leader_b, project=self.project,
            section=self.section_b, plan_hours='50',
        )

        report = plan_volume_report(self.project)
        rows = {row['section_code']: row for row in report['sections']}

        self.assertEqual(rows['АР']['plan_hours'], '80.00')
        self.assertEqual(rows['АР']['fact_hours'], '100.00')
        self.assertEqual(rows['АР']['deviation_hours'], '20.00')
        self.assertEqual(rows['АР']['state'], 'ok')
        self.assertEqual(rows['АР']['plan_author_name'], 'leader_a')
        self.assertEqual(rows['КР']['deviation_hours'], '0.00')

        project = report['project']
        self.assertEqual(project['plan_hours'], '130.00')
        self.assertEqual(project['fact_hours'], '150.00')
        self.assertEqual(project['deviation_hours'], '20.00')
        self.assertEqual(project['state'], 'ok')
        self.assertTrue(project['complete'])

    def test_no_plan_is_not_zero(self):
        self._estimate(self.task_a, '100')

        report = plan_volume_report(self.project)
        row = {item['section_code']: item for item in report['sections']}['АР']

        self.assertIsNone(row['plan_hours'])
        self.assertEqual(row['fact_hours'], '100.00')
        self.assertIsNone(row['deviation_hours'])
        self.assertEqual(row['state'], 'no_plan')
        self.assertTrue(row['reason'])

        project = report['project']
        self.assertIsNone(project['plan_hours'])
        self.assertIsNone(project['deviation_hours'])
        self.assertEqual(project['state'], 'no_plan')
        self.assertEqual(project['sections_with_plan'], 0)
        # Факт по проекту всё равно виден — но не как «отклонение на весь факт».
        self.assertEqual(project['fact_hours_all_sections'], '100.00')

    def test_partial_plan_is_flagged(self):
        self._estimate(self.task_a, '100')
        self._estimate(self.task_b, '40')
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )

        project = plan_volume_report(self.project)['project']
        self.assertEqual(project['state'], 'partial')
        # Сравниваются только разделы с планом: факт КР в отклонение не идёт.
        self.assertEqual(project['fact_hours'], '100.00')
        self.assertEqual(project['deviation_hours'], '20.00')
        self.assertFalse(project['complete'])
        self.assertTrue(project['approximation'])
        self.assertEqual(project['sections_without_plan'], ['КР'])
        self.assertIn('КР', project['reason'])

    def test_no_fact_state_when_estimates_missing(self):
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )

        row = {
            item['section_code']: item
            for item in plan_volume_report(self.project)['sections']
        }['АР']
        self.assertEqual(row['state'], 'no_fact')
        self.assertIsNone(row['deviation_hours'])
        self.assertEqual(row['fact_hours'], '0.00')

    def test_unestimated_task_marks_approximation(self):
        self._estimate(self.task_a, '100')
        extra = self._task('Второе задание АР', self.section_a, self.wave_1)
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )

        row = {
            item['section_code']: item
            for item in plan_volume_report(self.project)['sections']
        }['АР']
        self.assertEqual(row['state'], 'partial_fact')
        self.assertTrue(row['approximation'])
        self.assertEqual(row['tasks_count'], 2)
        self.assertEqual(row['tasks_with_estimate'], 1)
        self.assertIsNotNone(row['deviation_hours'])
        self.assertIsNotNone(extra)

    def test_cycles_and_stages_sums(self):
        from storage.domain.spine_models import SpineReleaseStage

        self._estimate(self.task_a, '100')
        self._estimate(self.task_b, '40')
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )
        set_section_plan_volume(
            actor=self.leader_b, project=self.project,
            section=self.section_b, plan_hours='50',
        )
        SpineReleaseStage.objects.create(
            project=self.project, external_id='gip-stage-1', name='РД-1',
            stage='RD', status='plan', section_scope=['АР'],
        )
        self.wave_1.release_stage_external_id = 'gip-stage-1'
        self.wave_1.save(update_fields=['release_stage_external_id'])

        report = plan_volume_report(self.project)
        cycle = report['cycles'][0]
        self.assertEqual(cycle['plan_hours'], '130.00')
        self.assertEqual(cycle['fact_hours'], '140.00')
        # В разрезе цикла отклонение несравнимо: план раздела — по проекту.
        self.assertIsNone(cycle['deviation_hours'])
        self.assertFalse(cycle['comparable'])
        self.assertEqual(cycle['state'], 'plan_not_comparable')

        stage = report['stages'][0]
        self.assertEqual(stage['plan_hours'], '80.00')      # область этапа — АР
        self.assertEqual(stage['fact_hours'], '140.00')
        self.assertIsNone(stage['deviation_hours'])
        self.assertEqual(stage['section_codes'], ['АР'])
        # План этапа помечен как неаддитивный (раздел входит в этап целиком).
        self.assertEqual(stage['plan_additivity'], 'not_additive')
        self.assertEqual(cycle['plan_additivity'], 'not_additive')

    def test_cycles_plan_is_not_additive_and_marked(self):
        # Раздел учтён в каждом цикле целиком: сумма плана по циклам больше
        # плана проекта. Это приближение, и оно помечено в API и в UI
        # (аудит 2026-12-15, I-2).
        wave_2 = Wave.objects.create(
            project=self.project, number=2, goal='Второй комплект',
            start_date=date(2027, 1, 11), end_date=date(2027, 1, 25),
            created_by=self.gip,
        )
        self._task('Задание АР во втором цикле', self.section_a, wave_2)
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )
        set_section_plan_volume(
            actor=self.leader_b, project=self.project,
            section=self.section_b, plan_hours='50',
        )

        report = plan_volume_report(self.project)
        project_plan = Decimal(report['project']['plan_hours'])
        cycle_plan_sum = sum(
            (Decimal(row['plan_hours']) for row in report['cycles']
             if row['plan_hours'] is not None),
            start=Decimal('0'),
        )
        # Неаддитивность — факт: раздел АР попал в оба цикла (80 + 80 + 50).
        self.assertEqual(project_plan, Decimal('130.00'))
        self.assertEqual(cycle_plan_sum, Decimal('210.00'))
        self.assertGreater(cycle_plan_sum, project_plan)

        self.assertEqual(
            report['plan_additivity'],
            {
                'sections': 'additive',
                'project': 'additive',
                'cycles': 'not_additive',
                'stages': 'not_additive',
            },
        )
        for row in report['cycles']:
            self.assertEqual(row['plan_additivity'], 'not_additive')
            self.assertIn('не суммируется', row['reason'])
        for row in report['sections']:
            self.assertEqual(row['plan_additivity'], 'additive')

    def test_plan_is_project_scoped(self):
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )
        report = plan_volume_report(self.foreign_project)
        # Чужой проект не видит план этого: разделы только свои, плана нет.
        self.assertEqual(
            [row['section_code'] for row in report['sections']], ['ОВ'],
        )
        self.assertIsNone(report['sections'][0]['plan_hours'])
        self.assertEqual(report['project']['sections_with_plan'], 0)
        self.assertIsNone(
            plan_volume_for_section(self.foreign_project, self.section_a)
        )


class PlanVolumePanelTests(PlanVolumeTestBase):
    """Панель цикла: строка not_available снимается, когда план введён."""

    def _fields(self, panel):
        return {row['field'] for row in panel['not_available']}

    def test_panel_keeps_not_available_without_plan(self):
        panel = cycle_panel(self.project)
        self.assertIn('planned_norm_hours_volume', self._fields(panel))
        volume = panel['plan_deviation']['volume']
        self.assertEqual(volume['project']['state'], 'no_plan')
        row = next(
            item for item in panel['not_available']
            if item['field'] == 'planned_norm_hours_volume'
        )
        self.assertIn('не введён', row['reason'])

    def test_panel_computes_volume_deviation_with_plan(self):
        self._estimate(self.task_a, '95')
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )

        panel = cycle_panel(self.project)
        self.assertNotIn('planned_norm_hours_volume', self._fields(panel))
        volume = panel['plan_deviation']['volume']
        self.assertEqual(volume['project']['plan_hours'], '80.00')
        self.assertEqual(volume['project']['fact_hours'], '95.00')
        self.assertEqual(volume['project']['deviation_hours'], '15.00')
        self.assertEqual(volume['plan_basis'], 'section_plan_volume')
        self.assertEqual(volume['fact_basis'], 'task_target_section')


class PlanVolumeViewTests(PlanVolumeTestBase):
    """Страница, форма и JSON-API планового объёма."""

    def _url(self, name, *args):
        return reverse(f'storage:{name}', args=[self.project.pk, *args])

    def test_page_renders_plan_and_deviation(self):
        self._estimate(self.task_a, '95')
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )
        self.client.force_login(self.leader_a)

        response = self.client.get(self._url('section_plan_volumes'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="plan-volume-page"')
        self.assertContains(response, 'data-role="plan-volume-form"')
        self.assertContains(response, '80.00')
        self.assertContains(response, '95.00')
        # Свой раздел правится, чужой — нет (формы ввода в чужой строке нет).
        self.assertEqual(
            response.content.decode().count('data-role="plan-volume-form"'), 1,
        )

    def test_form_post_by_leader_saves_plan(self):
        self.client.force_login(self.leader_a)
        response = self.client.post(
            self._url('section_plan_volume_set'),
            {'section_id': self.section_a.pk, 'plan_hours': '120'},
        )
        self.assertEqual(response.status_code, 302)
        volume = plan_volume_for_section(self.project, self.section_a)
        self.assertEqual(volume.plan_hours, Decimal('120.00'))
        self.assertEqual(volume.author, self.leader_a)

    def test_form_post_by_foreign_leader_is_forbidden(self):
        self.client.force_login(self.leader_b)
        response = self.client.post(
            self._url('section_plan_volume_set'),
            {'section_id': self.section_a.pk, 'plan_hours': '120'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(plan_volume_for_section(self.project, self.section_a))

    def test_form_post_by_developer_is_forbidden(self):
        self.client.force_login(self.dev)
        response = self.client.post(
            self._url('section_plan_volume_set'),
            {'section_id': self.section_a.pk, 'plan_hours': '120'},
        )
        self.assertEqual(response.status_code, 403)

    def test_form_post_by_developer_with_assignment_is_forbidden(self):
        # Назначение на раздел не заменяет роль руководителя (I-1).
        section = Section.objects.create(
            project=self.project, code='ВК', name='Водоснабжение', order=3,
        )
        SectionAssignment.objects.create(
            project=self.project, section=section,
            user=self.dev, created_by=self.gip,
        )
        self.client.force_login(self.dev)
        response = self.client.post(
            self._url('section_plan_volume_set'),
            {'section_id': section.pk, 'plan_hours': '120'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(plan_volume_for_section(self.project, section))

    def test_page_marks_cycle_plan_as_not_additive(self):
        # UI обязан назвать приближение, а не показывать столбец «План» без
        # оговорки: иначе читатель сложит циклы и получит больше плана.
        self.client.force_login(self.leader_a)
        response = self.client.get(self._url('section_plan_volumes'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="plan-volume-cycles-additivity"')
        self.assertContains(response, 'data-role="plan-volume-stages-additivity"')
        self.assertContains(response, 'не суммируется')

    def test_api_returns_sections_with_rights(self):
        self._estimate(self.task_a, '95')
        set_section_plan_volume(
            actor=self.leader_a, project=self.project,
            section=self.section_a, plan_hours='80',
        )
        self.client.force_login(self.leader_a)

        payload = self.client.get(self._url('section_plan_volumes_api')).json()
        rows = {row['section_code']: row for row in payload['sections']}
        self.assertTrue(rows['АР']['can_manage'])
        self.assertFalse(rows['КР']['can_manage'])
        self.assertEqual(rows['АР']['deviation_hours'], '15.00')
        # История своего раздела видна, чужого — нет.
        self.assertEqual(len(rows['АР']['history']), 1)
        self.assertEqual(rows['КР']['history'], [])
        self.assertEqual(payload['can_manage_section_ids'], [self.section_a.pk])

    def test_api_post_saves_and_rejects_foreign_section(self):
        self.client.force_login(self.leader_a)
        ok = self.client.post(
            self._url('section_plan_volumes_api'),
            data={'section_id': self.section_a.pk, 'plan_hours': '42'},
            content_type='application/json',
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(
            ok.json()['volume']['plan_hours'], '42.00',
        )

        denied = self.client.post(
            self._url('section_plan_volumes_api'),
            data={'section_id': self.section_b.pk, 'plan_hours': '42'},
            content_type='application/json',
        )
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(
            SectionPlanVolume.objects.filter(section=self.section_b).exists()
        )

    def test_api_post_invalid_value_is_rejected(self):
        self.client.force_login(self.leader_a)
        response = self.client.post(
            self._url('section_plan_volumes_api'),
            data={'section_id': self.section_a.pk, 'plan_hours': '0'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('плановый объём', response.json()['error'])
