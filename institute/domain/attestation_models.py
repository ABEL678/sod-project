"""S-35: модели кадрового контура/аттестации (поверх S-35a и S-33).

``PositionEmployment`` — закрепление должности за компанией и владельцем-
человеком (компания/владелец не смешиваются с агентом-должностью).
``AttestationCycle`` — повторяемые циклы аттестации выдачи на пару
«провайдер + модель»: идемпотентный ключ, номер цикла, ссылка на EvalRun,
результат. ``AttestationEvent`` — append-only журнал кто/когда/что/причина/
результат; записи не изменяются и не удаляются.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from institute.domain import attestation as fsm


class AppendOnlyEventQuerySet(models.QuerySet):
    """Журнал аудита: массовые update/delete/bulk_* запрещены."""

    _MESSAGE = (
        'Журнал аттестации append-only: изменение/удаление событий запрещено.'
    )

    def update(self, **kwargs):
        raise ValidationError(self._MESSAGE)

    def delete(self):
        raise ValidationError(self._MESSAGE)

    def bulk_create(self, objs, *args, **kwargs):
        raise ValidationError(self._MESSAGE)

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValidationError(self._MESSAGE)


class PositionEmployment(models.Model):
    """Кадровая привязка должности: компания и владелец-человек (S-35)."""

    position = models.OneToOneField(
        'institute.Position', on_delete=models.PROTECT,
        related_name='employment', verbose_name='Должность',
    )
    company = models.ForeignKey(
        'storage.Company', on_delete=models.PROTECT,
        related_name='institute_position_employments', verbose_name='Компания',
    )
    owner_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='owned_institute_positions',
        verbose_name='Владелец должности (человек)',
    )
    hired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='hired_institute_positions',
        verbose_name='Кто нанял',
    )
    hired_by_label = models.CharField(
        max_length=150, blank=True, default='', verbose_name='Кто нанял (подпись)',
    )
    hired_at = models.DateTimeField(auto_now_add=True, verbose_name='Когда нанят')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Кадровая привязка должности'
        verbose_name_plural = 'Кадровые привязки должностей'
        ordering = ['company_id', 'position__code']
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(hired_by_label=''),
                name='institute_employment_hired_by_required',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.position_id} @ company:{self.company_id}'


class AttestationCycle(models.Model):
    """Цикл аттестации выдачи на модель/провайдера (S-35, поверх S-35a)."""

    grant = models.ForeignKey(
        'institute.SkillGrant', on_delete=models.PROTECT,
        related_name='attestation_cycles', verbose_name='Выдача',
    )
    position = models.ForeignKey(
        'institute.Position', on_delete=models.PROTECT,
        related_name='attestation_cycles', verbose_name='Должность',
    )
    skill = models.ForeignKey(
        'institute.Skill', on_delete=models.PROTECT,
        related_name='attestation_cycles', verbose_name='Версия скилла',
    )
    eval_run = models.ForeignKey(
        'institute.EvalRun', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='attestation_cycles',
        verbose_name='Прогон S-35a',
    )
    trigger = models.CharField(
        max_length=24, choices=[(v, v) for v in fsm.TRIGGERS],
        default=fsm.TRIGGER_MANUAL, verbose_name='Основание цикла',
    )
    status = models.CharField(
        max_length=16, choices=[(v, v) for v in fsm.CYCLE_STATUSES],
        default=fsm.CYCLE_SCHEDULED, verbose_name='Статус цикла',
    )
    cycle_no = models.PositiveIntegerField(verbose_name='Номер цикла по выдаче')
    idempotency_key = models.CharField(
        max_length=160, verbose_name='Ключ идемпотентности',
    )
    eval_ref = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Оценочный набор',
    )
    provider = models.CharField(
        max_length=64, blank=True, default='', verbose_name='Провайдер',
    )
    model_name = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Модель',
    )
    skill_version = models.PositiveIntegerField(
        default=0, verbose_name='Версия скилла цикла',
    )
    require_fresh = models.BooleanField(
        default=False, verbose_name='Требовать прогон после старта цикла',
    )
    requested_by = models.CharField(
        max_length=150, blank=True, default='', verbose_name='Кто запросил',
    )
    reason = models.TextField(blank=True, default='', verbose_name='Причина/основание')
    result_reason = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Результат (код)',
    )
    result = models.JSONField(default=dict, blank=True, verbose_name='Результат цикла')
    scheduled_for = models.DateTimeField(
        null=True, blank=True, verbose_name='Плановый срок',
    )
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='Начат')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='Завершён')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Цикл аттестации'
        verbose_name_plural = 'Циклы аттестации'
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['idempotency_key'],
                name='institute_attcycle_idempotency_uniq',
            ),
            models.UniqueConstraint(
                fields=['grant', 'cycle_no'],
                name='institute_attcycle_grant_no_uniq',
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=list(fsm.CYCLE_STATUSES)),
                name='institute_attcycle_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(trigger__in=list(fsm.TRIGGERS)),
                name='institute_attcycle_trigger_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(cycle_no__gte=1),
                name='institute_attcycle_no_positive',
            ),
        ]
        indexes = [
            models.Index(
                fields=['grant', 'status'], name='institute_attcycle_grant_idx',
            ),
            models.Index(
                fields=['status', 'model_name'], name='institute_attcycle_status_idx',
            ),
        ]

    def __str__(self) -> str:
        return (
            f'AttestationCycle #{self.pk} grant:{self.grant_id} '
            f'{self.model_name or "?"} [{self.status}]'
        )


class AttestationEvent(models.Model):
    """Append-only аудит кадрового контура: кто/когда/что/причина/результат."""

    objects = AppendOnlyEventQuerySet.as_manager()

    company = models.ForeignKey(
        'storage.Company', on_delete=models.PROTECT,
        null=True, blank=True, related_name='institute_attestation_events',
        verbose_name='Компания',
    )
    position = models.ForeignKey(
        'institute.Position', on_delete=models.PROTECT,
        null=True, blank=True, related_name='attestation_events',
        verbose_name='Должность',
    )
    grant = models.ForeignKey(
        'institute.SkillGrant', on_delete=models.PROTECT,
        null=True, blank=True, related_name='attestation_events',
        verbose_name='Выдача',
    )
    skill = models.ForeignKey(
        'institute.Skill', on_delete=models.PROTECT,
        null=True, blank=True, related_name='attestation_events',
        verbose_name='Версия скилла',
    )
    cycle = models.ForeignKey(
        AttestationCycle, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='events',
        verbose_name='Цикл аттестации',
    )
    eval_run = models.ForeignKey(
        'institute.EvalRun', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='attestation_events',
        verbose_name='Прогон S-35a',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='institute_attestation_events',
        verbose_name='Кто действовал (человек)',
    )
    actor_label = models.CharField(
        max_length=150, blank=True, default='', verbose_name='Подпись действовавшего',
    )
    action = models.CharField(max_length=48, verbose_name='Действие')
    reason = models.TextField(blank=True, default='', verbose_name='Причина')
    result = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Результат',
    )
    payload = models.JSONField(default=dict, blank=True, verbose_name='Снимок события')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Когда')

    class Meta:
        verbose_name = 'Событие аттестации/кадров'
        verbose_name_plural = 'Журнал аттестации/кадров'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(
                fields=['grant', '-created_at'], name='institute_attevent_grant_idx',
            ),
            models.Index(
                fields=['position', '-created_at'], name='institute_attevent_pos_idx',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.action} @ {self.created_at:%Y-%m-%d %H:%M}' if self.created_at else self.action

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError(
                'Журнал аттестации append-only: изменение события запрещено.'
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            'Журнал аттестации append-only: удаление события запрещено.'
        )
