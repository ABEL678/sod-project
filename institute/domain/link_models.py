"""S-36 (FR-23): звенья ``Link`` и бригады ``Brigade`` — модель и инварианты.

Звено (``Link``) — это явная связка **человек + агент + проект/раздел/объект**
внутри одной компании:

* человек — ``human_user`` (субъект-человек, член компании) + подпись
  ``human_role`` (роль человека *в звене*; это НЕ ``UserProfile.role`` и НЕ
  ``ProjectMembership.role_in_project`` — RBAC-роли остаются в ядре);
* агент — должность ``agent_position`` (агент как должность-исполнитель) и
  необязательная закреплённая выдача ``agent_grant`` (``SkillGrant``).
  Человек и агент — разные поля и разные сущности, смешивать их нельзя:
  человек не становится должностью, а должность не получает прав человека;
* область — проект ``project`` (обязателен), необязательный раздел
  ``section`` и необязательный объект (``Project``/``Section``/``Document``/
  ``Issue`` через generic-ссылку). Компания целиком маршрутом не является.

Бригада (``Brigade``) — объединение звеньев под задачу с координатором-
человеком. Состав — ``BrigadeMember``; все звенья и координатор обязаны
принадлежать одной компании, а при заданном проекте бригады — тому же
проекту. Смешивать несовместимые компании/проекты нельзя.

История/аудит — журнал ``LinkAuditEvent`` (кто, что, когда); записи журнала
не удаляются вместе со звеном/бригадой (ссылка обнуляется, полезная
нагрузка остаётся). Мутации — только через сервисы ``services.links`` /
``services.brigade`` (архивация/удаление — admin/gip или суперпользователь);
админка института для этих моделей только для чтения.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models

from institute.domain.models import Position, SkillGrant, SkillStatus

#: Поддерживаемые типы объектов ссылки (generic) и глубина их «точности»:
#: документ/замечание точнее раздела, раздел точнее проекта.
OBJECT_DEPTH = {
    'storage.project': 1,
    'storage.section': 2,
    'storage.document': 3,
    'issues.issue': 3,
}


def object_scope(obj) -> dict | None:
    """Разобрать объект ссылки без импорта storage/issues (только чтение связей).

    Возвращает ``{'label', 'company_id', 'project_id', 'section_id', 'depth'}``
    или ``None`` для неподдерживаемого типа.
    """
    if obj is None:
        return None
    meta = obj._meta
    label = f'{meta.app_label}.{meta.model_name}'
    depth = OBJECT_DEPTH.get(label)
    if depth is None:
        return None
    if label == 'storage.project':
        return {
            'label': label, 'company_id': obj.company_id,
            'project_id': obj.pk, 'section_id': None, 'depth': depth,
        }
    if label == 'storage.section':
        return {
            'label': label, 'company_id': obj.project.company_id,
            'project_id': obj.project_id, 'section_id': obj.pk, 'depth': depth,
        }
    if label == 'storage.document':
        return {
            'label': label, 'company_id': obj.project.company_id,
            'project_id': obj.project_id, 'section_id': obj.section_id,
            'depth': depth,
        }
    if label == 'issues.issue':
        source = obj.document
        return {
            'label': label, 'company_id': source.project.company_id,
            'project_id': source.project_id, 'section_id': source.section_id,
            'depth': depth,
        }
    return None


def _user_company_id(user) -> int | None:
    profile = getattr(user, 'userprofile', None)
    return profile.company_id if profile is not None else None


class LinkStatus(models.TextChoices):
    ACTIVE = 'active', 'Действует'
    ARCHIVED = 'archived', 'В архиве'


class Link(models.Model):
    """Звено: человек + агент (должность/выдача) + проект/раздел/объект.

    Уникальность действующего звена: одна и та же связка (компания, человек,
    должность, выдача, проект, раздел, объект) не дублируется среди
    ``active``. Архивные звенья не участвуют в маршрутизации и не мешают
    создать новое действующее звено на ту же область.
    """

    company = models.ForeignKey(
        'storage.Company', on_delete=models.PROTECT,
        related_name='institute_links', verbose_name='Компания',
    )
    human_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='institute_links',
        verbose_name='Человек-субъект звена (не агент)',
    )
    human_role = models.CharField(
        max_length=64, blank=True, default='',
        verbose_name='Роль человека в звене (подпись, не RBAC)',
    )
    agent_position = models.ForeignKey(
        Position, on_delete=models.PROTECT, related_name='links',
        verbose_name='Должность агента',
    )
    agent_grant = models.ForeignKey(
        SkillGrant, on_delete=models.PROTECT, null=True, blank=True,
        related_name='links',
        verbose_name='Закреплённая выдача агента (пусто — все active-выдачи должности)',
    )
    project = models.ForeignKey(
        'storage.Project', on_delete=models.PROTECT,
        related_name='institute_links', verbose_name='Проект',
    )
    section = models.ForeignKey(
        'storage.Section', on_delete=models.PROTECT, null=True, blank=True,
        related_name='institute_links', verbose_name='Раздел проекта',
    )
    object_content_type = models.ForeignKey(
        ContentType, on_delete=models.PROTECT, null=True, blank=True,
        related_name='+', verbose_name='Тип объекта звена',
    )
    object_id = models.PositiveBigIntegerField(
        null=True, blank=True, verbose_name='ID объекта звена',
    )
    object = GenericForeignKey('object_content_type', 'object_id')
    priority = models.PositiveSmallIntegerField(
        default=100, verbose_name='Приоритет (меньше — важнее)',
    )
    status = models.CharField(
        max_length=16, choices=LinkStatus.choices, default=LinkStatus.ACTIVE,
        verbose_name='Статус',
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='owned_institute_links', verbose_name='Владелец звена (человек)',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='created_institute_links', verbose_name='Кто создал',
    )
    archived_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Когда архивировано',
    )
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='archived_institute_links', verbose_name='Кто архивировал',
    )
    archive_reason = models.TextField(
        blank=True, default='', verbose_name='Причина архивации',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Звено (человек + агент + объект)'
        verbose_name_plural = 'Звенья'
        ordering = ['company_id', 'priority', 'pk']
        indexes = [
            models.Index(fields=['company', 'status'], name='institute_link_company_idx'),
            models.Index(fields=['human_user', 'status'], name='institute_link_human_idx'),
            models.Index(fields=['agent_position', 'status'], name='institute_link_agent_idx'),
            models.Index(fields=['project', 'section'], name='institute_link_scope_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=['active', 'archived']),
                name='institute_link_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(object_content_type__isnull=True, object_id__isnull=True)
                    | models.Q(object_content_type__isnull=False, object_id__isnull=False)
                ),
                name='institute_link_object_pair',
            ),
            models.UniqueConstraint(
                fields=[
                    'company', 'human_user', 'agent_position', 'agent_grant',
                    'project', 'section', 'object_content_type', 'object_id',
                ],
                condition=models.Q(status='active'),
                nulls_distinct=False,
                name='institute_link_active_scope_uniq',
            ),
        ]

    def __str__(self) -> str:
        return (
            f'Link #{self.pk}: {self.human_user_id} + {self.agent_position_id} '
            f'@{self.project_id}/{self.section_id or "*"} [{self.status}]'
        )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self):
        errors: dict[str, list[str]] = {}

        def add(field: str, message: str) -> None:
            errors.setdefault(field, []).append(message)

        company_id = self.company_id
        if company_id is None:
            add('company', 'Компания звена обязательна.')
        acting = self.status == LinkStatus.ACTIVE

        if self.human_user_id:
            try:
                human = self.human_user
            except ObjectDoesNotExist:
                human = None
            if human is None:
                add('human_user', 'Человек-субъект звена не найден.')
            else:
                if _user_company_id(human) != company_id:
                    add('human_user', 'Человек-субъект звена должен принадлежать компании звена.')
                if acting and not human.is_active:
                    add('human_user', 'Деактивированный человек не может быть действующим звеном.')
        else:
            add('human_user', 'Человек-субъект звена обязателен (человек ≠ агент).')

        if self.agent_position_id:
            try:
                position = self.agent_position
            except ObjectDoesNotExist:
                position = None
            if position is None:
                add('agent_position', 'Должность агента не найдена.')
            elif acting and position.status != 'active':
                add('agent_position', 'Агент-должность должен быть в статусе active (не архивен/не стажёр).')
        else:
            add('agent_position', 'Должность агента обязательна (человек ≠ агент).')

        if self.agent_grant_id:
            try:
                grant = self.agent_grant
            except ObjectDoesNotExist:
                grant = None
            if grant is None:
                add('agent_grant', 'Выдача агента не найдена.')
            else:
                if self.agent_position_id and grant.position_id != self.agent_position_id:
                    add('agent_grant', 'Выдача относится к другой должности.')
                if acting and grant.status != 'active':
                    add('agent_grant', 'Закреплённая выдача агента должна быть active.')
                if acting and grant.skill.status != SkillStatus.APPROVED:
                    add('agent_grant', 'Закреплённый скилл агента должен быть утверждён.')

        if self.project_id:
            try:
                project = self.project
            except ObjectDoesNotExist:
                project = None
            if project is None:
                add('project', 'Проект звена не найден.')
            elif project.company_id != company_id:
                add('project', 'Проект звена принадлежит другой компании.')
        else:
            add('project', 'Проект звена обязателен (компания целиком — не маршрут).')

        if self.section_id:
            try:
                section = self.section
            except ObjectDoesNotExist:
                section = None
            if section is None:
                add('section', 'Раздел звена не найден.')
            else:
                if section.project.company_id != company_id:
                    add('section', 'Раздел звена принадлежит другой компании.')
                if self.project_id and section.project_id != self.project_id:
                    add('section', 'Раздел звена принадлежит другому проекту.')

        if self.object_content_type_id and self.object_id:
            try:
                target = self.object
            except ObjectDoesNotExist:
                target = None
            if target is None:
                add('object_id', 'Объект звена не найден.')
            else:
                scope = object_scope(target)
                if scope is None:
                    add('object_content_type', 'Тип объекта звена не поддерживается (Project/Section/Document/Issue).')
                else:
                    if scope['company_id'] != company_id:
                        add('object_id', 'Объект звена принадлежит другой компании.')
                    if self.project_id and scope['project_id'] != self.project_id:
                        add('object_id', 'Объект звена принадлежит другому проекту.')
                    if (
                        self.section_id
                        and scope['section_id'] is not None
                        and scope['section_id'] != self.section_id
                    ):
                        add('section', 'Раздел звена не совпадает с разделом объекта.')

        if errors:
            raise ValidationError(errors)


class BrigadeStatus(models.TextChoices):
    ACTIVE = 'active', 'Действует'
    ARCHIVED = 'archived', 'В архиве'


class Brigade(models.Model):
    """Бригада: объединение звеньев под задачу с координатором-человеком."""

    company = models.ForeignKey(
        'storage.Company', on_delete=models.PROTECT,
        related_name='institute_brigades', verbose_name='Компания',
    )
    name = models.CharField(max_length=255, verbose_name='Название бригады')
    task = models.TextField(verbose_name='Задача бригады')
    project = models.ForeignKey(
        'storage.Project', on_delete=models.PROTECT, null=True, blank=True,
        related_name='institute_brigades', verbose_name='Проект (необязательно)',
    )
    status = models.CharField(
        max_length=16, choices=BrigadeStatus.choices, default=BrigadeStatus.ACTIVE,
        verbose_name='Статус',
    )
    coordinator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='coordinated_institute_brigades',
        verbose_name='Координатор бригады (человек)',
    )
    coordinator_role = models.CharField(
        max_length=64, blank=True, default='',
        verbose_name='Подпись роли координатора (не RBAC)',
    )
    links = models.ManyToManyField(
        Link, through='BrigadeMember', related_name='brigades',
        verbose_name='Звенья бригады',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='created_institute_brigades', verbose_name='Кто создал',
    )
    archived_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Когда архивировано',
    )
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='archived_institute_brigades', verbose_name='Кто архивировал',
    )
    archive_reason = models.TextField(
        blank=True, default='', verbose_name='Причина архивации',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Бригада'
        verbose_name_plural = 'Бригады'
        ordering = ['company_id', 'name', 'pk']
        indexes = [
            models.Index(fields=['company', 'status'], name='institute_brigade_company_idx'),
            models.Index(fields=['coordinator', 'status'], name='institute_brigade_coord_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=['active', 'archived']),
                name='institute_brigade_status_valid',
            ),
            models.CheckConstraint(
                condition=~models.Q(name=''),
                name='institute_brigade_name_required',
            ),
            models.CheckConstraint(
                condition=~models.Q(task=''),
                name='institute_brigade_task_required',
            ),
            models.UniqueConstraint(
                fields=['company', 'name'],
                condition=models.Q(status='active'),
                name='institute_brigade_active_name_uniq',
            ),
        ]

    def __str__(self) -> str:
        return f'Brigade #{self.pk}: {self.name} [{self.status}]'

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self):
        errors: dict[str, list[str]] = {}

        def add(field: str, message: str) -> None:
            errors.setdefault(field, []).append(message)

        company_id = self.company_id
        if company_id is None:
            add('company', 'Компания бригады обязательна.')
        if not (self.name or '').strip():
            add('name', 'Название бригады обязательно.')
        if not (self.task or '').strip():
            add('task', 'Задача бригады обязательна.')
        if self.project_id:
            try:
                project = self.project
            except ObjectDoesNotExist:
                project = None
            if project is None:
                add('project', 'Проект бригады не найден.')
            elif project.company_id != company_id:
                add('project', 'Проект бригады принадлежит другой компании.')
        if self.coordinator_id:
            try:
                coordinator = self.coordinator
            except ObjectDoesNotExist:
                coordinator = None
            if coordinator is None:
                add('coordinator', 'Координатор бригады не найден.')
            else:
                if _user_company_id(coordinator) != company_id:
                    add('coordinator', 'Координатор бригады должен принадлежать компании бригады.')
                if self.status == BrigadeStatus.ACTIVE and not coordinator.is_active:
                    add('coordinator', 'Деактивированный человек не может координировать действующую бригаду.')
        else:
            add('coordinator', 'Координатор-человек обязателен.')

        if errors:
            raise ValidationError(errors)


class BrigadeMember(models.Model):
    """Участник бригады — ссылка на звено (человек+агент уже внутри звена)."""

    brigade = models.ForeignKey(
        Brigade, on_delete=models.CASCADE, related_name='members',
        verbose_name='Бригада',
    )
    link = models.ForeignKey(
        Link, on_delete=models.PROTECT, related_name='brigade_memberships',
        verbose_name='Звено',
    )
    role_in_brigade = models.CharField(
        max_length=64, blank=True, default='',
        verbose_name='Подпись роли в бригаде (не RBAC)',
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='added_institute_brigade_members', verbose_name='Кто добавил',
    )
    added_at = models.DateTimeField(auto_now_add=True, verbose_name='Когда добавлен')

    class Meta:
        verbose_name = 'Участник бригады (звено)'
        verbose_name_plural = 'Участники бригад (звенья)'
        ordering = ['brigade_id', 'pk']
        constraints = [
            models.UniqueConstraint(
                fields=['brigade', 'link'],
                name='institute_brigademember_brigade_link_uniq',
            ),
        ]

    def __str__(self) -> str:
        return f'Brigade #{self.brigade_id} ← Link #{self.link_id}'

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self):
        errors: dict[str, list[str]] = {}

        def add(field: str, message: str) -> None:
            errors.setdefault(field, []).append(message)

        if not self.brigade_id or not self.link_id:
            return
        try:
            brigade = self.brigade
            link = self.link
        except ObjectDoesNotExist:
            return
        if brigade.status != BrigadeStatus.ACTIVE:
            add('brigade', 'Состав архивной бригады изменять нельзя.')
        if link.status != LinkStatus.ACTIVE:
            add('link', 'В бригаду добавляются только действующие (active) звенья.')
        if link.company_id != brigade.company_id:
            add('link', 'Звено принадлежит другой компании — смешивать компании нельзя.')
        if brigade.project_id and link.project_id != brigade.project_id:
            add('link', 'Звено относится к другому проекту — смешивать проекты бригады нельзя.')
        if errors:
            raise ValidationError(errors)


class AuditAction(models.TextChoices):
    LINK_CREATED = 'link_created', 'Звено создано'
    LINK_UPDATED = 'link_updated', 'Звено изменено'
    LINK_ARCHIVED = 'link_archived', 'Звено архивировано'
    LINK_RESTORED = 'link_restored', 'Звено восстановлено'
    LINK_DELETED = 'link_deleted', 'Звено удалено'
    BRIGADE_CREATED = 'brigade_created', 'Бригада создана'
    BRIGADE_UPDATED = 'brigade_updated', 'Бригада изменена'
    BRIGADE_ARCHIVED = 'brigade_archived', 'Бригада архивирована'
    BRIGADE_RESTORED = 'brigade_restored', 'Бригада восстановлена'
    BRIGADE_DELETED = 'brigade_deleted', 'Бригада удалена'
    MEMBER_ADDED = 'brigade_member_added', 'Звено добавлено в бригаду'
    MEMBER_REMOVED = 'brigade_member_removed', 'Звено исключено из бригады'


class LinkAuditEvent(models.Model):
    """Журнал аудита звеньев и бригад (не удаляется вместе с сущностью)."""

    link = models.ForeignKey(
        Link, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='events', verbose_name='Звено',
    )
    brigade = models.ForeignKey(
        Brigade, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='events', verbose_name='Бригада',
    )
    action = models.CharField(
        max_length=32, choices=AuditAction.choices, verbose_name='Действие',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='institute_link_audit_events', verbose_name='Кто действовал',
    )
    actor_label = models.CharField(
        max_length=150, blank=True, default='',
        verbose_name='Имя действовавшего на момент события',
    )
    payload = models.JSONField(
        default=dict, blank=True, verbose_name='Снимок события',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Когда')

    class Meta:
        verbose_name = 'Событие аудита звена/бригады'
        verbose_name_plural = 'Журнал аудита звеньев и бригад'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['link', '-created_at'], name='institute_link_event_link_idx'),
            models.Index(fields=['brigade', '-created_at'], name='institute_link_event_brig_idx'),
        ]

    def __str__(self) -> str:
        return f'{self.action} @ {self.created_at:%Y-%m-%d %H:%M}' if self.created_at else self.action
