"""S-45 (FR-25): реестр покрытия разделов проекта — модели и инварианты.

Реестр отвечает на вопрос «по каждому разделу проекта есть закреплённый
функционал агента или явное решение «только человек»?».

* ``CoverageSection`` — запись реестра: раздел/подраздел проекта (или
  документ внутри раздела) в пределах одной компании. Владелец записи —
  человек (``owner``), источник и даты фиксируются.
* ``CoverageItem`` — функция/работа внутри раздела. Назначение агента —
  должность ``position`` + версия скилла ``skill`` + действующая выдача
  ``grant`` (и, если задано, звено ``link`` S-36); зона человека —
  ``human_owner`` (кто), ``human_role`` (роль), ``human_duty`` (обязанность),
  ``human_reason`` (обоснование) и ``human_due_date`` (срок). Статус
  покрытия НЕ хранится: он вычисляется сервисом
  ``institute.domain.services.coverage`` из действующих выдач/должностей/
  инструментов или явного решения «только человек» — «пометить covered»
  без решения уполномоченного невозможно.
* ``CoverageDecision`` — append-only журнал решений: назначен скилл+звено/
  должность (``assign_skill_unit``), «только человек» (``human_only``),
  пересмотр/повторное открытие (``reopen``) и архив (``archive``).
  Запись только добавляется сервисом; правка/удаление запрещены и моделью,
  и QuerySet-ом.

Модели не меняют ``Issue``/``Document``/``DocumentVersion``: только
собственные таблицы института.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class CoverageStatus(models.TextChoices):
    """Вычисляемый статус покрытия позиции реестра (FR-25)."""

    COVERED = 'covered', 'Покрыто агентом'
    PARTIAL = 'partial', 'Частично (требует решения)'
    UNCOVERED = 'uncovered', 'Не покрыто'
    HUMAN_ONLY = 'human_only', 'Только человек'
    ARCHIVED = 'archived', 'В архиве'


class CoverageRecordStatus(models.TextChoices):
    """Служебный статус записи реестра/позиции: действует или в архиве."""

    ACTIVE = 'active', 'Действует'
    ARCHIVED = 'archived', 'В архиве'


class CoverageDecisionAction(models.TextChoices):
    """Вид решения по позиции покрытия (журнал append-only)."""

    ASSIGN_SKILL_UNIT = 'assign_skill_unit', 'Назначен скилл + звено/должность'
    HUMAN_ONLY = 'human_only', 'Только человек'
    REOPEN = 'reopen', 'Пересмотр (открыто заново)'
    ARCHIVE = 'archive', 'В архив'


class CoverageSection(models.Model):
    """Запись реестра покрытия: раздел/подраздел проекта или документ.

    ``section``/``document`` необязательны: запись может покрывать проект
    целиком или раздел без привязки к документу. Все привязки — в пределах
    одной компании и одного проекта (проверяется ``clean``).
    """

    company = models.ForeignKey(
        'storage.Company', on_delete=models.PROTECT,
        related_name='institute_coverage_sections', verbose_name='Компания',
    )
    project = models.ForeignKey(
        'storage.Project', on_delete=models.PROTECT,
        related_name='institute_coverage_sections', verbose_name='Проект',
    )
    section = models.ForeignKey(
        'storage.Section', on_delete=models.PROTECT, null=True, blank=True,
        related_name='institute_coverage_sections', verbose_name='Раздел проекта',
    )
    document = models.ForeignKey(
        'storage.Document', on_delete=models.PROTECT, null=True, blank=True,
        related_name='institute_coverage_sections', verbose_name='Документ',
    )
    code = models.CharField(max_length=64, verbose_name='Код записи реестра')
    title = models.CharField(max_length=255, verbose_name='Название раздела')
    description = models.TextField(blank=True, default='', verbose_name='Описание')
    status = models.CharField(
        max_length=16, choices=CoverageRecordStatus.choices,
        default=CoverageRecordStatus.ACTIVE, verbose_name='Статус записи',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='owned_institute_coverage_sections',
        verbose_name='Владелец записи (человек)',
    )
    source = models.CharField(
        max_length=128, blank=True, default='manual', verbose_name='Источник',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='created_institute_coverage_sections',
        verbose_name='Кто создал',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Изменена')

    class Meta:
        verbose_name = 'Раздел реестра покрытия'
        verbose_name_plural = 'Реестр покрытия: разделы'
        ordering = ['company_id', 'project_id', 'code', 'pk']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'project', 'section', 'document', 'code'],
                nulls_distinct=False,
                name='institute_cov_section_scope_code_uniq',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['active', 'archived']),
                name='institute_cov_section_status_valid',
            ),
            models.CheckConstraint(
                condition=~Q(document__isnull=False) | Q(section__isnull=False),
                name='institute_cov_section_document_requires_section',
            ),
        ]

    def __str__(self) -> str:
        return f'CoverageSection #{self.pk}: {self.code} — {self.title}'

    def clean(self):
        errors: dict[str, list[str]] = {}
        if self.project_id and self.company_id and self.project.company_id != self.company_id:
            errors.setdefault('project', []).append(
                'Проект не принадлежит указанной компании.',
            )
        if self.section_id and self.project_id and self.section.project_id != self.project_id:
            errors.setdefault('section', []).append(
                'Раздел не принадлежит указанному проекту.',
            )
        if self.document_id and self.project_id and self.document.project_id != self.project_id:
            errors.setdefault('document', []).append(
                'Документ не принадлежит указанному проекту.',
            )
        if (
            self.document_id and self.section_id
            and self.document.section_id != self.section_id
        ):
            errors.setdefault('document', []).append(
                'Документ не принадлежит указанному разделу.',
            )
        if self.document_id and not self.section_id:
            errors.setdefault('document', []).append(
                'Документ указывается только вместе с разделом.',
            )
        if not (self.code or '').strip():
            errors.setdefault('code', []).append('Код записи реестра обязателен.')
        if not (self.title or '').strip():
            errors.setdefault('title', []).append('Название раздела обязательно.')
        if errors:
            raise ValidationError(errors)


class CoverageItem(models.Model):
    """Функция/работа раздела: назначенный агент (должность+скилл+выдача)
    или зона ответственности человека.

    Статус покрытия вычисляется (не хранится): см. ``coverage.compute_coverage``.
    ``status='archived'`` — позиция выведена в архив (учитывается как
    ``archived``, не как молчаливое покрытие).
    """

    section = models.ForeignKey(
        CoverageSection, on_delete=models.PROTECT, related_name='items',
        verbose_name='Раздел реестра',
    )
    code = models.CharField(max_length=64, verbose_name='Код функции/работы')
    title = models.CharField(max_length=255, verbose_name='Функция/работа')
    description = models.TextField(blank=True, default='', verbose_name='Описание')
    status = models.CharField(
        max_length=16, choices=CoverageRecordStatus.choices,
        default=CoverageRecordStatus.ACTIVE, verbose_name='Статус позиции',
    )
    # Назначение агента: должность + версия скилла + выдача + (опционально) звено.
    position = models.ForeignKey(
        'institute.Position', on_delete=models.PROTECT, null=True, blank=True,
        related_name='coverage_items', verbose_name='Назначенная должность агента',
    )
    skill = models.ForeignKey(
        'institute.Skill', on_delete=models.PROTECT, null=True, blank=True,
        related_name='coverage_items', verbose_name='Назначенная версия скилла',
    )
    grant = models.ForeignKey(
        'institute.SkillGrant', on_delete=models.PROTECT, null=True, blank=True,
        related_name='coverage_items', verbose_name='Назначенная выдача скилла',
    )
    link = models.ForeignKey(
        'institute.Link', on_delete=models.PROTECT, null=True, blank=True,
        related_name='coverage_items', verbose_name='Назначенное звено (S-36)',
    )
    required_tools = models.JSONField(
        default=list, blank=True,
        verbose_name='Необходимые инструменты (allowlist должности)',
    )
    # Зона ответственности человека (заполняется решением human_only).
    human_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name='institute_coverage_responsibilities',
        verbose_name='Ответственный человек',
    )
    human_role = models.CharField(
        max_length=64, blank=True, default='',
        verbose_name='Роль ответственного',
    )
    human_duty = models.TextField(
        blank=True, default='', verbose_name='Обязанность человека',
    )
    human_reason = models.TextField(
        blank=True, default='', verbose_name='Обоснование «только человек»',
    )
    human_due_date = models.DateField(
        null=True, blank=True, verbose_name='Срок пересмотра',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='owned_institute_coverage_items',
        verbose_name='Владелец позиции (человек)',
    )
    source = models.CharField(
        max_length=128, blank=True, default='manual', verbose_name='Источник',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='created_institute_coverage_items',
        verbose_name='Кто создал',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Изменена')

    class Meta:
        verbose_name = 'Позиция реестра покрытия (функция/работа)'
        verbose_name_plural = 'Реестр покрытия: позиции'
        ordering = ['section_id', 'code', 'pk']
        indexes = [
            models.Index(
                fields=['section', 'status'], name='institute_cov_item_sec_idx',
            ),
            models.Index(
                fields=['position', 'status'], name='institute_cov_item_pos_idx',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['section', 'code'],
                name='institute_cov_item_section_code_uniq',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['active', 'archived']),
                name='institute_cov_item_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(position__isnull=True, skill__isnull=True)
                | Q(position__isnull=False, skill__isnull=False),
                name='institute_cov_item_assignment_pair',
            ),
            models.CheckConstraint(
                condition=Q(grant__isnull=True)
                | Q(position__isnull=False, skill__isnull=False),
                name='institute_cov_item_grant_requires_pair',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        human_owner__isnull=True,
                        human_role='',
                        human_duty='',
                        human_reason='',
                        human_due_date__isnull=True,
                    )
                    | (
                        Q(human_owner__isnull=False)
                        & ~Q(human_role='')
                        & ~Q(human_duty='')
                        & ~Q(human_reason='')
                        & Q(human_due_date__isnull=False)
                    )
                ),
                name='institute_cov_item_human_zone_complete',
            ),
        ]

    def __str__(self) -> str:
        return f'CoverageItem #{self.pk}: {self.code} — {self.title}'

    @property
    def has_human_zone(self) -> bool:
        return bool(self.human_owner_id and self.human_due_date)


class CoverageDecisionQuerySet(models.QuerySet):
    """Журнал решений покрытия — только вставка: правка/удаление отклоняются.

    Единственное допустимое массовое изменение — ``update(actor=None)``:
    его делает Django-коллектор при удалении пользователя (``SET_NULL`` для
    подписи-атрибута ``actor``). Содержимое решения неизменно.
    """

    _IMMUTABLE_MESSAGE = (
        'Журнал решений покрытия неизменяем: строки только добавляются '
        'сервисом coverage (assign_skill_unit/human_only/reopen/archive).'
    )

    def update(self, **kwargs):
        if set(kwargs) == {'actor'} and kwargs['actor'] is None:
            return super().update(**kwargs)
        raise ValueError(self._IMMUTABLE_MESSAGE)

    def delete(self):
        raise ValueError(self._IMMUTABLE_MESSAGE)

    def bulk_create(self, objs, *args, **kwargs):
        raise ValueError(self._IMMUTABLE_MESSAGE)

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValueError(self._IMMUTABLE_MESSAGE)


class CoverageDecision(models.Model):
    """Решение по позиции покрытия (append-only, с подписью-атрибутом).

    Повторное решение — новая строка: история сохраняется целиком.
    ``actor`` — FK с ``SET_NULL`` (удаление пользователя не стирает факт),
    ``actor_name``/``actor_role`` — снимок на момент решения.
    """

    item = models.ForeignKey(
        CoverageItem, on_delete=models.PROTECT, related_name='decisions',
        verbose_name='Позиция покрытия',
    )
    action = models.CharField(
        max_length=32, choices=CoverageDecisionAction.choices,
        verbose_name='Решение',
    )
    reason = models.TextField(blank=True, default='', verbose_name='Обоснование')
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='coverage_decisions', verbose_name='Автор решения',
    )
    actor_name = models.CharField(
        max_length=150, blank=True, default='',
        verbose_name='Автор (имя на момент решения)',
    )
    actor_role = models.CharField(
        max_length=32, blank=True, default='',
        verbose_name='Роль автора на момент решения',
    )
    payload = models.JSONField(
        default=dict, blank=True, verbose_name='Снимок решения',
    )
    decided_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Когда решено',
    )

    objects = CoverageDecisionQuerySet.as_manager()

    class Meta:
        verbose_name = 'Решение по позиции покрытия'
        verbose_name_plural = 'Реестр покрытия: история решений'
        ordering = ['-decided_at', '-pk']
        base_manager_name = 'objects'
        indexes = [
            models.Index(
                fields=['item', '-decided_at'], name='institute_cov_dec_item_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(action__in=[
                    'assign_skill_unit', 'human_only', 'reopen', 'archive',
                ]),
                name='institute_cov_decision_action_valid',
            ),
            models.CheckConstraint(
                condition=Q(action='assign_skill_unit') | ~Q(reason=''),
                name='institute_cov_decision_reason_required',
            ),
        ]

    def __str__(self) -> str:
        return f'Решение по покрытию #{self.item_id}: {self.get_action_display()}'

    def save(self, *args, **kwargs):
        """Запись неизменяема: повторный ``save()`` существующей строки запрещён."""
        if self.pk is not None:
            raise ValueError(
                'Журнал решений покрытия неизменяем: строка только добавляется',
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            'Журнал решений покрытия неизменяем: строка не удаляется',
        )
