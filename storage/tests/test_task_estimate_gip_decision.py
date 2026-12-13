"""Ручное разрешение расхождения «оценка СОД ↔ снимок ГИП» — Ф2.1, шаг 2.

Решение владельца (23.12.2026): при расхождении нужна **замена с ручным
управлением** — решение принимает человек, а не автоматика. Снимок ГИП
локальную оценку не перетирает никогда; принять значение ГИП или оставить
своё можно только явным действием с записью в append-only историю.

Покрывает: принятие ГИП меняет значение и пишет историю (кто/когда/что/
почему); отклонение оставляет локальное и снимает пометку «неразрешено»;
повторный приём К1 локальное не перетирает и снимает устаревшее решение;
повторные вызовы идемпотентны; права на оба действия проверяются; отказы
(нет снимка ГИП, нет расхождения, нет оценки) дают внятную ошибку.
"""

from decimal import Decimal

from storage.domain.estimate_models import TaskEstimate, TaskEstimateChange
from storage.domain.services import (
    EstimateAccessDenied,
    EstimateInputInvalid,
    accept_gip_estimate,
    discrepancy_counts,
    estimate_for_task,
    keep_local_estimate,
    set_estimate,
    sync_gip_snapshots,
)
from storage.tests.test_task_estimates import EstimateTestBase

# Ключ обмена К1: элемент состава работ ГИП с оценкой 40 нормо-часов.
EXTERNAL_ID = 'gip-estimate-speed-001'
GIP_VALUE = '40.00'


class GipDecisionTestBase(EstimateTestBase):
    """Задание с привязкой к элементу состава работ и живым расхождением."""

    def setUp(self):
        super().setUp()
        self._bind_gip_item()
        estimate = set_estimate(
            actor=self.gip,
            project=self.project,
            task=self.task_in_wave,
            norm_hours='8',
            backlog_external_id=EXTERNAL_ID,
        )
        self.assertEqual(estimate.gip_norm_hours, Decimal(GIP_VALUE))
        self.assertTrue(estimate.has_open_discrepancy)

    def _bind_gip_item(self):
        from storage.domain.spine_models import SpineBacklogItem

        SpineBacklogItem.objects.create(
            project=self.project,
            external_id=EXTERNAL_ID,
            section_code='АР',
            formulation='Раздел АР, комплект 1',
            estimate_norm_hours=Decimal(GIP_VALUE),
            priority=3,
            order_index=1,
            state='ready',
        )

    def _estimate(self):
        return estimate_for_task(self.task_in_wave)

    def _changes(self):
        return list(
            TaskEstimateChange.objects.filter(estimate=self._estimate())
            .order_by('id')
        )


class AcceptGipTests(GipDecisionTestBase):
    """Явное принятие значения ГИП: замена + история."""

    def test_accept_gip_replaces_local_and_writes_history(self):
        estimate = accept_gip_estimate(
            actor=self.admin,
            project=self.project,
            task=self.task_in_wave,
            comment='ГИП настоял на своей оценке',
        )

        self.assertEqual(estimate.norm_hours, Decimal(GIP_VALUE))
        self.assertEqual(estimate.previous_norm_hours, Decimal('8.00'))
        self.assertEqual(estimate.source, TaskEstimate.Source.GIP)
        self.assertEqual(estimate.gip_decision, TaskEstimate.GipDecision.ACCEPTED_GIP)
        self.assertEqual(estimate.gip_decision_by, self.admin)
        self.assertIsNotNone(estimate.gip_decision_at)
        self.assertEqual(estimate.gip_decision_comment, 'ГИП настоял на своей оценке')
        self.assertFalse(estimate.has_open_discrepancy)

        last = self._changes()[-1]
        self.assertEqual(last.kind, TaskEstimateChange.Kind.GIP_ACCEPTED)
        self.assertEqual(last.actor_kind, TaskEstimateChange.ActorKind.USER)
        self.assertEqual(last.norm_hours_old, Decimal('8.00'))
        self.assertEqual(last.norm_hours_new, Decimal(GIP_VALUE))
        self.assertEqual(last.author, self.admin)
        self.assertEqual(last.comment, 'ГИП настоял на своей оценке')

    def test_accept_gip_is_idempotent(self):
        accept_gip_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )
        rows_before = len(self._changes())

        accept_gip_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )

        self.assertEqual(len(self._changes()), rows_before)
        self.assertEqual(self._estimate().norm_hours, Decimal(GIP_VALUE))

    def test_accept_gip_requires_snapshot_and_estimate(self):
        with self.assertRaises(EstimateInputInvalid):
            # Оценки у задания нет вовсе.
            accept_gip_estimate(
                actor=self.gip, project=self.project, task=self.task_in_wave_2,
            )

        estimate = TaskEstimate.objects.create(
            project=self.project,
            task=self.task_no_wave,
            norm_hours=Decimal('5.00'),
        )
        with self.assertRaises(EstimateInputInvalid):
            # Оценка есть, но снимка ГИП нет — принимать нечего.
            accept_gip_estimate(
                actor=self.gip, project=self.project, task=self.task_no_wave,
            )
        self.assertEqual(estimate.norm_hours, Decimal('5.00'))

    def test_developer_cannot_accept_gip(self):
        with self.assertRaises(EstimateAccessDenied):
            accept_gip_estimate(
                actor=self.dev, project=self.project, task=self.task_in_wave,
            )
        self.assertEqual(self._estimate().norm_hours, Decimal('8.00'))


class KeepLocalTests(GipDecisionTestBase):
    """Явный отказ от снимка ГИП: локальное остаётся, решение — в истории."""

    def test_keep_local_keeps_value_and_records_decision(self):
        estimate = keep_local_estimate(
            actor=self.gip,
            project=self.project,
            task=self.task_in_wave,
            comment='у СОД больше объёма по факту',
        )

        self.assertEqual(estimate.norm_hours, Decimal('8.00'))
        self.assertEqual(estimate.gip_norm_hours, Decimal(GIP_VALUE))
        self.assertEqual(estimate.gip_decision, TaskEstimate.GipDecision.KEPT_LOCAL)
        self.assertEqual(estimate.gip_decision_gip_value, Decimal(GIP_VALUE))
        self.assertEqual(estimate.gip_decision_by, self.gip)
        self.assertFalse(estimate.has_open_discrepancy)

        last = self._changes()[-1]
        self.assertEqual(last.kind, TaskEstimateChange.Kind.GIP_REJECTED)
        self.assertEqual(last.norm_hours_new, Decimal('8.00'))
        self.assertEqual(last.gip_norm_hours_new, Decimal(GIP_VALUE))
        self.assertEqual(last.comment, 'у СОД больше объёма по факту')
        self.assertEqual(last.author, self.gip)

        counts = discrepancy_counts(self.project)
        self.assertEqual(counts['discrepancies_total'], 1)
        self.assertEqual(counts['discrepancies_open'], 0)

    def test_keep_local_is_idempotent(self):
        keep_local_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )
        rows_before = len(self._changes())

        keep_local_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )

        self.assertEqual(len(self._changes()), rows_before)

    def test_keep_local_rejected_when_no_discrepancy(self):
        accept_gip_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )
        with self.assertRaises(EstimateInputInvalid):
            keep_local_estimate(
                actor=self.gip, project=self.project, task=self.task_in_wave,
            )

    def test_admin_can_keep_local_but_developer_cannot(self):
        with self.assertRaises(EstimateAccessDenied):
            keep_local_estimate(
                actor=self.dev, project=self.project, task=self.task_in_wave,
            )
        estimate = keep_local_estimate(
            actor=self.admin, project=self.project, task=self.task_in_wave,
        )
        self.assertEqual(estimate.gip_decision_by, self.admin)


class K1ResyncTests(GipDecisionTestBase):
    """Переприём К1: локальное не перетирается, устаревшее решение снимается."""

    def _apply_new_gip(self, value):
        from storage.domain.spine_models import SpineBacklogItem

        SpineBacklogItem.objects.filter(
            project=self.project, external_id=EXTERNAL_ID,
        ).update(estimate_norm_hours=Decimal(value))
        sync_gip_snapshots(self.project, [EXTERNAL_ID])

    def test_new_snapshot_does_not_overwrite_local_value(self):
        self._apply_new_gip('52.00')

        estimate = self._estimate()
        self.assertEqual(estimate.norm_hours, Decimal('8.00'))
        self.assertEqual(estimate.gip_norm_hours, Decimal('52.00'))
        self.assertTrue(estimate.has_open_discrepancy)

    def test_new_snapshot_clears_stale_decision(self):
        keep_local_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )
        self.assertFalse(self._estimate().has_open_discrepancy)

        self._apply_new_gip('52.00')

        estimate = self._estimate()
        self.assertEqual(estimate.gip_decision, TaskEstimate.GipDecision.NONE)
        self.assertIsNone(estimate.gip_decision_gip_value)
        self.assertTrue(estimate.has_open_discrepancy)
        self.assertEqual(
            discrepancy_counts(self.project)['discrepancies_open'], 1,
        )

    def test_local_edit_clears_stale_decision(self):
        keep_local_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
        )

        set_estimate(
            actor=self.gip, project=self.project, task=self.task_in_wave,
            norm_hours='9',
        )

        estimate = self._estimate()
        self.assertEqual(estimate.gip_decision, TaskEstimate.GipDecision.NONE)
        self.assertTrue(estimate.has_open_discrepancy)
