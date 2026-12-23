"""Фикстуры тестов ведомости сверки S-34 (не тестовый модуль).

Расширяет ``InstituteDataTestCase`` (S-17) помощниками: перевод задачи в
``done``, прогон скилла с трассой шагов (модель/провайдер/корреляция/время)
и запись человеческого решения через сервис.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from institute.domain.models import ReviewTask
from institute.domain.services import record_finding_decision
from institute.tests.ui_fixtures import InstituteDataTestCase

RUN_CORRELATION = 'corr-report-1'
RUN_MODEL = 'test-model-primary'
RUN_PROVIDER = 'test-provider'


class ReportDataTestCase(InstituteDataTestCase):
    """База тестов S-34: задача + подтверждённая находка из S-17-фикстуры."""

    def close_task(self, task=None, **fields):
        """Перевести задачу в ``done`` (или переданные статусы) с временами."""
        task = task or self.task
        now = timezone.now()
        values = {
            'status': 'done',
            'attempts': 1,
            'started_at': now - timedelta(minutes=5),
            'finished_at': now,
        }
        values.update(fields)
        ReviewTask.objects.filter(pk=task.pk).update(**values)
        task.refresh_from_db()
        return task

    def make_run(self, task=None, correlation_id=RUN_CORRELATION):
        """Прогон скилла по задаче с трассой шагов через сервис координатора."""
        from institute.domain.coordinator_models import SkillRun, SkillRunStep
        from institute.domain.services.coordinator import _get_or_create_run

        task = task or self.task
        run = _get_or_create_run(task)
        start = timezone.now() - timedelta(minutes=4)
        end = start + timedelta(seconds=90)
        SkillRunStep.objects.filter(run=run, step_id='s1').update(
            status='done', started_at=start,
            finished_at=start + timedelta(seconds=1),
            correlation_id=correlation_id,
        )
        SkillRunStep.objects.filter(run=run, step_id='s2').update(
            status='done', model=RUN_MODEL, provider=RUN_PROVIDER,
            prompt_tokens=120, completion_tokens=40,
            cost_est=Decimal('0.0123'), latency_ms=456,
            started_at=start + timedelta(seconds=1), finished_at=end,
            correlation_id=correlation_id,
        )
        SkillRun.objects.filter(pk=run.pk).update(
            correlation_id=correlation_id, status='done', attempts=1,
            started_at=start, finished_at=end,
            prompt_tokens=120, completion_tokens=40,
            cost_spent=Decimal('0.0123'),
        )
        run.refresh_from_db()
        return run

    def decide(self, user, decision='accepted', comment='', finding=None):
        return record_finding_decision(
            user=user, finding=finding or self.finding,
            decision=decision, comment=comment,
        )
