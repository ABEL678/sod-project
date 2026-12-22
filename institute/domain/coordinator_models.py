"""Модели координатора исполнения скиллов (S-31a, FR-19/FR-24, И4/И8).

Состояние исполнения хранится в БД (Django/Celery, без выделенного сервиса):
``SkillRun`` — один прогон выданной версии скилла по ``ReviewTask``;
``SkillRunStep`` — шаг прогона с трассой (модель, провайдер, токены,
стоимость, латентность, статус, ошибка, ссылка на ``LLMCallLog``).

Правила:
- прогон создаётся только по действующей выдаче ``SkillGrant`` точной
  версии скилла должности (проверки — в сервисе координатора);
- шаги копируются из версии скилла на момент старта (снимок состава);
- ``SkillRunStep.llm_call`` связывает шаг с журналом ``LLMCallLog``;
  ``correlation_id`` един для прогона и всех его вызовов LLM;
- сырые ответы модели в БД не пишутся: для модельного шага хранится
  только SHA-256 и длина ответа (приватность FR-9/D-10).
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models


class SkillRunStatus(models.TextChoices):
    QUEUED = 'queued', 'В очереди'
    RUNNING = 'running', 'Выполняется'
    DONE = 'done', 'Готово'
    FAILED = 'failed', 'Ошибка/стоп'
    CANCELED = 'canceled', 'Отменён'


class SkillRunStepStatus(models.TextChoices):
    PENDING = 'pending', 'Ожидает'
    RUNNING = 'running', 'Выполняется'
    DONE = 'done', 'Готово'
    FAILED = 'failed', 'Ошибка/стоп'
    CANCELED = 'canceled', 'Отменён'


class SkillRun(models.Model):
    """Прогон скилла по задаче сверки (состояние исполнения — в координаторе)."""

    task = models.ForeignKey(
        'institute.ReviewTask', on_delete=models.PROTECT,
        related_name='skill_runs', verbose_name='Задача сверки',
    )
    position = models.ForeignKey(
        'institute.Position', on_delete=models.PROTECT,
        related_name='skill_runs', verbose_name='Должность-исполнитель',
    )
    skill = models.ForeignKey(
        'institute.Skill', on_delete=models.PROTECT,
        related_name='skill_runs', verbose_name='Версия скилла',
    )
    grant = models.ForeignKey(
        'institute.SkillGrant', on_delete=models.PROTECT,
        related_name='skill_runs', verbose_name='Выдача, по которой идёт прогон',
    )
    correlation_id = models.CharField(
        max_length=64, unique=True, verbose_name='Идентификатор корреляции',
    )
    status = models.CharField(
        max_length=16, choices=SkillRunStatus.choices,
        default=SkillRunStatus.QUEUED, db_index=True, verbose_name='Статус прогона',
    )
    attempts = models.PositiveSmallIntegerField(
        default=0, verbose_name='Попыток исполнения прогона',
    )
    worker_id = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Воркер попытки',
    )
    lease_expires_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Аренда прогона до',
    )
    cost_limit = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name='Лимит стоимости прогона (снимок)',
    )
    time_limit_seconds = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Лимит длительности прогона, с (снимок)',
    )
    cost_spent = models.DecimalField(
        max_digits=12, decimal_places=4, default=Decimal('0'),
        verbose_name='Израсходовано по priced-вызовам, USD',
    )
    cost_unknown = models.BooleanField(
        default=False, verbose_name='Есть вызов с неизвестной ценой',
    )
    prompt_tokens = models.BigIntegerField(default=0, verbose_name='Токенов промпта (итого)')
    completion_tokens = models.BigIntegerField(
        default=0, verbose_name='Токенов ответа (итого)',
    )
    manual_review_required = models.BooleanField(
        default=False, verbose_name='Требует проверки человеком (стоп/эскалация)',
    )
    failure_reason = models.CharField(
        max_length=40, blank=True, default='', verbose_name='Причина остановки (код)',
    )
    last_error = models.TextField(
        blank=True, default='', verbose_name='Последняя ошибка/эскалация',
    )
    artifact = models.JSONField(
        default=dict, blank=True, verbose_name='Артефакт прогона (итог по шагам)',
    )
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='Начало')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='Завершение')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Прогон скилла'
        verbose_name_plural = 'Прогоны скиллов'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['task', 'status'], name='institute_skillrun_task_idx'),
            models.Index(fields=['status', 'lease_expires_at'], name='institute_skillrun_lease_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=['queued', 'running', 'done', 'failed', 'canceled']),
                name='institute_skillrun_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(cost_limit__isnull=True) | models.Q(cost_limit__gt=0),
                name='institute_skillrun_cost_limit_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(time_limit_seconds__isnull=True) | models.Q(time_limit_seconds__gt=0),
                name='institute_skillrun_time_limit_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(cost_spent__gte=0),
                name='institute_skillrun_cost_spent_nonneg',
            ),
        ]

    def __str__(self) -> str:
        return f'SkillRun #{self.pk} [{self.status}]'


class SkillRunStep(models.Model):
    """Шаг прогона скилла и его трасса (FR-24: модель/версия/токены/стоимость)."""

    class Kind(models.TextChoices):
        DETERMINISTIC = 'deterministic', 'Детерминированный шаг'
        LLM = 'llm', 'Модельный шаг'

    run = models.ForeignKey(
        SkillRun, on_delete=models.CASCADE, related_name='steps',
        verbose_name='Прогон',
    )
    skill_step = models.ForeignKey(
        'institute.SkillStep', on_delete=models.PROTECT,
        related_name='run_steps', verbose_name='Шаг версии скилла',
    )
    step_id = models.CharField(max_length=64, verbose_name='ID шага (снимок)')
    order = models.PositiveSmallIntegerField(default=0, verbose_name='Порядок')
    kind = models.CharField(max_length=16, choices=Kind.choices, verbose_name='Вид шага')
    action = models.CharField(max_length=128, blank=True, default='', verbose_name='Действие')
    prompt_ref = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Версия промпта шага',
    )
    status = models.CharField(
        max_length=16, choices=SkillRunStepStatus.choices,
        default=SkillRunStepStatus.PENDING, verbose_name='Статус шага',
    )
    attempts = models.PositiveSmallIntegerField(default=0, verbose_name='Попыток шага')
    max_attempts = models.PositiveSmallIntegerField(default=3, verbose_name='Лимит попыток шага')
    worker_id = models.CharField(max_length=128, blank=True, default='', verbose_name='Воркер')
    lease_expires_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Аренда шага до',
    )
    model = models.CharField(max_length=128, blank=True, default='', verbose_name='Модель вызова')
    provider = models.CharField(max_length=50, blank=True, default='', verbose_name='Провайдер')
    prompt_tokens = models.BigIntegerField(default=0, verbose_name='Токенов промпта')
    completion_tokens = models.BigIntegerField(default=0, verbose_name='Токенов ответа')
    cost_est = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True,
        verbose_name='Оценка стоимости вызова, USD',
    )
    cost_status = models.CharField(
        max_length=16, blank=True, default='', verbose_name='Статус стоимости',
    )
    latency_ms = models.PositiveIntegerField(null=True, blank=True, verbose_name='Латентность, мс')
    stop_reason = models.CharField(
        max_length=32, blank=True, default='', verbose_name='Код причины останова/ошибки',
    )
    error = models.TextField(blank=True, default='', verbose_name='Ошибка (текст)')
    llm_call = models.ForeignKey(
        'ai_checks.LLMCallLog', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='Запись журнала LLM',
    )
    llm_invocation_started_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Намерение вызвать LLM зафиксировано (at-most-once)',
    )
    correlation_id = models.CharField(
        max_length=64, blank=True, default='', db_index=True,
        verbose_name='Идентификатор корреляции прогона',
    )
    output = models.JSONField(default=dict, blank=True, verbose_name='Результат шага')
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='Начало шага')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='Конец шага')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Шаг прогона скилла'
        verbose_name_plural = 'Шаги прогонов скиллов'
        ordering = ['run', 'order', 'step_id']
        constraints = [
            models.UniqueConstraint(
                fields=['run', 'step_id'], name='institute_skillrunstep_run_step_uniq',
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=['pending', 'running', 'done', 'failed', 'canceled']),
                name='institute_skillrunstep_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=['deterministic', 'llm']),
                name='institute_skillrunstep_kind_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(max_attempts__gte=1),
                name='institute_skillrunstep_max_attempts_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(attempts__lte=models.F('max_attempts')),
                name='institute_skillrunstep_attempts_within_limit',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.run_id}:{self.step_id} [{self.status}]'
