"""Оценки заданий в нормо-часах и фильтр «по циклам» — Ф2.1, R4, шаг 1.

Покрывает: создание и изменение оценки с фиксацией автора, времени и
прежнего значения; отказ на недопустимые значения и на чужой проект; права
(меняет только ГИП/админ, читают участники); идемпотентный повтор;
привязку к элементу состава работ ГИП по ``external_id``; фильтр «по циклам»
в интерфейсе (вкладка «Задания») и в JSON-API; суммы по циклам (заготовка
скорости цикла, К4).
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from storage.domain.estimate_models import TaskEstimate, TaskEstimateChange
from storage.domain.models import (
    Company,
    DesignTask,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import (
    can_manage_estimates,
    estimate_for_task,
    estimates_by_task,
    estimates_for_project,
    filter_tasks_by_cycle,
    norm_hours_totals_by_cycle_all,
    parse_cycle_filter,
    parse_norm_hours,
    set_estimate,
    EstimateAccessDenied,
    EstimateInputInvalid,
)
from storage.domain.services.task_cycle_filter import (
    CYCLE_FILTER_UNASSIGNED,
    cycle_choices,
)
from waves.domain.models import Wave

User = get_user_model()

TODAY = date(2026, 12, 13)


class EstimateTestBase(TestCase):
    """Фикстуры: компания, проект, ГИП, админ, разработчик, чужой проект."""

    def setUp(self):
        self.company = Company.objects.create(name='Компания оценок')
        self.other_company = Company.objects.create(name='Чужая компания')

        self.gip = User.objects.create_user('gip_est', password='pass')
        self._profile(self.gip, 'gip')
        self.admin = User.objects.create_superuser('admin_est', 'ae@a.ru', 'pass')
        self.dev = User.objects.create_user('dev_est', password='pass')
        self._profile(self.dev, 'developer')
        self.outsider = User.objects.create_user('outsider_est', password='pass')
        self._profile(self.outsider, 'developer', company=self.other_company)

        self.project = Project.objects.create(
            company=self.company,
            code='EST-1',
            name='Проект оценок',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        for user in (self.dev,):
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

        self.wave_1 = Wave.objects.create(
            project=self.project, number=1, goal='Первый комплект',
            start_date=TODAY, end_date=TODAY, created_by=self.gip,
        )
        self.wave_2 = Wave.objects.create(
            project=self.project, number=2, goal='Второй комплект',
            start_date=TODAY, end_date=TODAY, created_by=self.gip,
        )

        self.task_in_wave = self._task('Задание первого цикла', wave=self.wave_1)
        self.task_in_wave_2 = self._task('Задание второго цикла', wave=self.wave_2)
        self.task_no_wave = self._task('Задание без цикла')

        # Чужой проект той же компании: доступ есть, но оценки — свои.
        self.foreign_project = Project.objects.create(
            company=self.company,
            code='EST-2',
            name='Другой проект',
            status='active',
            created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.foreign_project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        foreign_section = Section.objects.create(
            project=self.foreign_project, code='ОВ', name='Отопление', order=1,
        )
        self.foreign_task = DesignTask.objects.create(
            project=self.foreign_project,
            source_section=foreign_section,
            target_section=foreign_section,
            author=self.gip,
            title='Задание другого проекта',
            description='Не должно быть доступно через чужой проект',
        )

    def _profile(self, user, role, company=None):
        UserProfile.objects.update_or_create(
            user=user,
            defaults={'role': role, 'company': company or self.company},
        )

    def _task(self, title, wave=None):
        return DesignTask.objects.create(
            project=self.project,
            wave=wave,
            source_section=self.section_a,
            target_section=self.section_b,
            author=self.gip,
            title=title,
            description=f'Суть: {title}',
        )


class EstimateServiceTests(EstimateTestBase):
    """Сервис оценок: значение, автор, история, границы."""

    def test_create_estimate_records_author_and_history(self):
        estimate = set_estimate(
            actor=self.gip,
            project=self.project,
            task=self.task_in_wave,
            norm_hours='8,5',
        )

        self.assertEqual(estimate.norm_hours, Decimal('8.50'))
        self.assertEqual(estimate.author, self.gip)
        self.assertIsNone(estimate.previous_norm_hours)
        self.assertEqual(estimate.source, TaskEstimate.Source.LOCAL)
        self.assertIsNotNone(estimate.updated_at)

        changes = list(TaskEstimateChange.objects.filter(estimate=estimate))
        self.assertEqual(len(changes), 1)
        self.assertIsNone(changes[0].norm_hours_old)
        self.assertEqual(changes[0].norm_hours_new, Decimal('8.50'))
        self.assertEqual(changes[0].author, self.gip)

    def test_change_estimate_keeps_previous_value_and_author(self):
        first = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )

        second = set_estimate(
            actor=self.admin, project=self.project, task=self.task_in_wave,
            norm_hours='12.25', comment='учли согласование',
        )

        self.assertEqual(second.pk, first.pk)
        self.assertEqual(second.norm_hours, Decimal('12.25'))
        self.assertEqual(second.previous_norm_hours, Decimal('8.00'))
        self.assertEqual(second.author, self.admin)

        changes = list(TaskEstimateChange.objects.filter(estimate=second).order_by('id'))
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[1].norm_hours_old, Decimal('8.00'))
        self.assertEqual(changes[1].norm_hours_new, Decimal('12.25'))
        self.assertEqual(changes[1].author, self.admin)
        self.assertEqual(changes[1].comment, 'учли согласование')

    def test_same_value_is_idempotent_and_writes_no_history(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8.00',
        )

        self.assertEqual(TaskEstimate.objects.filter(task=self.task_in_wave).count(), 1)
        self.assertEqual(TaskEstimateChange.objects.count(), 1)

    def test_invalid_values_are_rejected(self):
        for value in ('0', '0.00', '-3', 'abc', '', 'NaN', 'Infinity', '100000'):
            with self.subTest(value=value):
                with self.assertRaises(EstimateInputInvalid):
                    parse_norm_hours(value)

        with self.assertRaises(EstimateInputInvalid):
            set_estimate(
                actor=self.gip, project=self.project, task=self.task_in_wave,
                norm_hours=-1,
            )
        self.assertFalse(TaskEstimate.objects.exists())

    def test_bounds_are_accepted(self):
        self.assertEqual(parse_norm_hours('0.01'), Decimal('0.01'))
        self.assertEqual(parse_norm_hours('99999.99'), Decimal('99999.99'))

    def test_task_of_foreign_project_is_rejected(self):
        with self.assertRaises(EstimateInputInvalid):
            set_estimate(
                actor=self.gip, project=self.project, task=self.foreign_task,
                norm_hours='5',
            )
        self.assertFalse(TaskEstimate.objects.exists())

    def test_developer_cannot_change_estimate(self):
        self.assertFalse(can_manage_estimates(self.dev, self.project))
        with self.assertRaises(EstimateAccessDenied):
            set_estimate(
                actor=self.dev, project=self.project, task=self.task_in_wave,
                norm_hours='5',
            )
        self.assertFalse(TaskEstimate.objects.exists())

    def test_outsider_cannot_change_estimate(self):
        with self.assertRaises(EstimateAccessDenied):
            set_estimate(
                actor=self.outsider, project=self.project, task=self.task_in_wave,
                norm_hours='5',
            )

    def test_gip_value_is_linked_by_backlog_external_id(self):
        from storage.domain.spine_models import SpineBacklogItem

        SpineBacklogItem.objects.create(
            project=self.project,
            external_id='gip-backlog-aaa111',
            release_stage_external_id='stage-1',
            section_code='АР',
            formulation='Расчёт конструкций',
            estimate_norm_hours=Decimal('40.00'),
            priority=2,
            order_index=0,
            state='ready',
        )

        equal = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='40', backlog_external_id='gip-backlog-aaa111',
        )
        self.assertEqual(equal.source, TaskEstimate.Source.GIP)
        self.assertEqual(equal.gip_norm_hours, Decimal('40.00'))
        self.assertFalse(equal.is_local_adjustment)

        adjusted = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='55', backlog_external_id='gip-backlog-aaa111',
        )
        self.assertEqual(adjusted.source, TaskEstimate.Source.LOCAL)
        self.assertEqual(adjusted.gip_norm_hours, Decimal('40.00'))
        self.assertTrue(adjusted.is_local_adjustment)
        self.assertEqual(adjusted.previous_norm_hours, Decimal('40.00'))

    def test_unknown_backlog_external_id_is_rejected(self):
        with self.assertRaises(EstimateInputInvalid):
            set_estimate(
                actor=self.gip, project=self.project, task=self.task_in_wave,
                norm_hours='5', backlog_external_id='gip-backlog-missing',
            )
        self.assertFalse(TaskEstimate.objects.exists())

    def test_estimates_are_project_scoped(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        set_estimate(
            actor=self.gip, project=self.foreign_project, task=self.foreign_task,
            norm_hours='3',
        )

        mine = list(estimates_for_project(self.project))
        self.assertEqual([row.task_id for row in mine], [self.task_in_wave.pk])
        self.assertEqual(estimate_for_task(self.foreign_task).norm_hours, Decimal('3.00'))

    def test_totals_by_cycle(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave_2,
            norm_hours='2.5',
        )
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_no_wave,
            norm_hours='1',
        )

        totals = {row['wave_id']: row for row in norm_hours_totals_by_cycle_all(self.project)}
        self.assertEqual(totals[self.wave_1.pk]['total_norm_hours'], '8.00')
        self.assertEqual(totals[self.wave_2.pk]['total_norm_hours'], '2.50')
        self.assertEqual(totals[self.wave_2.pk]['tasks_count'], 1)


class CycleFilterTests(EstimateTestBase):
    """Фильтр «по циклам»: разбор значения, отбор и варианты списка."""

    def test_parse_cycle_filter(self):
        self.assertIsNone(parse_cycle_filter(None))
        self.assertIsNone(parse_cycle_filter(''))
        self.assertIsNone(parse_cycle_filter('abc'))
        self.assertIsNone(parse_cycle_filter('0'))
        self.assertEqual(parse_cycle_filter(CYCLE_FILTER_UNASSIGNED), CYCLE_FILTER_UNASSIGNED)
        self.assertEqual(parse_cycle_filter('42'), 42)

    def test_filter_tasks_by_cycle(self):
        tasks = [self.task_in_wave, self.task_in_wave_2, self.task_no_wave]

        self.assertEqual(len(filter_tasks_by_cycle(tasks, None)), 3)
        self.assertEqual(
            [t.pk for t in filter_tasks_by_cycle(tasks, self.wave_2.pk)],
            [self.task_in_wave_2.pk],
        )
        self.assertEqual(
            [t.pk for t in filter_tasks_by_cycle(tasks, CYCLE_FILTER_UNASSIGNED)],
            [self.task_no_wave.pk],
        )

    def test_cycle_choices_include_unassigned(self):
        choices = cycle_choices(self.project)
        values = [choice['value'] for choice in choices]
        self.assertEqual(values, [str(self.wave_1.pk), str(self.wave_2.pk), CYCLE_FILTER_UNASSIGNED])

    def test_estimates_map_is_single_query_per_call(self):
        set_estimate(actor=self.gip, project=self.project, task=self.task_in_wave, norm_hours='8')
        with self.assertNumQueries(1):
            mapping = estimates_by_task([self.task_in_wave.pk, self.task_in_wave_2.pk])
        self.assertEqual(list(mapping), [self.task_in_wave.pk])


class TaskEstimateApiTests(EstimateTestBase):
    """JSON-API оценок и фильтр «по циклам» в API."""

    def setUp(self):
        super().setUp()
        self.api_url = reverse('storage:task_estimates_api', args=[self.project.pk])
        self.tasks_api_url = reverse('storage:task_list_api', args=[self.project.pk])

    def test_gip_sets_estimate_via_api(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self.api_url,
            data={
                'task_id': self.task_in_wave.pk,
                'norm_hours': '8.5',
                'comment': 'оценка ГИПа',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['estimate']['norm_hours'], '8.50')
        self.assertEqual(payload['estimate']['author_id'], self.gip.pk)
        self.assertEqual(len(payload['history']), 1)
        self.assertEqual(payload['history'][0]['norm_hours_old'], None)

    def test_api_rejects_invalid_value(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self.api_url,
            data={'task_id': self.task_in_wave.pk, 'norm_hours': '0'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('оценка', response.json()['error'])

    def test_api_forbids_developer_write(self):
        self.client.force_login(self.dev)
        response = self.client.post(
            self.api_url,
            data={'task_id': self.task_in_wave.pk, 'norm_hours': '5'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TaskEstimate.objects.exists())

    def test_api_hides_foreign_project(self):
        """Чужой проект недоступен даже ГИПу другого проекта."""
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:task_estimates_api', args=[self.foreign_project.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['estimates'], [])

        foreign_url = reverse('storage:task_list_api', args=[self.foreign_project.pk])
        set_estimate(
            actor=self.gip, project=self.foreign_project, task=self.foreign_task,
            norm_hours='3',
        )
        listed = self.client.get(foreign_url).json()
        self.assertEqual([row['id'] for row in listed['tasks']], [self.foreign_task.pk])

        # Участник вне компании проекта не видит оценок вовсе.
        self.client.force_login(self.outsider)
        denied = self.client.get(foreign_url)
        self.assertIn(denied.status_code, (403, 404))

    def test_api_reads_estimates_filtered_by_cycle(self):
        set_estimate(actor=self.gip, project=self.project, task=self.task_in_wave, norm_hours='8')
        set_estimate(actor=self.gip, project=self.project, task=self.task_no_wave, norm_hours='1.5')
        self.client.force_login(self.gip)

        everything = self.client.get(self.api_url).json()
        self.assertEqual(len(everything['estimates']), 2)
        self.assertEqual(everything['total_norm_hours_project'], '9.50')

        only_first = self.client.get(self.api_url, {'cycle': self.wave_1.pk}).json()
        self.assertEqual([row['task_id'] for row in only_first['estimates']], [self.task_in_wave.pk])
        self.assertEqual(only_first['total_norm_hours_project'], '8.00')
        self.assertEqual(only_first['cycle_filter'], str(self.wave_1.pk))

        unassigned = self.client.get(self.api_url, {'cycle': CYCLE_FILTER_UNASSIGNED}).json()
        self.assertEqual([row['task_id'] for row in unassigned['estimates']], [self.task_no_wave.pk])

    def test_tasks_api_filters_by_cycle(self):
        self.client.force_login(self.gip)

        all_tasks = self.client.get(self.tasks_api_url).json()
        self.assertEqual(all_tasks['tasks_count'], 3)

        second = self.client.get(self.tasks_api_url, {'cycle': self.wave_2.pk}).json()
        self.assertEqual([row['id'] for row in second['tasks']], [self.task_in_wave_2.pk])
        self.assertEqual(second['cycle_filter'], str(self.wave_2.pk))

        unassigned = self.client.get(
            self.tasks_api_url, {'cycle': CYCLE_FILTER_UNASSIGNED},
        ).json()
        self.assertEqual([row['id'] for row in unassigned['tasks']], [self.task_no_wave.pk])


class TasksTabCycleFilterTests(EstimateTestBase):
    """Вкладка «Задания»: фильтр по циклу и колонка нормо-часов."""

    def _tab_url(self, **params):
        url = reverse('storage:project_detail', args=[self.project.pk]) + '?tab=tasks'
        extra = '&'.join(f'{key}={value}' for key, value in params.items())
        return f'{url}&{extra}' if extra else url

    def test_tasks_tab_filters_by_cycle(self):
        self.client.force_login(self.gip)

        response = self.client.get(self._tab_url(cycle=self.wave_1.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [task.pk for task in response.context['tasks']],
            [self.task_in_wave.pk],
        )
        self.assertEqual(response.context['task_cycle_filter_value'], str(self.wave_1.pk))

        unassigned = self.client.get(self._tab_url(cycle=CYCLE_FILTER_UNASSIGNED))
        self.assertEqual(
            [task.pk for task in unassigned.context['tasks']],
            [self.task_no_wave.pk],
        )

        everything = self.client.get(self._tab_url())
        self.assertEqual(len(everything.context['tasks']), 3)

    def test_tasks_tab_shows_estimate_and_author(self):
        set_estimate(actor=self.gip, project=self.project, task=self.task_in_wave, norm_hours='8.5')
        self.client.force_login(self.gip)

        response = self.client.get(self._tab_url(cycle=self.wave_1.pk))
        task = response.context['tasks'][0]
        self.assertEqual(task.estimate_norm_hours, Decimal('8.50'))
        self.assertEqual(task.estimate_author, self.gip)
        self.assertTrue(task.can_edit_estimate)
        self.assertContains(response, 'data-role="task-cycle-filter"')
        self.assertContains(response, '8,50')

    def test_developer_sees_estimate_without_edit_form(self):
        set_estimate(actor=self.gip, project=self.project, task=self.task_in_wave, norm_hours='8')
        # Исполнителю задание видно во «Входящих» (роль-фильтр по умолчанию
        # для не-ГИПа), поэтому он — assignee.
        self.task_in_wave.assignee = self.dev
        self.task_in_wave.save(update_fields=['assignee'])
        self.client.force_login(self.dev)

        response = self.client.get(self._tab_url(cycle=self.wave_1.pk))
        self.assertFalse(response.context['can_manage_estimates'])
        task = response.context['tasks'][0]
        self.assertFalse(task.can_edit_estimate)

    def test_form_post_saves_estimate_and_redirects(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:task_estimate_set', args=[self.project.pk, self.task_in_wave.pk]),
            {'norm_hours': '6.75', 'next': self._tab_url(cycle=self.wave_1.pk)},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'], self._tab_url(cycle=self.wave_1.pk),
        )
        estimate = estimate_for_task(self.task_in_wave)
        self.assertEqual(estimate.norm_hours, Decimal('6.75'))
        self.assertEqual(estimate.author, self.gip)

    def test_form_post_invalid_value_shows_error(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:task_estimate_set', args=[self.project.pk, self.task_in_wave.pk]),
            {'norm_hours': '-2'},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'должна быть больше нуля')
        self.assertFalse(TaskEstimate.objects.exists())

    def test_form_post_by_developer_is_forbidden(self):
        self.client.force_login(self.dev)
        response = self.client.post(
            reverse('storage:task_estimate_set', args=[self.project.pk, self.task_in_wave.pk]),
            {'norm_hours': '5'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(TaskEstimate.objects.exists())
