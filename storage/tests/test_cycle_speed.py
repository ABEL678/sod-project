"""Скорость цикла из оценок принятых комплектов — Ф2.1, шаг 2 (К4).

Покрывает: сумма нормо-часов по циклам с принятыми комплектами
(``accepted`` / ``accepted_with_remarks``) и число комплектов рядом с суммой;
черновик, готовый, предъявленный и отклонённый комплект в скорость не входят;
статус берётся по журналу ``IncrementStatusLog`` с резервом на поле
(§5.8.1 п. 9); задания без цикла и оценки чужих проектов не участвуют;
набор статусов совпадает с набором снимка К3 (одно понятие — одно правило).
"""

from datetime import date
from decimal import Decimal

from storage.domain.services import cycle_speed, speed_payload
from storage.tests.test_task_estimates import EstimateTestBase
from waves.domain import k3_sets
from waves.domain.models import Increment, IncrementStatusLog

TODAY = date(2026, 12, 13)


class CycleSpeedTests(EstimateTestBase):
    """Расчёт скорости цикла: только принятые комплекты, число — проверяемо."""

    def _increment(self, wave, number, status=Increment.Status.DRAFT):
        return Increment.objects.create(
            project=self.project,
            wave=wave,
            number=number,
            name=f'Комплект {number}',
            status=status,
            created_by=self.gip,
        )

    def _speed_by_wave(self, data):
        return {row['wave_id']: row for row in data['cycles']}

    def test_accepted_increment_puts_cycle_into_speed(self):
        self._increment(self.wave_1, 1, Increment.Status.ACCEPTED)
        self._set(self.task_in_wave, '8')

        data = cycle_speed(self.project)
        row = self._speed_by_wave(data)[self.wave_1.pk]

        self.assertTrue(row['is_accepted'])
        self.assertEqual(row['accepted_increments_count'], 1)
        self.assertEqual(row['increments_count'], 1)
        self.assertEqual(row['tasks_count'], 1)
        self.assertEqual(row['norm_hours_cycles_with_acceptance'], Decimal('8.00'))
        self.assertEqual(data['summary']['cycles_accepted'], 1)
        self.assertEqual(data['summary']['norm_hours_cycles_with_acceptance'], Decimal('8.00'))
        self.assertEqual(data['summary']['accepted_increments_count'], 1)
        self.assertEqual(
            data['summary']['norm_hours_per_accepted_cycle'], Decimal('8.00'),
        )

    def test_accepted_with_remarks_is_accepted(self):
        self._increment(
            self.wave_1, 1, Increment.Status.ACCEPTED_WITH_REMARKS,
        )
        self._set(self.task_in_wave, '5.50')

        data = cycle_speed(self.project)
        row = self._speed_by_wave(data)[self.wave_1.pk]
        self.assertTrue(row['is_accepted'])
        self.assertEqual(row['norm_hours_cycles_with_acceptance'], Decimal('5.50'))

    def test_unaccepted_increments_do_not_count(self):
        # Черновик, готовый, предъявленный и отклонённый — не принято.
        self._increment(self.wave_1, 1, Increment.Status.DRAFT)
        self._increment(self.wave_1, 2, Increment.Status.READY)
        self._increment(self.wave_1, 3, Increment.Status.PRESENTED)
        self._increment(self.wave_1, 4, Increment.Status.REJECTED)
        self._set(self.task_in_wave, '8')

        data = cycle_speed(self.project)
        row = self._speed_by_wave(data)[self.wave_1.pk]

        self.assertFalse(row['is_accepted'])
        self.assertEqual(row['accepted_increments_count'], 0)
        self.assertEqual(row['norm_hours_cycles_with_acceptance'], Decimal('0'))
        # Черновики не влияют на скорость: сводка пуста, а не «работали 8 часов».
        self.assertEqual(data['summary']['cycles_accepted'], 0)
        self.assertEqual(data['summary']['norm_hours_cycles_with_acceptance'], Decimal('0'))
        self.assertIsNone(data['summary']['norm_hours_per_accepted_cycle'])
        # При этом сырая сумма цикла по-прежнему видна — вкладка не врёт.
        self.assertEqual(row['norm_hours'], Decimal('8.00'))

    def test_status_taken_from_status_log(self):
        """§5.8.1 п. 9: журнал важнее поля, а без журнала — резерв на поле."""
        increment = self._increment(self.wave_1, 1, Increment.Status.DRAFT)
        for new_status in (
            Increment.Status.READY,
            Increment.Status.PRESENTED,
            Increment.Status.ACCEPTED,
        ):
            IncrementStatusLog.objects.create(
                increment=increment,
                old_status=increment.status,
                new_status=new_status,
                changed_by=self.gip,
            )
            Increment.objects.filter(pk=increment.pk).update(status=new_status)

        self._set(self.task_in_wave, '12')
        data = cycle_speed(self.project)
        self.assertTrue(self._speed_by_wave(data)[self.wave_1.pk]['is_accepted'])

    def test_tasks_without_cycle_are_ignored(self):
        self._increment(self.wave_1, 1, Increment.Status.ACCEPTED)
        self._set(self.task_in_wave, '8')
        self._set(self.task_no_wave, '100')

        data = cycle_speed(self.project)
        self.assertEqual(
            [row['wave_id'] for row in data['cycles']], [self.wave_1.pk],
        )
        self.assertEqual(data['summary']['norm_hours_cycles_with_acceptance'], Decimal('8.00'))

    def test_open_cycle_without_increments_is_listed_but_not_counted(self):
        self._set(self.task_in_wave_2, '4')

        data = cycle_speed(self.project)
        row = self._speed_by_wave(data)[self.wave_2.pk]
        self.assertFalse(row['is_accepted'])
        self.assertEqual(row['norm_hours'], Decimal('4.00'))
        self.assertEqual(data['summary']['norm_hours_per_accepted_cycle'], None)

    def test_accepted_statuses_match_spine_snapshot(self):
        """Одно понятие «принято» не должно разъезжаться между модулями."""
        self.assertEqual(
            set(k3_sets.ACCEPTED_STATUSES),
            {status for status in self._ours()},
        )

    def _ours(self):
        from storage.domain.services.cycle_speed import ACCEPTED_INCREMENT_STATUSES

        return ACCEPTED_INCREMENT_STATUSES

    def test_payload_renders_decimal_strings(self):
        self._increment(self.wave_1, 1, Increment.Status.ACCEPTED)
        self._set(self.task_in_wave, '8.25', )

        payload = speed_payload(cycle_speed(self.project))

        self.assertEqual(
            payload['summary']['norm_hours_cycles_with_acceptance'], '8.25',
        )
        self.assertEqual(
            payload['summary']['norm_hours_per_accepted_cycle'], '8.25',
        )
        self.assertEqual(payload['cycles'][0]['norm_hours'], '8.25')

    def test_summary_marks_the_value_as_approximation(self):
        """MAJOR-1 аудита: приближение помечено в данных, а не только в докстринге."""
        self._increment(self.wave_1, 1, Increment.Status.ACCEPTED)
        self._set(self.task_in_wave, '8')

        payload = speed_payload(cycle_speed(self.project))
        summary = payload['summary']

        self.assertIs(summary['approximation'], True)
        self.assertEqual(summary['basis'], 'cycles_with_acceptance')
        # Счётчики, по которым цифру видно насквозь.
        self.assertEqual(summary['cycles_accepted'], 1)
        self.assertEqual(summary['cycles_total'], len(payload['cycles']))
        self.assertEqual(summary['increments_count'], 1)
        self.assertEqual(summary['accepted_increments_count'], 1)
        # Старого имени «принятые нормо-часы» не осталось ни в сводке, ни в строке.
        self.assertNotIn('accepted_norm_hours', summary)
        self.assertNotIn('accepted_norm_hours', payload['cycles'][0])

    def test_one_accepted_of_two_increments_counts_whole_cycle(self):
        """Принят 1 комплект из 2 — в сумму идут н/ч всего цикла (приближение)."""
        self._increment(self.wave_1, 1, Increment.Status.ACCEPTED)
        self._increment(self.wave_1, 2, Increment.Status.PRESENTED)
        self._set(self.task_in_wave, '8')

        row = self._speed_by_wave(cycle_speed(self.project))[self.wave_1.pk]

        self.assertEqual(row['accepted_increments_count'], 1)
        self.assertEqual(row['increments_count'], 2)
        self.assertEqual(
            row['norm_hours_cycles_with_acceptance'], Decimal('8.00'),
        )

    def _set(self, task, value, **kwargs):
        from storage.domain.services import set_estimate

        return set_estimate(
            actor=self.gip,
            project=self.project,
            task=task,
            norm_hours=value,
            **kwargs,
        )
