"""API и интерфейс шага 2 Ф2.1: скорость цикла и ручное решение расхождения.

Покрывает: JSON-API скорости отдаёт сумму по принятым комплектам, число
комплектов и счётчики расхождений; оба действия по расхождению доступны из
формы и меняют состояние в обе стороны; права проверяются (исполнителю —
403 на действие, кнопок решения он не видит); неизвестное действие — 400;
вкладки «Циклы» и «Задания» показывают скорость и пометку расхождения.
"""

from decimal import Decimal

from django.urls import reverse

from storage.domain.estimate_models import TaskEstimateChange
from storage.domain.services import estimate_for_task
from storage.tests.test_task_estimate_gip_decision import (
    EXTERNAL_ID,
    GIP_VALUE,
    GipDecisionTestBase,
)
from waves.domain.models import Increment


class CycleSpeedApiTests(GipDecisionTestBase):
    """JSON-API скорости цикла (К4, шаг 2)."""

    def _speed_api(self):
        url = reverse('storage:cycle_speed_api', args=[self.project.pk])
        return self.client.get(url).json()

    def _accept_increment(self, wave, number):
        return Increment.objects.create(
            project=self.project, wave=wave, number=number,
            name=f'Комплект {number}', status=Increment.Status.ACCEPTED,
            created_by=self.gip,
        )

    def test_speed_api_reports_accepted_increments_and_hours(self):
        self._accept_increment(self.wave_1, 1)
        self.client.force_login(self.gip)

        payload = self._speed_api()

        self.assertEqual(payload['summary']['norm_hours_cycles_with_acceptance'], '8.00')
        self.assertEqual(payload['summary']['accepted_increments_count'], 1)
        self.assertEqual(payload['summary']['cycles_accepted'], 1)
        self.assertEqual(payload['cycles'][0]['wave_id'], self.wave_1.pk)
        self.assertEqual(payload['cycles'][0]['accepted_increments_count'], 1)
        self.assertEqual(payload['discrepancy_counts']['discrepancies_open'], 1)
        self.assertTrue(payload['can_manage'])
        # «Не реализовано» названо явно: прогноз и отклонение от плана закрыты
        # шагом Ф2.2 (R5-часть 2), осталась только невыразимость принятости на
        # уровне задания (приближение скорости).
        # ``task_level_acceptance`` — признак приближения (MAJOR-1 аудита).
        self.assertEqual(
            payload['not_implemented'],
            ['task_level_acceptance'],
        )
        # Ф2.2: аналитика приходит теми же ключами, что и на панели цикла.
        self.assertEqual(payload['burn_up']['unit'], 'increments')
        self.assertEqual(payload['plan_deviation']['basis'], 'wave_end_date')
        self.assertIn('status', payload['forecast'])

    def test_speed_api_marks_approximation_and_basis(self):
        """Сводка несёт базу расчёта: без неё число читается как точное."""
        self._accept_increment(self.wave_1, 1)
        self.client.force_login(self.gip)

        summary = self._speed_api()['summary']

        self.assertIs(summary['approximation'], True)
        self.assertEqual(summary['basis'], 'cycles_with_acceptance')
        self.assertEqual(summary['increments_count'], 1)
        self.assertEqual(summary['accepted_increments_count'], 1)
        self.assertNotIn('accepted_norm_hours', summary)

    def test_speed_api_ignores_unaccepted_increments(self):
        Increment.objects.create(
            project=self.project, wave=self.wave_1, number=1,
            name='Черновик комплекта', status=Increment.Status.DRAFT,
            created_by=self.gip,
        )
        self.client.force_login(self.gip)

        payload = self._speed_api()

        self.assertEqual(payload['summary']['norm_hours_cycles_with_acceptance'], '0.00')
        self.assertIsNone(payload['summary']['norm_hours_per_accepted_cycle'])
        self.assertEqual(payload['cycles'][0]['accepted_increments_count'], 0)

    def test_estimates_api_exposes_discrepancy_counts(self):
        self.client.force_login(self.gip)
        payload = self.client.get(
            reverse('storage:task_estimates_api', args=[self.project.pk]),
        ).json()

        self.assertEqual(payload['discrepancy_counts']['discrepancies_total'], 1)
        self.assertEqual(payload['discrepancy_counts']['discrepancies_open'], 1)
        self.assertTrue(payload['estimates'][0]['has_open_discrepancy'])


class GipDecisionViewTests(GipDecisionTestBase):
    """Форма решения по расхождению: обе стороны и права."""

    def _decision_url(self, task=None):
        return reverse(
            'storage:task_estimate_gip_decision',
            args=[self.project.pk, (task or self.task_in_wave).pk],
        )

    def test_accept_gip_replaces_value_and_writes_history(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._decision_url(),
            {'decision': 'accept_gip', 'comment': 'приняли ГИП'},
        )

        self.assertEqual(response.status_code, 302)
        estimate = estimate_for_task(self.task_in_wave)
        self.assertEqual(estimate.norm_hours, Decimal(GIP_VALUE))
        self.assertFalse(estimate.has_open_discrepancy)
        last = TaskEstimateChange.objects.filter(estimate=estimate).order_by('id').last()
        self.assertEqual(last.kind, TaskEstimateChange.Kind.GIP_ACCEPTED)
        self.assertEqual(last.comment, 'приняли ГИП')

    def test_keep_local_keeps_value_and_records_decision(self):
        self.client.force_login(self.gip)
        self.client.post(
            self._decision_url(),
            {'decision': 'keep_local', 'comment': 'объём больше'},
        )

        estimate = estimate_for_task(self.task_in_wave)
        self.assertEqual(estimate.norm_hours, Decimal('8.00'))
        self.assertFalse(estimate.has_open_discrepancy)
        self.assertEqual(
            estimate.gip_decision, estimate.GipDecision.KEPT_LOCAL,
        )
        last = TaskEstimateChange.objects.filter(estimate=estimate).order_by('id').last()
        self.assertEqual(last.kind, TaskEstimateChange.Kind.GIP_REJECTED)

    def test_unknown_decision_is_bad_request(self):
        self.client.force_login(self.gip)
        response = self.client.post(self._decision_url(), {'decision': 'auto'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(estimate_for_task(self.task_in_wave).gip_decision, '')

    def test_developer_decision_is_forbidden(self):
        self.client.force_login(self.dev)
        response = self.client.post(
            self._decision_url(), {'decision': 'accept_gip'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            estimate_for_task(self.task_in_wave).norm_hours, Decimal('8.00'),
        )

    def test_anonymous_redirected_to_login(self):
        response = self.client.post(
            self._decision_url(), {'decision': 'accept_gip'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response['Location'])


class DiscrepancyUiTests(GipDecisionTestBase):
    """Вкладки проекта: скорость цикла и видимая пометка расхождения."""

    def _tab_url(self, tab, **params):
        url = reverse('storage:project_detail', args=[self.project.pk])
        query = f'?tab={tab}'
        for key, value in params.items():
            query += f'&{key}={value}'
        return url + query

    def test_tasks_tab_shows_prompt_and_both_actions(self):
        self.client.force_login(self.gip)
        response = self.client.get(self._tab_url('tasks', cycle=self.wave_1.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="estimate-discrepancy"')
        self.assertContains(response, 'data-role="estimate-accept-gip"')
        self.assertContains(response, 'data-role="estimate-keep-local"')

    def test_tasks_tab_hides_actions_from_developer(self):
        self.task_in_wave.assignee = self.dev
        self.task_in_wave.save(update_fields=['assignee'])
        self.client.force_login(self.dev)
        response = self.client.get(self._tab_url('tasks', cycle=self.wave_1.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="estimate-discrepancy"')
        self.assertNotContains(response, 'data-role="estimate-accept-gip"')

    def test_cycles_tab_shows_speed_and_open_discrepancies(self):
        Increment.objects.create(
            project=self.project, wave=self.wave_1, number=1,
            name='Комплект 1', status=Increment.Status.ACCEPTED,
            created_by=self.gip,
        )
        self.client.force_login(self.gip)
        response = self.client.get(self._tab_url('cycles'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="cycle-speed-summary"')
        self.assertContains(response, 'data-role="wave-speed"')
        self.assertContains(response, 'data-role="cycle-speed-discrepancies"')
        self.assertEqual(
            response.context['cycle_speed_summary']['norm_hours_cycles_with_acceptance'],
            Decimal('8.00'),
        )
        self.assertEqual(
            response.context['estimate_discrepancies']['discrepancies_open'], 1,
        )
        # MAJOR-2 аудита: подпись говорит правду — это н/ч циклов с приёмкой
        # (приближение), а не «принято нормо-часов».
        self.assertContains(response, 'н/ч циклов с приёмкой (приближение)')
        self.assertContains(response, 'data-role="cycle-speed-note"')
        self.assertContains(response, 'н/ч цикла')
        self.assertNotContains(response, 'принято нормо-часов')
        self.assertNotContains(response, 'н/ч принято')

    def test_tasks_tab_decision_form_lets_you_explain_why(self):
        """MAJOR-3 аудита: причину решения можно ввести из интерфейса."""
        self.client.force_login(self.gip)
        response = self.client.get(self._tab_url('tasks', cycle=self.wave_1.pk))

        self.assertContains(response, 'data-role="estimate-decision-form"')
        self.assertContains(response, 'name="comment"')
        self.assertContains(response, 'почему так решили', html=False)
        # Оба действия — кнопки одной формы с общим полем причины.
        self.assertContains(response, 'value="accept_gip"')
        self.assertContains(response, 'value="keep_local"')

    def test_saved_decision_comment_is_visible_in_history(self):
        """MAJOR-3 аудита: сохранённое «почему» выводится в интерфейсе."""
        self.client.force_login(self.gip)
        self.client.post(
            reverse(
                'storage:task_estimate_gip_decision',
                args=[self.project.pk, self.task_in_wave.pk],
            ),
            {'decision': 'keep_local', 'comment': 'объём вырос по факту'},
            follow=True,
        )
        response = self.client.get(self._tab_url('tasks', cycle=self.wave_1.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="estimate-decision-comment"')
        self.assertContains(response, 'объём вырос по факту')
