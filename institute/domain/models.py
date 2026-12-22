"""Модели института (S-11, S-12): реестры должностей/скиллов/выдач, задачи и находки.

Только добавление: существующие модели storage/issues не изменяются и не
дублируются. ``Finding`` — не новый статус ``Issue``: статусы замечаний и
документов остаются человеческими (``Issue.status``), находка лишь ссылается
на замечание-источник.

Инварианты на уровне данных (И1–И8, см. ``institute.domain.invariants``):
- ``Position.change_status`` всегда ``none`` (И1);
- утверждённая версия ``Skill`` требует ``eval_ref`` и неизменяема: правка —
  только новой версией (``Skill.save``/``SkillStep.save``/pre_delete-сигналы);
- шаг: модельный требует ``prompt_ref`` (версия промпта), детерминированный —
  ``action`` (И4);
- активная ``SkillGrant`` требует аттестации (дата, кто, ссылка на протокол);
- ``Finding`` с выводом (``confirmed``/``not_confirmed``) требует полной
  цитаты: текст, реквизиты НТД, место и хэш (И3).
"""

from __future__ import annotations

from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver


class ImmutableSkillError(ValidationError):
    """Утверждённая/выведенная версия скилла неизменяема (правка — новой версией)."""


def _errors_from_violations(violations) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = defaultdict(list)
    for violation in violations:
        errors[violation.field or '__all__'].append(violation.message)
    return dict(errors)


def _normalize_value(value):
    if isinstance(value, tuple):
        return [_normalize_value(v) for v in value]
    if isinstance(value, list):
        return [_normalize_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalize_value(v) for k, v in value.items()}
    return value


class PositionStatus(models.TextChoices):
    ACTIVE = 'active', 'В работе'
    TRAINEE = 'trainee', 'Стажёр'
    ARCHIVED = 'archived', 'В архиве'


class Position(models.Model):
    """Карточка должности (FR-17): модель — параметр должности, не инструкция."""

    code = models.CharField(max_length=64, unique=True, verbose_name='Код должности')
    title = models.CharField(max_length=255, verbose_name='Название')
    department = models.CharField(max_length=128, verbose_name='Отдел')
    status = models.CharField(
        max_length=16,
        choices=PositionStatus.choices,
        default=PositionStatus.ACTIVE,
        verbose_name='Статус',
    )
    primary_model = models.CharField(max_length=128, verbose_name='Основная модель')
    fallback_model = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Резервная модель',
    )
    # И1: полномочие менять статусы у должности отсутствует всегда.
    change_status = models.CharField(
        max_length=16, default='none', editable=False,
        verbose_name='Полномочие «менять статусы» (всегда none)',
    )
    propose_artifacts = models.JSONField(
        default=list, blank=True, verbose_name='Полномочия: предлагать артефакты',
    )
    tools = models.JSONField(
        default=list, blank=True,
        verbose_name='Выданные инструменты (явный allowlist; пусто — доступа нет)',
    )
    task_cost_limit = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name='Лимит стоимости задачи',
    )
    task_time_limit_seconds = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Лимит длительности задачи, с',
    )
    parallel_tasks = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Параллельных задач',
    )
    memory_personal = models.BooleanField(default=False, verbose_name='Личная память')
    memory_department = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Память отдела',
    )
    notes = models.TextField(blank=True, default='', verbose_name='Примечания')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Должность'
        verbose_name_plural = 'Должности'
        ordering = ['code']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=['active', 'trainee', 'archived']),
                name='institute_position_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(change_status='none'),
                name='institute_position_change_status_none',
            ),
            models.CheckConstraint(
                condition=models.Q(task_cost_limit__isnull=True)
                | models.Q(task_cost_limit__gt=0),
                name='institute_position_cost_limit_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(task_time_limit_seconds__isnull=True)
                | models.Q(task_time_limit_seconds__gt=0),
                name='institute_position_time_limit_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(parallel_tasks__isnull=True)
                | models.Q(parallel_tasks__gte=1),
                name='institute_position_parallel_positive',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.code} — {self.title}'

    def clean(self):
        from institute.domain import invariants
        from institute.domain.services.snapshots import position_config

        violations = invariants.validate_position(position_config(self))
        if violations:
            raise ValidationError(_errors_from_violations(violations))


class SkillStatus(models.TextChoices):
    DRAFT = 'draft', 'Черновик'
    APPROVED = 'approved', 'Утверждён'
    RETIRED = 'retired', 'Выведен'


class Skill(models.Model):
    """Версия скилла-инструкции (FR-1/FR-18): одна запись = код + версия."""

    IMMUTABLE_FIELDS = (
        'code', 'version', 'title', 'owner', 'description', 'changelog',
        'eval_ref', 'inputs', 'outputs', 'acceptance_criteria',
        'citation_rules', 'abstention_rules',
    )

    code = models.CharField(max_length=64, verbose_name='Код скилла')
    version = models.PositiveIntegerField(verbose_name='Версия')
    title = models.CharField(max_length=255, verbose_name='Название')
    status = models.CharField(
        max_length=16,
        choices=SkillStatus.choices,
        default=SkillStatus.DRAFT,
        verbose_name='Статус версии',
    )
    owner = models.CharField(
        max_length=255, verbose_name='Владелец знаний (человек)',
    )
    description = models.TextField(blank=True, default='', verbose_name='Описание')
    changelog = models.TextField(
        blank=True, default='', verbose_name='История изменений версии',
    )
    eval_ref = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Ссылка на замороженный оценочный набор',
    )
    inputs = models.JSONField(default=list, blank=True, verbose_name='Входы')
    outputs = models.JSONField(default=list, blank=True, verbose_name='Выходы')
    acceptance_criteria = models.JSONField(
        default=list, blank=True, verbose_name='Критерии приёмки',
    )
    citation_rules = models.JSONField(
        default=dict, blank=True, verbose_name='Правила цитирования',
    )
    abstention_rules = models.JSONField(
        default=dict, blank=True, verbose_name='Правила абстенции',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Версия скилла'
        verbose_name_plural = 'Версии скиллов'
        ordering = ['code', 'version']
        constraints = [
            models.UniqueConstraint(
                fields=['code', 'version'],
                name='institute_skill_code_version_uniq',
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=['draft', 'approved', 'retired']),
                name='institute_skill_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1),
                name='institute_skill_version_positive',
            ),
            models.CheckConstraint(
                condition=~models.Q(owner=''),
                name='institute_skill_owner_required',
            ),
            models.CheckConstraint(
                condition=~models.Q(status='approved') | ~models.Q(eval_ref=''),
                name='institute_skill_approved_requires_eval_ref',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.code} v{self.version} ({self.get_status_display()})'

    def clean(self):
        from institute.domain import invariants
        from institute.domain.services.snapshots import skill_config

        violations = invariants.validate_skill(skill_config(self))
        if violations:
            raise ValidationError(_errors_from_violations(violations))

    def save(self, *args, **kwargs):
        if self.pk is not None:
            previous = (
                Skill.objects.filter(pk=self.pk)
                .values('status', *self.IMMUTABLE_FIELDS)
                .first()
            )
            if previous is not None and previous['status'] in (
                SkillStatus.APPROVED, SkillStatus.RETIRED,
            ):
                changed = [
                    name for name in self.IMMUTABLE_FIELDS
                    if _normalize_value(previous[name]) != _normalize_value(getattr(self, name))
                ]
                if changed:
                    raise ImmutableSkillError(
                        f'Версия скилла {self.code} v{self.version} в статусе '
                        f'{previous["status"]!r} неизменяема; правка — только '
                        f'новой версией (изменены: {", ".join(changed)}).'
                    )
                if previous['status'] == SkillStatus.APPROVED:
                    allowed = (SkillStatus.APPROVED, SkillStatus.RETIRED)
                else:
                    allowed = (SkillStatus.RETIRED,)
                if self.status not in allowed:
                    raise ImmutableSkillError(
                        f'Недопустимый переход статуса версии скилла: '
                        f'{previous["status"]!r} → {self.status!r}.'
                    )
        super().save(*args, **kwargs)


class SkillStep(models.Model):
    """Шаг версии скилла: детерминированный (код) или модельный (LLM)."""

    class Kind(models.TextChoices):
        DETERMINISTIC = 'deterministic', 'Детерминированный шаг'
        LLM = 'llm', 'Модельный шаг'

    skill = models.ForeignKey(
        Skill, on_delete=models.CASCADE, related_name='steps',
        verbose_name='Версия скилла',
    )
    step_id = models.CharField(max_length=64, verbose_name='ID шага')
    order = models.PositiveSmallIntegerField(default=0, verbose_name='Порядок')
    kind = models.CharField(
        max_length=16, choices=Kind.choices, verbose_name='Вид шага',
    )
    action = models.CharField(
        max_length=128, blank=True, default='',
        verbose_name='Действие (детерминированный шаг)',
    )
    prompt_ref = models.CharField(
        max_length=128, blank=True, default='',
        verbose_name='Ссылка на промпт шага (версия шага)',
    )
    tools = models.JSONField(
        default=list, blank=True, verbose_name='Инструменты шага',
    )
    requires_citations = models.BooleanField(
        default=False, verbose_name='Требует цитирования',
    )
    description = models.TextField(blank=True, default='', verbose_name='Описание шага')

    class Meta:
        verbose_name = 'Шаг скилла'
        verbose_name_plural = 'Шаги скиллов'
        ordering = ['skill', 'order', 'step_id']
        constraints = [
            models.UniqueConstraint(
                fields=['skill', 'step_id'],
                name='institute_skillstep_skill_step_uniq',
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=['deterministic', 'llm']),
                name='institute_skillstep_kind_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(kind='llm') | ~models.Q(prompt_ref=''),
                name='institute_skillstep_llm_requires_prompt_ref',
            ),
            models.CheckConstraint(
                condition=~models.Q(kind='deterministic') | ~models.Q(action=''),
                name='institute_skillstep_deterministic_requires_action',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.skill_id}:{self.step_id}'

    def clean(self):
        if self.kind == self.Kind.LLM and not (self.prompt_ref or '').strip():
            raise ValidationError(
                {'prompt_ref': 'Модельный шаг требует prompt_ref — версию промпта (И4).'},
            )
        if self.kind == self.Kind.DETERMINISTIC and not (self.action or '').strip():
            raise ValidationError(
                {'action': 'Детерминированный шаг требует action (И4).'},
            )

    def save(self, *args, **kwargs):
        parent_status = (
            Skill.objects.filter(pk=self.skill_id).values_list('status', flat=True).first()
            if self.skill_id else None
        )
        if parent_status is not None and parent_status != SkillStatus.DRAFT:
            raise ImmutableSkillError(
                'Шаги утверждённой/выведенной версии скилла изменять нельзя — '
                'создайте новую версию.'
            )
        super().save(*args, **kwargs)


class GrantStatus(models.TextChoices):
    PENDING = 'pending', 'Ожидает аттестации (допуск закрыт)'
    ACTIVE = 'active', 'Аттестована (допуск открыт)'
    REVOKED = 'revoked', 'Отозвана'
    ARCHIVED = 'archived', 'В архиве'


class SkillGrant(models.Model):
    """Выдача версии скилла должности (FR-18): many-to-many с аттестацией."""

    position = models.ForeignKey(
        Position, on_delete=models.PROTECT, related_name='grants',
        verbose_name='Должность',
    )
    skill = models.ForeignKey(
        Skill, on_delete=models.PROTECT, related_name='grants',
        verbose_name='Версия скилла',
    )
    status = models.CharField(
        max_length=16,
        choices=GrantStatus.choices,
        default=GrantStatus.PENDING,
        verbose_name='Статус выдачи',
    )
    granted_by = models.CharField(
        max_length=255, verbose_name='Кто выдал (человек)',
    )
    granted_at = models.DateTimeField(auto_now_add=True, verbose_name='Когда выдана')
    attested_at = models.DateTimeField(null=True, blank=True, verbose_name='Дата аттестации')
    attested_by = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Кто аттестовал (человек)',
    )
    attestation_ref = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Ссылка на протокол аттестации',
    )
    eval_ref = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Оценочный набор, на котором аттестована версия',
    )
    revoked_at = models.DateTimeField(null=True, blank=True, verbose_name='Дата отзыва/архивации')
    revoked_by = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Кто отозвал (человек)',
    )
    revoke_reason = models.TextField(blank=True, default='', verbose_name='Причина отзыва')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Выдача скилла'
        verbose_name_plural = 'Выдачи скиллов'
        ordering = ['position__code', 'skill__code', 'skill__version']
        constraints = [
            models.UniqueConstraint(
                fields=['position', 'skill'],
                name='institute_grant_position_skill_uniq',
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=['pending', 'active', 'revoked', 'archived']),
                name='institute_grant_status_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(granted_by=''),
                name='institute_grant_granted_by_required',
            ),
            models.CheckConstraint(
                condition=~models.Q(status='active')
                | (
                    models.Q(attested_at__isnull=False)
                    & ~models.Q(attested_by='')
                    & ~models.Q(attestation_ref='')
                ),
                name='institute_grant_active_requires_attestation',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.position_id} × {self.skill_id} ({self.status})'

    def clean(self):
        from institute.domain.invariants import GrantConfig, validate_grant
        from institute.domain.services.snapshots import (
            grant_config,
            position_config,
            skill_config,
        )

        if not self.position_id or not self.skill_id:
            return
        position = self.position
        skill = self.skill
        others = (
            SkillGrant.objects.filter(
                position=position, skill__code=skill.code, status=GrantStatus.ACTIVE,
            )
            .exclude(pk=self.pk)
            .select_related('skill')
        )
        config = GrantConfig(
            position_code=position.code,
            skill_code=skill.code,
            skill_version=skill.version,
            status=str(self.status),
            granted_by=self.granted_by or '',
            attested_at=self.attested_at,
            attested_by=self.attested_by or '',
            attestation_ref=self.attestation_ref or '',
            eval_ref=self.eval_ref or '',
        )
        violations = validate_grant(
            config, skill_config(skill), position_config(position),
            tuple(grant_config(grant) for grant in others),
        )
        if violations:
            raise ValidationError(_errors_from_violations(violations))


@receiver(pre_delete, sender=Skill, dispatch_uid='institute_skill_delete_guard')
def _protect_approved_skill_delete(sender, instance, **kwargs):
    if instance.status in (SkillStatus.APPROVED, SkillStatus.RETIRED):
        raise ImmutableSkillError(
            'Утверждённую/выведенную версию скилла удалять нельзя (новая правка — '
            'новая версия, вывод из обращения — статус retired).'
        )


@receiver(pre_delete, sender=SkillStep, dispatch_uid='institute_skillstep_delete_guard')
def _protect_approved_step_delete(sender, instance, **kwargs):
    parent_status = (
        Skill.objects.filter(pk=instance.skill_id).values_list('status', flat=True).first()
        if instance.skill_id else None
    )
    if parent_status is not None and parent_status != SkillStatus.DRAFT:
        raise ImmutableSkillError(
            'Шаги утверждённой/выведенной версии скилла удалять нельзя.'
        )
