"""S-35a: персистентность прогонов eval-harness (EvalRun, EvalCaseResult).

Хранится только результат оценки и метаданные замороженного набора/порогов;
сырые ответы LLM не пишутся (их здесь и нет — исполнение идёт через
coordinator/handler-контракт). ``access_allowed`` — вход для S-35: допуск
открыт только у ``pass``-прогона с целой заморозкой; при деградации/подмене
порогов/набора прогон становится ``invalid``/``degraded`` и допуск закрыт.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models


class EvalRunStatus(models.TextChoices):
    PASS = 'pass', 'Пройдено'
    FAIL = 'fail', 'Не пройдено (красный)'
    DEGRADED = 'degraded', 'Деградация (красный)'
    INVALID = 'invalid', 'Невалидно (целостность/анти-тюнинг)'
    BLOCKED = 'blocked', 'Исполнение заблокировано'


class EvalRun(models.Model):
    """Прогон eval-harness по замороженному набору (S-35a)."""

    eval_ref = models.CharField(max_length=255, db_index=True, verbose_name='Ссылка на набор')
    skill = models.ForeignKey(
        'institute.Skill', on_delete=models.PROTECT, null=True, blank=True,
        related_name='eval_runs', verbose_name='Версия скилла',
    )
    model_name = models.CharField(max_length=128, blank=True, default='', verbose_name='Модель')
    # S-33 (MAJOR-2): фактический провайдер прогона. Пусто — legacy-прогон
    # без привязки к провайдеру (допуск только если модель однозначна в реестре).
    provider = models.CharField(
        max_length=64, blank=True, default='', verbose_name='Провайдер модели',
    )
    dataset_version = models.CharField(max_length=64, blank=True, default='', verbose_name='Версия набора')
    manifest_sha256 = models.CharField(max_length=64, blank=True, default='')
    cases_sha256 = models.CharField(max_length=64, blank=True, default='')
    reference_sha256 = models.CharField(max_length=64, blank=True, default='')
    holdout_sha256 = models.CharField(max_length=64, blank=True, default='')
    thresholds_sha256 = models.CharField(max_length=64, blank=True, default='')
    seed = models.BigIntegerField(default=0, verbose_name='Seed')
    status = models.CharField(
        max_length=16, choices=EvalRunStatus.choices, default=EvalRunStatus.BLOCKED,
        db_index=True, verbose_name='Статус прогона',
    )
    access_allowed = models.BooleanField(default=False, verbose_name='Допуск открыт')
    degraded = models.BooleanField(default=False, verbose_name='Зафиксирована деградация')
    invalid_reason = models.TextField(blank=True, default='', verbose_name='Причина invalid/blocked')
    report = models.JSONField(default=dict, blank=True, verbose_name='Отчёт прогона (JSON)')
    report_sha256 = models.CharField(max_length=64, blank=True, default='')
    verified_at = models.DateTimeField(null=True, blank=True, verbose_name='Последняя проверка целостности')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Прогон eval'
        verbose_name_plural = 'Прогоны eval'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['eval_ref', 'status'], name='institute_evalrun_ref_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=['pass', 'fail', 'degraded', 'invalid', 'blocked']),
                name='institute_evalrun_status_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(access_allowed=True) | models.Q(status='pass'),
                name='institute_evalrun_access_only_pass',
            ),
        ]

    def __str__(self) -> str:
        return f'EvalRun #{self.pk} [{self.eval_ref}: {self.status}]'


class EvalCaseResult(models.Model):
    """Результат оценки одного кейса замороженного набора."""

    class Status(models.TextChoices):
        OK = 'ok', 'Исполнено'
        ERROR = 'error', 'Ошибка исполнения'

    run = models.ForeignKey(
        EvalRun, on_delete=models.CASCADE, related_name='case_results',
        verbose_name='Прогон eval',
    )
    case_id = models.CharField(max_length=64, verbose_name='ID кейса')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OK)
    machine_status = models.CharField(max_length=32, blank=True, default='', verbose_name='Машинный статус')
    output = models.JSONField(default=dict, blank=True, verbose_name='Результат кейса (JSON)')
    error = models.TextField(blank=True, default='', verbose_name='Ошибка исполнения')
    prompt_tokens = models.BigIntegerField(default=0)
    completion_tokens = models.BigIntegerField(default=0)
    cost_est = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Результат кейса eval'
        verbose_name_plural = 'Результаты кейсов eval'
        ordering = ['run', 'case_id']
        constraints = [
            models.UniqueConstraint(fields=['run', 'case_id'], name='institute_evalcaseresult_run_case_uniq'),
            models.CheckConstraint(
                condition=models.Q(status__in=['ok', 'error']),
                name='institute_evalcaseresult_status_valid',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.run_id}:{self.case_id} [{self.status}]'
