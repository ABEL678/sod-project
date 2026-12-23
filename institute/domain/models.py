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
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from institute.domain.model_guards import (
    FindingQuerySet,
    FindingValidationMixin,
    ImmutableRegistryQuerySet,
)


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

    objects = ImmutableRegistryQuerySet.as_manager()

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
        base_manager_name = 'objects'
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

    objects = ImmutableRegistryQuerySet.as_manager()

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
        base_manager_name = 'objects'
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


class GrantAttestationStatus(models.TextChoices):
    """S-33 (MAJOR-3): статус привязки выдачи к аттестации S-35a.

    ``required`` — новая выдача: допуск только по EvalRun PASS на пару
    «провайдер + модель»; ``attested`` — выдана/аттестована после S-33
    (действует тот же EvalRun-контроль); ``grandfathered`` — действовавшая
    на момент миграции 0014 выдача: допуск по зафиксированному baseline
    (provider + primary/fallback model) без EvalRun, пока связка не изменилась;
    ``unattested`` — baseline установить нельзя (допуск закрыт до PASS).
    """

    REQUIRED = 'required', 'Требуется PASS S-35a'
    ATTESTED = 'attested', 'Аттестована (S-33)'
    GRANDFATHERED = 'grandfathered', 'Действует по baseline (grandfathering)'
    UNATTESTED = 'unattested', 'Baseline не установлен (допуск закрыт)'


class SkillGrant(models.Model):
    """Выдача версии скилла должности (FR-18): many-to-many с аттестацией."""

    objects = ImmutableRegistryQuerySet.as_manager()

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
    # S-33 (MAJOR-3): grandfathering действовавших active-выдач.
    attestation_status = models.CharField(
        max_length=16,
        choices=GrantAttestationStatus.choices,
        default=GrantAttestationStatus.REQUIRED,
        verbose_name='Статус привязки аттестации S-35a',
    )
    baseline_provider = models.CharField(
        max_length=64, blank=True, default='',
        verbose_name='Провайдер baseline (grandfathering)',
    )
    baseline_primary_model = models.CharField(
        max_length=128, blank=True, default='',
        verbose_name='Основная модель baseline (grandfathering)',
    )
    baseline_fallback_model = models.CharField(
        max_length=128, blank=True, default='',
        verbose_name='Резервная модель baseline (grandfathering)',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Выдача скилла'
        verbose_name_plural = 'Выдачи скиллов'
        ordering = ['position__code', 'skill__code', 'skill__version']
        base_manager_name = 'objects'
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
            models.CheckConstraint(
                condition=models.Q(attestation_status__in=[
                    'required', 'attested', 'grandfathered', 'unattested',
                ]),
                name='institute_grant_attestation_status_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(attestation_status='grandfathered')
                | (~models.Q(baseline_provider='') & ~models.Q(baseline_primary_model='')),
                name='institute_grant_grandfathered_requires_baseline',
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


# --------------------------------------------------------------------------
# S-12: контракт задачи сверки и находки
# --------------------------------------------------------------------------

class ReviewTaskStatus(models.TextChoices):
    QUEUED = 'queued', 'В очереди'
    RUNNING = 'running', 'Выполняется'
    DONE = 'done', 'Готово'
    FAILED = 'failed', 'Ошибка'
    CANCELED = 'canceled', 'Отменена'


class ReviewTaskFailureReason(models.TextChoices):
    """Машинная причина остановки/ошибки задачи сверки (S-14).

    Не статус: ``failed`` с ``manual_review_required=True`` — задача ушла
    на проверку человеку; ``queued`` с ``lease_expired`` — возвращена в
    очередь после падения воркера.
    """

    EXECUTION_ERROR = 'execution_error', 'Ошибка исполнения'
    ATTEMPTS_EXHAUSTED = 'attempts_exhausted', 'Лимит попыток исчерпан'
    INVARIANT_VIOLATION = 'invariant_violation', 'Нарушение инвариантов'
    COMPLETENESS_LOST = 'completeness_lost', 'Комплектность утрачена'
    LEASE_EXPIRED = 'lease_expired', 'Аренда истекла — возврат в очередь'
    ENQUEUE_FAILED = 'enqueue_failed', 'Не удалось отправить в очередь'
    CANCELED = 'canceled', 'Отменена'
    MANUAL_REVIEW = 'manual_review', 'Требуется проверка человеком'


class ReviewTask(models.Model):
    """Задача сверки (S-12 — контракт; S-14 — диспетчер статусов/повторов).

    Переходы статусов, захват (аренда), повторы, отмена и восстановление
    после падения воркера — ``institute.domain.services.dispatcher``.
    ``attempts`` растёт в момент захвата (claim) до запуска исполнителя;
    ``lease_expires_at`` — аренда попытки, по истечении которой
    ``recover_stale_tasks`` возвращает running-задачу в очередь (пока есть
    попытки) или переводит в ``failed`` + ``manual_review_required``.
    ``estimated_cost``/``estimated_duration_seconds`` — оценки, переданные
    при постановке (S-31a/S-15); ``0`` означает «оценка неизвестна/не
    задана» и не обходит проверку лимитов: она всё равно выполняется, а
    ветки превышения срабатывают для положительной оценки. Снимки лимитов
    ``cost_limit``/``time_limit_seconds`` фиксируются на момент постановки.
    ``Issue``/``Document`` задача только читает: их статусы не меняются.
    """

    position = models.ForeignKey(
        Position, on_delete=models.PROTECT, null=True, blank=True,
        related_name='review_tasks', verbose_name='Должность-исполнитель',
    )
    issue = models.ForeignKey(
        'issues.Issue', on_delete=models.PROTECT, null=True, blank=True,
        related_name='review_tasks', verbose_name='Замечание-источник',
    )
    document = models.ForeignKey(
        'storage.Document', on_delete=models.PROTECT,
        related_name='review_tasks', verbose_name='Документ',
    )
    version = models.ForeignKey(
        'storage.DocumentVersion', on_delete=models.PROTECT,
        related_name='review_tasks', verbose_name='Версия документа',
    )
    skill = models.ForeignKey(
        Skill, on_delete=models.PROTECT, null=True, blank=True,
        related_name='review_tasks', verbose_name='Версия скилла задачи',
    )
    status = models.CharField(
        max_length=16,
        choices=ReviewTaskStatus.choices,
        default=ReviewTaskStatus.QUEUED,
        verbose_name='Статус задачи',
    )
    attempts = models.PositiveSmallIntegerField(default=0, verbose_name='Попыток выполнено')
    max_attempts = models.PositiveSmallIntegerField(default=3, verbose_name='Лимит попыток')
    cost_limit = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name='Лимит стоимости задачи',
    )
    time_limit_seconds = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Лимит длительности задачи, с',
    )
    estimated_cost = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0'),
        verbose_name='Оценка стоимости задачи',
    )
    estimated_duration_seconds = models.PositiveIntegerField(
        default=0, verbose_name='Оценка длительности задачи, с',
    )
    manual_review_required = models.BooleanField(
        default=False, verbose_name='Требует проверки человеком',
    )
    failure_reason = models.CharField(
        max_length=32, blank=True, default='',
        choices=ReviewTaskFailureReason.choices,
        verbose_name='Причина остановки (код)',
    )
    last_error = models.TextField(
        blank=True, default='', verbose_name='Последняя ошибка/причина',
    )
    worker_id = models.CharField(
        max_length=128, blank=True, default='',
        verbose_name='Воркер последней попытки',
    )
    lease_expires_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Аренда задачи до',
    )
    started_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Начата',
    )
    finished_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Завершена',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Задача сверки'
        verbose_name_plural = 'Задачи сверки'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=[
                    'queued', 'running', 'done', 'failed', 'canceled',
                ]),
                name='institute_reviewtask_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(max_attempts__gte=1),
                name='institute_reviewtask_max_attempts_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(attempts__lte=models.F('max_attempts')),
                name='institute_reviewtask_attempts_within_limit',
            ),
        ]

    def __str__(self) -> str:
        return f'ReviewTask #{self.pk} [{self.status}]'


class CandidateStatus(models.TextChoices):
    """Кандидат машинного статуса находки — строго три значения (FR-3/FR-5)."""

    CONFIRMED = 'confirmed', 'Подтверждено'
    NOT_CONFIRMED = 'not_confirmed', 'Не подтверждено'
    INSUFFICIENT_DATA = 'insufficient_data', 'Недостаточно данных'


class Finding(FindingValidationMixin, models.Model):
    """Находка-кандидат машинного статуса (S-12, FR-3/FR-5, И2–И4).

    Не меняет ``Issue``/``Document``: ``issue`` — только ссылка на замечание-
    источник. Вывод (confirmed/not_confirmed) невозможен без полной цитаты
    (БД-констрейнт ``institute_finding_conclusive_requires_citation``) и без
    ссылок на сборщика и верификатора (проверка сервиса/валидатора И2–И4).
    Модельный барьер: ``clean()`` прогоняет доменный ``validate_finding``
    (включая ``reconcile_candidate``) по снимку полей, ``save()`` вызывает
    ``full_clean()`` до записи; массовые ``update``/``bulk_*`` запрещены
    кастомным QuerySet — обойти И2–И4 через ORM нельзя.
    """

    objects = FindingQuerySet.as_manager()

    task = models.ForeignKey(
        ReviewTask, on_delete=models.PROTECT, related_name='findings',
        verbose_name='Задача сверки',
    )
    issue = models.ForeignKey(
        'issues.Issue', on_delete=models.PROTECT, null=True, blank=True,
        related_name='institute_findings',
        verbose_name='Замечание-источник (только ссылка, статус не меняется)',
    )
    candidate_status = models.CharField(
        max_length=20, choices=CandidateStatus.choices,
        verbose_name='Кандидат машинного статуса',
    )
    collector_status = models.CharField(
        max_length=20, choices=CandidateStatus.choices, blank=True, default='',
        verbose_name='Сырой сигнал сборщика',
    )
    verifier_status = models.CharField(
        max_length=20, choices=CandidateStatus.choices, blank=True, default='',
        verbose_name='Сырой сигнал верификатора',
    )
    quote = models.TextField(blank=True, default='', verbose_name='Дословная цитата')
    norm_document = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Документ НТД',
    )
    norm_clause = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Пункт НТД',
    )
    norm_revision = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Редакция НТД',
    )
    page_number = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Страница',
    )
    section = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Раздел',
    )
    fragment_hash = models.CharField(
        max_length=64, blank=True, default='', verbose_name='SHA-256 канонической цитаты',
    )
    ocr_confidence = models.FloatField(
        null=True, blank=True,
        verbose_name='Уверенность OCR (NULL = нет данных)',
    )
    conflicts = models.JSONField(
        default=list, blank=True, verbose_name='Конфликты источников',
    )
    collector_position = models.ForeignKey(
        Position, on_delete=models.PROTECT, null=True, blank=True,
        related_name='collector_findings', verbose_name='Должность сборщика',
    )
    collector_model = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Модель сборщика',
    )
    collector_skill = models.ForeignKey(
        Skill, on_delete=models.PROTECT, null=True, blank=True,
        related_name='collector_findings', verbose_name='Версия скилла сборщика',
    )
    collector_step = models.ForeignKey(
        SkillStep, on_delete=models.PROTECT, null=True, blank=True,
        related_name='collector_findings', verbose_name='Шаг сборщика',
    )
    verifier_position = models.ForeignKey(
        Position, on_delete=models.PROTECT, null=True, blank=True,
        related_name='verifier_findings', verbose_name='Должность верификатора',
    )
    verifier_model = models.CharField(
        max_length=128, blank=True, default='', verbose_name='Модель верификатора',
    )
    verifier_skill = models.ForeignKey(
        Skill, on_delete=models.PROTECT, null=True, blank=True,
        related_name='verifier_findings', verbose_name='Версия скилла верификатора',
    )
    verifier_step = models.ForeignKey(
        SkillStep, on_delete=models.PROTECT, null=True, blank=True,
        related_name='verifier_findings', verbose_name='Шаг верификатора',
    )
    verifier_instruction_ref = models.CharField(
        max_length=128, blank=True, default='',
        verbose_name='Отдельная инструкция верификатора (И2)',
    )
    collector_correlation_id = models.CharField(max_length=64, blank=True, default='', verbose_name='Корреляция LLM-вызова сборщика (S-15)')
    verifier_correlation_id = models.CharField(max_length=64, blank=True, default='', verbose_name='Корреляция LLM-вызова верификатора (S-16)')
    abstention_reason = models.CharField(max_length=255, blank=True, default='', verbose_name='Причина абстенции/ручной проверки (код)')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Находка'
        verbose_name_plural = 'Находки'
        ordering = ['-created_at']
        base_manager_name = 'objects'
        indexes = [
            models.Index(
                fields=['task', 'candidate_status'],
                name='institute_finding_task_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(candidate_status__in=[
                    'confirmed', 'not_confirmed', 'insufficient_data',
                ]),
                name='institute_finding_candidate_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(collector_status__in=[
                    '', 'confirmed', 'not_confirmed', 'insufficient_data',
                ]) & models.Q(verifier_status__in=[
                    '', 'confirmed', 'not_confirmed', 'insufficient_data',
                ]),
                name='institute_finding_raw_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(ocr_confidence__isnull=True)
                | (models.Q(ocr_confidence__gte=0) & models.Q(ocr_confidence__lte=1)),
                name='institute_finding_ocr_confidence_range',
            ),
            models.CheckConstraint(
                condition=models.Q(candidate_status='insufficient_data') | (
                    models.Q(quote__gt='')
                    & models.Q(norm_document__gt='')
                    & models.Q(norm_clause__gt='')
                    & models.Q(norm_revision__gt='')
                    & (models.Q(page_number__isnull=False) | models.Q(section__gt=''))
                    & models.Q(fragment_hash__gt='')
                ),
                name='institute_finding_conclusive_requires_citation',
            ),
        ]

    def __str__(self) -> str:
        return f'Finding #{self.pk} [{self.candidate_status}]'
