"""Домен отчёта диспетчера конвейера (шаг 4.2, ``agent-task-conveyor``).

Чистый домен без БД: ``build_batch_report(tasks_data, events_data, now=…,
lessons_available=…)``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from agent_builder.domain.conveyor import reporting

T0 = datetime(2027, 1, 10, 9, 0, 0, tzinfo=timezone.utc)


def _at(seconds):
    return T0 + timedelta(seconds=seconds)


class BuildBatchReportTests(SimpleTestCase):
    def _full_data(self):
        tasks = [
            {'id': 1, 'status': 'succeeded', 'error_code': '', 'attempts': 2, 'verdict': ''},
            {'id': 2, 'status': 'failed', 'error_code': 'timeout', 'attempts': 3, 'verdict': ''},
            {'id': 3, 'status': 'skipped', 'error_code': 'verification_required', 'attempts': 0, 'verdict': ''},
            {'id': 4, 'status': 'awaiting_human', 'error_code': '', 'attempts': 1, 'verdict': ''},
        ]
        events = [
            {'task_id': None, 'kind': 'created', 'created_at': _at(0)},
            {'task_id': 1, 'kind': 'dispatched', 'created_at': _at(1)},
            {'task_id': 1, 'kind': 'started', 'created_at': _at(3)},
            {'task_id': 1, 'kind': 'retry', 'created_at': _at(8)},
            {'task_id': 1, 'kind': 'dispatched', 'created_at': _at(9)},
            {'task_id': 1, 'kind': 'started', 'created_at': _at(10)},
            {'task_id': 1, 'kind': 'escalated', 'created_at': _at(15)},
            {'task_id': 1, 'kind': 'completed', 'created_at': _at(25)},
            {'task_id': 2, 'kind': 'started', 'created_at': _at(4)},
            {'task_id': 2, 'kind': 'failed', 'created_at': _at(14)},
            {'task_id': 3, 'kind': 'skipped', 'created_at': _at(5)},
            {'task_id': 4, 'kind': 'escalated', 'created_at': _at(6)},
            {'task_id': None, 'kind': 'completed', 'created_at': _at(30)},
        ]
        return tasks, events

    def test_full_data_has_all_keys_and_json_types(self):
        tasks, events = self._full_data()
        report = reporting.build_batch_report(
            tasks, events, now=_at(100), lessons_available=False,
        )
        self.assertEqual(
            set(report.keys()),
            {
                'generated_at', 'total_tasks', 'status_counts', 'error_codes',
                'retries', 'escalations', 'verification', 'lessons', 'timings',
            },
        )
        self.assertEqual(report['generated_at'], _at(100).isoformat())
        self.assertEqual(report['total_tasks'], 4)
        self.assertEqual(
            report['status_counts'],
            {
                'pending': 0, 'running': 0, 'awaiting_human': 1,
                'succeeded': 1, 'failed': 1, 'cancelled': 0, 'skipped': 1,
            },
        )
        self.assertEqual(
            report['error_codes'],
            {'timeout': 1, 'verification_required': 1},
        )
        self.assertEqual(
            report['retries'],
            {'tasks_with_retries': 2, 'retry_events': 1, 'max_attempts': 3},
        )
        # task 1 эскалирована и сейчас succeeded → resolved; task 4 awaiting.
        self.assertEqual(
            report['escalations'],
            {'total': 2, 'resolved': 1, 'awaiting': 1},
        )
        self.assertEqual(
            report['verification'], {'checked': 0, 'unchecked': 4},
        )
        self.assertEqual(
            report['lessons'], {'available': False, 'count': None},
        )
        # dispatched→started по задаче: первый dispatched (1 с) → первый started
        # (3 с) = 2000 мс (task 2 без dispatched-события в выборку не входит).
        self.assertEqual(report['timings']['avg_dispatch_to_start_ms'], 2000)
        # started→finished: task1 (25-3)=22000, task2 (14-4)=10000 → 16000.
        self.assertEqual(report['timings']['avg_task_duration_ms'], 16000)
        self.assertEqual(report['timings']['batch_duration_ms'], 30000)

    def test_escalated_then_succeeded_counts_resolved_and_two_attempts(self):
        tasks = [
            {'id': 1, 'status': 'succeeded', 'error_code': '', 'attempts': 2, 'verdict': ''},
        ]
        events = [
            {'task_id': 1, 'kind': 'started', 'created_at': _at(0)},
            {'task_id': 1, 'kind': 'escalated', 'created_at': _at(1)},
            {'task_id': 1, 'kind': 'retry', 'created_at': _at(2)},
            {'task_id': 1, 'kind': 'completed', 'created_at': _at(3)},
        ]
        report = reporting.build_batch_report(tasks, events, now=_at(10))
        self.assertEqual(report['escalations']['resolved'], 1)
        self.assertEqual(report['escalations']['awaiting'], 0)
        self.assertEqual(report['retries']['max_attempts'], 2)

    def test_no_started_events_gives_none_task_duration(self):
        tasks = [
            {'status': 'pending', 'error_code': '', 'attempts': 0, 'verdict': ''},
        ]
        events = [
            {'task_id': 1, 'kind': 'dispatched', 'created_at': _at(0)},
        ]
        report = reporting.build_batch_report(tasks, events, now=_at(10))
        self.assertIsNone(report['timings']['avg_task_duration_ms'])
        self.assertIsNone(report['timings']['avg_dispatch_to_start_ms'])
        self.assertIsNone(report['timings']['batch_duration_ms'])

    def test_no_data_empty_package_timings_none(self):
        report = reporting.build_batch_report([], [], now=_at(10))
        self.assertEqual(report['total_tasks'], 0)
        self.assertEqual(report['error_codes'], {})
        self.assertEqual(
            report['timings'],
            {
                'avg_dispatch_to_start_ms': None,
                'avg_task_duration_ms': None,
                'batch_duration_ms': None,
            },
        )
        self.assertEqual(
            report['lessons'], {'available': False, 'count': None},
        )

    def test_lessons_available_true_count_zero(self):
        report = reporting.build_batch_report(
            [], [], now=_at(10), lessons_available=True,
        )
        self.assertEqual(report['lessons'], {'available': True, 'count': 0})

    def test_verdict_filled_counts_checked(self):
        tasks = [
            {'status': 'succeeded', 'error_code': '', 'attempts': 1, 'verdict': 'pass'},
            {'status': 'succeeded', 'error_code': '', 'attempts': 1, 'verdict': ''},
        ]
        report = reporting.build_batch_report(tasks, [], now=_at(10))
        self.assertEqual(report['verification'], {'checked': 1, 'unchecked': 1})

    def test_error_codes_only_for_failed_and_skipped(self):
        tasks = [
            {'status': 'succeeded', 'error_code': 'timeout', 'attempts': 1, 'verdict': ''},
            {'status': 'pending', 'error_code': 'timeout', 'attempts': 0, 'verdict': ''},
            {'status': 'failed', 'error_code': 'timeout', 'attempts': 2, 'verdict': ''},
        ]
        report = reporting.build_batch_report(tasks, [], now=_at(10))
        self.assertEqual(report['error_codes'], {'timeout': 1})
