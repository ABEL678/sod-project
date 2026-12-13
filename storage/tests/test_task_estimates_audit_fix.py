"""Правки по вердикту аудита Ф2.1 (B-1 и важные пункты I-1…I-7, S-1).

Покрывает ровно те инварианты, которых не было в шаге 1:

* B-1 — правка значения без ``backlog_external_id`` **не** теряет привязку к
  К1 и снимок оценки ГИП; явное открепление пишется отдельной записью
  истории;
* I-1 — ``1e100``/``1e30``/``NaN``/``inf`` дают внятный отказ (400), а не 500;
* I-2 — верхняя граница нормо-часов держится в БД, а не только в сервисе;
* I-3 — история оценок append-only: правка/удаление запрещены на модели и в
  БД (триггер), каскад от задания её не удаляет (``PROTECT``);
* I-4 — переприём К1 обновляет снимок оценки ГИП и не затирает локальную
  правку;
* I-5 — привязку к элементу состава работ можно задать из интерфейса;
* I-6 — «все оценки цикла» и «оценки принятых циклов» — разные агрегаты;
* I-7 — два разных ``total_norm_hours`` названы по-разному;
* S-1 — есть читаемый путь к полной истории (API по заданию).
"""

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.utils import DatabaseError
from django.urls import reverse

from storage.domain.estimate_models import (
    EstimateHistoryImmutable,
    TaskEstimate,
    TaskEstimateChange,
)
from storage.domain.services import (
    SCHEMA_BACKLOG,
    apply_backlog,
    estimate_for_task,
    norm_hours_totals_by_cycle_accepted,
    norm_hours_totals_by_cycle_all,
    parse_norm_hours,
    set_estimate,
    sync_gip_snapshots,
    EstimateInputInvalid,
)
from storage.domain.spine_models import SpineBacklogItem
from storage.tests.test_task_estimates import EstimateTestBase
from waves.domain.models import Wave

EXTERNAL_ID = 'gip-estimate-001'


def _item_payload(external_id=EXTERNAL_ID, estimate='40.00', section_code='АР'):
    """Элемент конверта К1 по §1.1 (только обязательные поля + оценка)."""
    return {
        'external_id': external_id,
        'section_code': section_code,
        'formulation': 'Расчёт конструкций',
        'estimate_norm_hours': estimate,
        'priority': 2,
        'order_index': 0,
        'state': 'ready',
    }


class BindingSafetyTests(EstimateTestBase):
    """B-1: привязка к К1 и снимок ГИП не теряются молча."""

    def setUp(self):
        super().setUp()
        SpineBacklogItem.objects.create(
            project=self.project,
            external_id=EXTERNAL_ID,
            release_stage_external_id='stage-1',
            section_code='АР',
            formulation='Расчёт конструкций',
            estimate_norm_hours=Decimal('40.00'),
            priority=2,
            order_index=0,
            state='ready',
        )
        self.linked = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='40', backlog_external_id=EXTERNAL_ID,
        )
        self.assertEqual(self.linked.gip_norm_hours, Decimal('40.00'))

    def test_edit_without_binding_keeps_link_and_gip_snapshot(self):
        # Значение передано, ключа привязки в вызове нет — привязка и снимок
        # ГИП должны сохраниться (раньше обнулялись молча — B-1).
        changed = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='55',
        )

        self.assertEqual(changed.backlog_external_id, EXTERNAL_ID)
        self.assertEqual(changed.gip_norm_hours, Decimal('40.00'))
        self.assertEqual(changed.norm_hours, Decimal('55.00'))
        self.assertEqual(changed.source, TaskEstimate.Source.LOCAL)
        self.assertTrue(changed.is_local_adjustment)
        # Запись истории — только о значении: привязку не трогали.
        kinds = list(
            TaskEstimateChange.objects.filter(estimate=changed)
            .values_list('kind', flat=True)
        )
        self.assertEqual(kinds.count(TaskEstimateChange.Kind.BINDING), 0)

    def test_api_edit_without_binding_keeps_link(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:task_estimates_api', args=[self.project.pk]),
            data={'task_id': self.task_in_wave.pk, 'norm_hours': '55'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)

        estimate = estimate_for_task(self.task_in_wave)
        self.assertEqual(estimate.backlog_external_id, EXTERNAL_ID)
        self.assertEqual(estimate.gip_norm_hours, Decimal('40.00'))
        self.assertEqual(estimate.norm_hours, Decimal('55.00'))

    def test_explicit_detach_is_recorded_in_history(self):
        # Пустой ключ в теле — осознанное открепление; снимок ГИП уходит и
        # факт остаётся в истории (кто/когда/что было).
        detached = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='55', backlog_external_id='',
        )

        self.assertEqual(detached.backlog_external_id, '')
        self.assertIsNone(detached.gip_norm_hours)
        row = TaskEstimateChange.objects.get(
            estimate=detached, kind=TaskEstimateChange.Kind.BINDING,
        )
        self.assertEqual(row.backlog_external_id_old, EXTERNAL_ID)
        self.assertEqual(row.backlog_external_id_new, '')
        self.assertEqual(row.author, self.gip)
        self.assertIsNotNone(row.created_at)

    def test_binding_change_does_not_rewrite_previous_value(self):
        # S-2: смена только привязки не должна показывать «было 40» как
        # правку значения.
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='40',
        )
        rebound = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='40', backlog_external_id=EXTERNAL_ID,
        )

        self.assertEqual(rebound.norm_hours, Decimal('40.00'))
        self.assertIsNone(rebound.previous_norm_hours)
        self.assertEqual(rebound.backlog_external_id, EXTERNAL_ID)


class BoundsTests(EstimateTestBase):
    """I-1/I-2: внятный отказ на переполнение и граница в БД."""

    def test_huge_and_non_finite_values_are_rejected(self):
        for raw in ('1e100', '1e30', 'inf', '-inf', 'NaN', 'Infinity', 1e100):
            with self.subTest(raw=raw):
                with self.assertRaises(EstimateInputInvalid):
                    parse_norm_hours(raw)

    def test_bound_values_are_accepted(self):
        self.assertEqual(parse_norm_hours('99999.99'), Decimal('99999.99'))
        self.assertEqual(parse_norm_hours('0.01'), Decimal('0.01'))

    def test_api_returns_400_not_500_on_overflow(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:task_estimates_api', args=[self.project.pk]),
            data={'task_id': self.task_in_wave.pk, 'norm_hours': '1e100'},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('максимум', response.json()['error'])
        self.assertFalse(TaskEstimate.objects.exists())

    def test_database_rejects_value_above_upper_bound(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskEstimate.objects.create(
                project=self.project,
                task=self.task_in_wave,
                norm_hours=Decimal('100000.00'),
            )

    def test_database_rejects_gip_snapshot_above_upper_bound(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskEstimate.objects.filter(task=self.task_in_wave).update(
                gip_norm_hours=Decimal('1000000.00'),
            )


class AppendOnlyHistoryTests(EstimateTestBase):
    """I-3: историю нельзя переписать, удалить или потерять каскадом."""

    def setUp(self):
        super().setUp()
        self.estimate = set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='9.5',
        )
        self.change = (
            TaskEstimateChange.objects
            .filter(estimate=self.estimate, kind=TaskEstimateChange.Kind.VALUE)
            .order_by('-id')
            .first()
        )
        self.assertIsNotNone(self.change)

    def test_history_row_cannot_be_updated(self):
        self.change.comment = 'подмена'
        with self.assertRaises(EstimateHistoryImmutable):
            self.change.save()

    def test_history_row_cannot_be_deleted(self):
        with self.assertRaises(EstimateHistoryImmutable):
            self.change.delete()

    def test_history_queryset_cannot_be_updated_or_deleted(self):
        with self.assertRaises(EstimateHistoryImmutable):
            TaskEstimateChange.objects.filter(pk=self.change.pk).update(
                norm_hours_new=Decimal('1.00'),
            )
        with self.assertRaises(EstimateHistoryImmutable):
            TaskEstimateChange.objects.filter(pk=self.change.pk).delete()
        self.assertEqual(
            TaskEstimateChange.objects.get(pk=self.change.pk).norm_hours_new,
            Decimal('9.50'),
        )

    def test_database_trigger_blocks_raw_update_and_delete(self):
        from django.db import connection

        with self.assertRaises(DatabaseError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    'UPDATE storage_task_estimate_change SET comment = %s WHERE id = %s',
                    ['подмена', self.change.pk],
                )
        with self.assertRaises(DatabaseError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    'DELETE FROM storage_task_estimate_change WHERE id = %s',
                    [self.change.pk],
                )
        self.assertTrue(TaskEstimateChange.objects.filter(pk=self.change.pk).exists())

    def test_history_is_protected_from_cascade_delete(self):
        # PROTECT: история не «уезжает» вместе с оценкой/заданием.
        from django.db.models import ProtectedError

        with self.assertRaises(ProtectedError):
            self.estimate.delete()
        self.assertTrue(TaskEstimateChange.objects.filter(pk=self.change.pk).exists())


class K1ResyncTests(EstimateTestBase):
    """I-4: переприём К1 обновляет снимок ГИП, но не затирает локальную правку."""

    def _accept(self, estimate='40.00'):
        return apply_backlog(
            project=self.project,
            payload_version=SCHEMA_BACKLOG,
            release_stage_external_id='stage-1',
            items=[_item_payload(estimate=estimate)],
        )

    def test_reaccept_refreshes_snapshot_and_keeps_local_value(self):
        outcome = self._accept('40.00')
        self.assertEqual(outcome.accepted, 1)

        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='55', backlog_external_id=EXTERNAL_ID,
        )

        outcome = self._accept('50.00')
        self.assertEqual(outcome.accepted, 1)

        estimate = estimate_for_task(self.task_in_wave)
        # Локальная правка цела, снимок ГИП — новый, расхождение видно.
        self.assertEqual(estimate.norm_hours, Decimal('55.00'))
        self.assertEqual(estimate.gip_norm_hours, Decimal('50.00'))
        self.assertEqual(estimate.source, TaskEstimate.Source.LOCAL)
        self.assertTrue(estimate.is_local_adjustment)

        row = TaskEstimateChange.objects.get(
            estimate=estimate, kind=TaskEstimateChange.Kind.GIP_SNAPSHOT,
            actor_kind=TaskEstimateChange.ActorKind.SYSTEM_K1,
        )
        self.assertEqual(row.gip_norm_hours_old, Decimal('40.00'))
        self.assertEqual(row.gip_norm_hours_new, Decimal('50.00'))

    def test_reaccept_without_local_edit_marks_source_gip(self):
        self._accept('40.00')
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='40', backlog_external_id=EXTERNAL_ID,
        )
        self._accept('40.00')

        estimate = estimate_for_task(self.task_in_wave)
        # ГИП прислал ровно то же значение — оценка снова «из ГИП».
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='40', backlog_external_id=EXTERNAL_ID,
        )
        self.assertEqual(estimate.norm_hours, Decimal('40.00'))
        self.assertEqual(estimate.gip_norm_hours, Decimal('40.00'))
        self.assertEqual(estimate.source, TaskEstimate.Source.GIP)

    def test_sync_returns_zero_when_snapshot_is_current(self):
        self._accept('40.00')
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='55', backlog_external_id=EXTERNAL_ID,
        )
        self.assertEqual(
            sync_gip_snapshots(self.project, [EXTERNAL_ID, 'не-наш']), 0,
        )


class TotalsAndNamingTests(EstimateTestBase):
    """I-6/I-7: разные понятия — разные имена."""

    def test_accepted_totals_ignore_open_cycle(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave_2,
            norm_hours='2.5',
        )
        # Статус цикла в рабочем коде меняют только сервисы контура циклов
        # (waves.Wave.save); в тесте пишем напрямую — это артефакт теста.
        Wave.objects.filter(pk=self.wave_1.pk).update(status=Wave.Status.CLOSED)
        self.wave_1.refresh_from_db()

        all_totals = {row['wave_id']: row for row in norm_hours_totals_by_cycle_all(self.project)}
        accepted = {row['wave_id']: row for row in norm_hours_totals_by_cycle_accepted(self.project)}

        self.assertEqual(all_totals[self.wave_2.pk]['total_norm_hours'], '2.50')
        self.assertNotIn(self.wave_2.pk, accepted)
        self.assertEqual(accepted[self.wave_1.pk]['total_norm_hours'], '8.00')

    def test_api_uses_two_distinct_total_names(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        self.client.force_login(self.gip)

        payload = self.client.get(
            reverse('storage:task_estimates_api', args=[self.project.pk]),
        ).json()
        self.assertEqual(payload['total_norm_hours_project'], '8.00')
        self.assertNotIn('total_norm_hours', payload)
        self.assertIn('totals_by_cycle_all', payload)
        self.assertIn('totals_by_cycle_accepted', payload)
        self.assertNotIn('totals_by_cycle', payload)

        tasks_payload = self.client.get(
            reverse('storage:task_list_api', args=[self.project.pk]),
        ).json()
        self.assertEqual(tasks_payload['total_norm_hours_filtered'], '8.00')
        self.assertNotIn('total_norm_hours', tasks_payload)


class HistoryApiTests(EstimateTestBase):
    """S-1: читаемый путь к полной истории оценок задания."""

    def test_history_api_returns_full_history(self):
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='8',
        )
        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='9.5', comment='уточнили объём',
        )
        self.client.force_login(self.dev)

        response = self.client.get(reverse(
            'storage:task_estimate_history_api',
            args=[self.project.pk, self.task_in_wave.pk],
        ))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['estimate']['norm_hours'], '9.50')
        self.assertEqual(len(payload['history']), 2)
        newest = payload['history'][0]
        self.assertEqual(newest['kind'], 'value')
        self.assertEqual(newest['comment'], 'уточнили объём')
        self.assertIn('оценка:', newest['description'])

    def test_history_api_for_unestimated_task_is_empty(self):
        self.client.force_login(self.gip)
        response = self.client.get(reverse(
            'storage:task_estimate_history_api',
            args=[self.project.pk, self.task_no_wave.pk],
        ))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()['estimate'])
        self.assertEqual(response.json()['history'], [])

    def test_history_api_hides_foreign_project(self):
        self.client.force_login(self.outsider)
        response = self.client.get(reverse(
            'storage:task_estimate_history_api',
            args=[self.project.pk, self.task_in_wave.pk],
        ))
        self.assertIn(response.status_code, (403, 404))


class UiBindingTests(EstimateTestBase):
    """I-5: привязку к элементу состава работ можно задать из интерфейса."""

    def setUp(self):
        super().setUp()
        SpineBacklogItem.objects.create(
            project=self.project,
            external_id=EXTERNAL_ID,
            release_stage_external_id='stage-1',
            section_code='АР',
            formulation='Расчёт конструкций',
            estimate_norm_hours=Decimal('40.00'),
            priority=2,
            order_index=0,
            state='ready',
        )

    def _tab_url(self):
        return (
            reverse('storage:project_detail', args=[self.project.pk])
            + '?tab=tasks'
        )

    def test_tab_shows_backlog_selector_with_items(self):
        self.client.force_login(self.gip)
        response = self.client.get(self._tab_url())

        self.assertContains(response, 'data-role="task-estimate-backlog"')
        self.assertContains(response, EXTERNAL_ID)
        self.assertIn(
            EXTERNAL_ID,
            [item['external_id'] for item in response.context['backlog_choices']],
        )

    def test_form_post_links_task_to_backlog_item(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('storage:task_estimate_set', args=[self.project.pk, self.task_in_wave.pk]),
            {'norm_hours': '55', 'backlog_external_id': EXTERNAL_ID},
        )

        self.assertEqual(response.status_code, 302)
        estimate = estimate_for_task(self.task_in_wave)
        self.assertEqual(estimate.backlog_external_id, EXTERNAL_ID)
        self.assertEqual(estimate.gip_norm_hours, Decimal('40.00'))
        self.assertTrue(estimate.is_local_adjustment)

    def test_form_without_binding_field_keeps_existing_link(self):
        self.client.force_login(self.gip)
        self.client.post(
            reverse('storage:task_estimate_set', args=[self.project.pk, self.task_in_wave.pk]),
            {'norm_hours': '40', 'backlog_external_id': EXTERNAL_ID},
        )
        self.client.post(
            reverse('storage:task_estimate_set', args=[self.project.pk, self.task_in_wave.pk]),
            {'norm_hours': '55'},
        )

        estimate = estimate_for_task(self.task_in_wave)
        self.assertEqual(estimate.backlog_external_id, EXTERNAL_ID)
        self.assertEqual(estimate.gip_norm_hours, Decimal('40.00'))
