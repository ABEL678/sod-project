"""Админка института (S-11…S-13): UI реестров, задач и находок.

Доступна независимо от ``AI_CHECKS_ENABLED``: реестры института и их
миграции от фича-флага сверки не зависят (FR-10, S-11). Утверждённые и
выведенные версии скиллов в админке только для просмотра; действия —
через сервисы ``approve_skill`` / ``retire_skill`` / ``new_skill_version``.
Выдачи скиллов (``SkillGrantAdmin``) в админке только для просмотра:
выдача/аттестация/отзыв — через сервисы ``issue_grant`` / ``attest_grant`` /
``revoke_grant`` / ``archive_grant`` (история и аудит не обходятся).
Записи реестров и доказательства не удаляются (архив/вывод из обращения).
"""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from institute.domain.invariants import InvariantViolation
from institute.domain.attestation_models import (
    AttestationCycle,
    AttestationEvent,
    PositionEmployment,
)
from institute.domain.coverage_models import (
    CoverageDecision,
    CoverageItem,
    CoverageSection,
)
from institute.domain.link_models import (
    Brigade,
    BrigadeMember,
    Link,
    LinkAuditEvent,
)
from institute.domain.models import (
    Finding,
    Position,
    ReviewTask,
    Skill,
    SkillGrant,
    SkillStatus,
    SkillStep,
)
from institute.domain.services import attestation, dispatcher, registry


class SkillStepInline(admin.TabularInline):
    model = SkillStep
    extra = 0
    fields = (
        'step_id', 'order', 'kind', 'action', 'prompt_ref', 'tools',
        'requires_citations', 'description',
    )
    ordering = ('order', 'step_id')

    def has_add_permission(self, request, obj=None):
        if obj is not None and obj.status != SkillStatus.DRAFT:
            return False
        return super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.status != SkillStatus.DRAFT:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.status != SkillStatus.DRAFT:
            return False
        return super().has_delete_permission(request, obj)


@admin.register(Position)
class PositionAdmin(admin.ModelAdmin):
    list_display = (
        'code', 'title', 'department', 'status', 'primary_model',
        'fallback_model', 'parallel_tasks',
    )
    list_filter = ('status', 'department')
    search_fields = ('code', 'title', 'department', 'primary_model')
    readonly_fields = ('change_status', 'created_at', 'updated_at')
    fieldsets = (
        (None, {'fields': ('code', 'title', 'department', 'status')}),
        ('Модели (параметр должности, не инструкция)', {
            'fields': ('primary_model', 'fallback_model'),
        }),
        ('Полномочия и инструменты', {
            'fields': ('change_status', 'propose_artifacts', 'tools'),
        }),
        ('Лимиты (И8)', {
            'fields': (
                'task_cost_limit', 'task_time_limit_seconds', 'parallel_tasks',
            ),
        }),
        ('Память', {'fields': ('memory_personal', 'memory_department', 'notes')}),
        ('Служебное', {'fields': ('created_at', 'updated_at')}),
    )

    def has_delete_permission(self, request, obj=None):
        # Должность выводится в архив статусом, а не удаляется.
        return False


@admin.register(Skill)
class SkillAdmin(admin.ModelAdmin):
    list_display = ('code', 'version', 'title', 'status', 'owner', 'eval_ref')
    list_filter = ('status',)
    search_fields = ('code', 'title', 'owner')
    inlines = (SkillStepInline,)
    readonly_fields = ('code', 'version', 'status', 'created_at', 'updated_at')
    fieldsets = (
        (None, {'fields': ('code', 'version', 'title', 'status', 'owner', 'eval_ref')}),
        ('Содержание', {
            'fields': (
                'description', 'changelog', 'inputs', 'outputs',
                'acceptance_criteria', 'citation_rules', 'abstention_rules',
            ),
        }),
        ('Служебное', {'fields': ('created_at', 'updated_at')}),
    )
    actions = ('approve_selected', 'retire_selected', 'create_next_version')

    def get_readonly_fields(self, request, obj=None):
        if obj is not None and obj.status != SkillStatus.DRAFT:
            return [field.name for field in Skill._meta.fields]
        return super().get_readonly_fields(request, obj)

    def has_add_permission(self, request):
        # Первая версия — через сервис/seed-импорт; новые версии — действием.
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.status != SkillStatus.DRAFT:
            return False
        return super().has_change_permission(request, obj)

    @admin.action(description='Утвердить выбранные черновики (нужен eval_ref и владелец)')
    def approve_selected(self, request, queryset):
        for skill in queryset:
            try:
                registry.approve_skill(skill)
            except (ValidationError, InvariantViolation) as exc:
                self.message_user(
                    request, f'{skill.code} v{skill.version}: {exc}', messages.ERROR,
                )
            else:
                self.message_user(
                    request, f'{skill.code} v{skill.version}: утверждён.',
                    messages.SUCCESS,
                )

    @admin.action(description='Вывести из обращения (retired); открытые выдачи отзываются')
    def retire_selected(self, request, queryset):
        for skill in queryset:
            try:
                registry.retire_skill(skill, by=request.user.get_username())
            except (ValidationError, InvariantViolation) as exc:
                self.message_user(
                    request, f'{skill.code} v{skill.version}: {exc}', messages.ERROR,
                )
            else:
                self.message_user(
                    request, f'{skill.code} v{skill.version}: выведен из обращения.',
                    messages.SUCCESS,
                )

    @admin.action(description='Создать следующий черновик версии (копия этой версии)')
    def create_next_version(self, request, queryset):
        for skill in queryset:
            try:
                new_skill = registry.new_skill_version(skill)
            except (ValidationError, InvariantViolation) as exc:
                self.message_user(
                    request, f'{skill.code} v{skill.version}: {exc}', messages.ERROR,
                )
            else:
                self.message_user(
                    request,
                    f'{skill.code}: создан черновик v{new_skill.version}.',
                    messages.SUCCESS,
                )


@admin.register(SkillGrant)
class SkillGrantAdmin(admin.ModelAdmin):
    """Выдачи скиллов — только просмотр; мутации идут через сервисы реестра."""

    list_display = (
        'position', 'skill', 'status', 'granted_by', 'attested_at',
        'attested_by', 'eval_ref',
    )
    list_filter = ('status',)
    search_fields = ('position__code', 'skill__code', 'granted_by')
    readonly_fields = [field.name for field in SkillGrant._meta.fields]
    actions = ('reattestate_selected', 'rollback_selected')
    fields = (
        'position', 'skill', 'status', 'granted_by', 'attested_at',
        'attested_by', 'attestation_ref', 'eval_ref', 'revoked_at',
        'revoked_by', 'revoke_reason', 'owner', 'attestation_status',
        'baseline_provider', 'baseline_primary_model', 'baseline_fallback_model',
        'granted_at', 'updated_at',
    )

    def has_add_permission(self, request):
        # Выдача создаётся сервисом issue_grant / seed-импортом.
        return False

    def has_change_permission(self, request, obj=None):
        # Правка (аттестация, замещение, отзыв) — только через сервисы.
        return False

    def has_delete_permission(self, request, obj=None):
        # Выдача отзывается/архивируется статусом, журнал сохраняется.
        return False

    @admin.action(description='S-35: реаттестовать выбранные выдачи по S-35a (без подделки PASS)')
    def reattestate_selected(self, request, queryset):
        for grant in queryset:
            try:
                result = attestation.reattestate(
                    grant, actor=request.user, trigger='manual',
                    reason='Реаттестация через админку института.',
                )
            except (PermissionDenied, ValidationError, InvariantViolation) as exc:
                self.message_user(request, f'#{grant.pk}: {exc}', messages.ERROR)
            else:
                level = messages.SUCCESS if result.passed else messages.WARNING
                self.message_user(
                    request,
                    f'#{grant.pk}: {result.status}; {"; ".join(result.reasons) or "ok"}',
                    level,
                )

    @admin.action(description='S-35: откатить выбранные выдачи на предыдущую версию (только с PASS)')
    def rollback_selected(self, request, queryset):
        for grant in queryset:
            try:
                restored = attestation.rollback_grant(
                    grant, actor=request.user,
                    reason='Откат через админку института.',
                )
            except (PermissionDenied, ValidationError, InvariantViolation) as exc:
                self.message_user(request, f'#{grant.pk}: {exc}', messages.ERROR)
            else:
                self.message_user(
                    request,
                    f'#{grant.pk}: откат на #{restored.pk} '
                    f'({restored.skill.code} v{restored.skill.version}).',
                    messages.SUCCESS,
                )


@admin.register(PositionEmployment)
class PositionEmploymentAdmin(admin.ModelAdmin):
    """Кадровые привязки S-35 — только просмотр (мутации через сервисы)."""

    list_display = ('position', 'company', 'owner_user', 'hired_by_label', 'hired_at')
    list_filter = ('company',)
    search_fields = ('position__code', 'owner_user__username')
    readonly_fields = [field.name for field in PositionEmployment._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AttestationCycle)
class AttestationCycleAdmin(admin.ModelAdmin):
    """Циклы аттестации S-35 — история только для чтения."""

    list_display = (
        'id', 'grant', 'position', 'skill', 'trigger', 'status', 'cycle_no',
        'model_name', 'provider', 'eval_run', 'result_reason', 'created_at',
    )
    list_filter = ('status', 'trigger', 'provider')
    search_fields = ('grant__position__code', 'skill__code', 'model_name', 'idempotency_key')
    readonly_fields = [field.name for field in AttestationCycle._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AttestationEvent)
class AttestationEventAdmin(admin.ModelAdmin):
    """Append-only журнал S-35 — только чтение; записи не удаляются."""

    list_display = (
        'id', 'action', 'actor_label', 'company', 'position', 'grant',
        'result', 'created_at',
    )
    list_filter = ('action', 'company')
    search_fields = ('actor_label', 'reason', 'result')
    readonly_fields = [field.name for field in AttestationEvent._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReviewTask)
class ReviewTaskAdmin(admin.ModelAdmin):
    """Задачи сверки — только просмотр (создаёт/ведёт диспетчер, S-14).

    Действия — только вызовы сервисов диспетчера: отмена queued/running
    задачи и восстановление зависших running-задач (истёкшая аренда).
    Создание задач, ручные переводы статусов и правка полей в админке
    закрыты. Это служебный список, а не человеческая панель находок (S-17).
    """

    list_display = (
        'id', 'position', 'issue', 'document', 'version', 'status',
        'attempts', 'max_attempts', 'manual_review_required',
        'failure_reason', 'lease_expires_at', 'created_at',
    )
    list_filter = ('status', 'manual_review_required', 'failure_reason')
    search_fields = ('position__code', 'document__code')
    readonly_fields = [field.name for field in ReviewTask._meta.fields]
    actions = ('cancel_selected', 'recover_stale')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='Отменить выбранные queued/running задачи (→ canceled)')
    def cancel_selected(self, request, queryset):
        for task in queryset:
            try:
                dispatcher.cancel_review_task(
                    task.pk,
                    reason='Отменено через служебный список ReviewTask.',
                    by=str(getattr(request, 'user', '')),
                )
            except (ValidationError, InvariantViolation) as exc:
                self.message_user(request, f'#{task.pk}: {exc}', messages.ERROR)
            else:
                self.message_user(request, f'#{task.pk}: отменена.', messages.SUCCESS)

    @admin.action(description='Восстановить running-задачи с истёкшей арендой')
    def recover_stale(self, request, queryset):
        try:
            report = dispatcher.recover_stale_tasks()
        except (ValidationError, InvariantViolation) as exc:
            self.message_user(request, str(exc), messages.ERROR)
        else:
            self.message_user(
                request,
                f'Возвращено в очередь: {len(report.requeued)}; '
                f'на проверку человеку (лимит попыток): {len(report.failed)}.',
                messages.SUCCESS,
            )


@admin.register(Finding)
class FindingAdmin(admin.ModelAdmin):
    """Находки — только просмотр; человеческие решения — S-17 (не этот пакет)."""

    list_display = (
        'id', 'task', 'issue', 'candidate_status', 'norm_document',
        'norm_clause', 'page_number', 'ocr_confidence', 'created_at',
    )
    list_filter = ('candidate_status',)
    search_fields = ('norm_document', 'norm_clause', 'quote')
    readonly_fields = [field.name for field in Finding._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --------------------------------------------------------------------------
# S-36 (FR-23): звенья и бригады — только просмотр, мутации через сервисы
# --------------------------------------------------------------------------

@admin.register(Link)
class LinkAdmin(admin.ModelAdmin):
    """Звенья «человек + агент + раздел/объект» — только просмотр и история."""

    list_display = (
        'id', 'company', 'human_user', 'human_role', 'agent_position',
        'agent_grant', 'project', 'section', 'object_id', 'priority',
        'status', 'owner', 'created_at',
    )
    list_filter = ('status', 'company', 'human_role')
    search_fields = (
        'human_user__username', 'human_role', 'agent_position__code',
        'project__code', 'section__code',
    )
    readonly_fields = [field.name for field in Link._meta.fields]
    fields = (
        'company', 'human_user', 'human_role', 'agent_position', 'agent_grant',
        'project', 'section', 'object_content_type', 'object_id', 'priority',
        'status', 'owner', 'created_by', 'archived_at', 'archived_by',
        'archive_reason', 'created_at', 'updated_at',
    )

    def has_add_permission(self, request):
        # Звено создаётся сервисом services.links.create_link (аудит/валидация).
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Удаление — сервисом delete_link (только архивное, admin/gip, аудит).
        return False


class BrigadeMemberInline(admin.TabularInline):
    model = BrigadeMember
    extra = 0
    fields = ('link', 'role_in_brigade', 'added_by', 'added_at')
    readonly_fields = fields
    ordering = ('pk',)

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Brigade)
class BrigadeAdmin(admin.ModelAdmin):
    """Бригады — только просмотр; состав/архивация — сервисами brigade."""

    list_display = (
        'id', 'company', 'name', 'task', 'project', 'coordinator',
        'coordinator_role', 'status', 'created_by', 'created_at',
    )
    list_filter = ('status', 'company', 'project')
    search_fields = ('name', 'task', 'coordinator__username', 'project__code')
    readonly_fields = [field.name for field in Brigade._meta.fields]
    inlines = (BrigadeMemberInline,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BrigadeMember)
class BrigadeMemberAdmin(admin.ModelAdmin):
    list_display = ('id', 'brigade', 'link', 'role_in_brigade', 'added_by', 'added_at')
    list_filter = ('brigade',)
    readonly_fields = [field.name for field in BrigadeMember._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LinkAuditEvent)
class LinkAuditEventAdmin(admin.ModelAdmin):
    """Журнал аудита звеньев/бригад — только чтение (записи не удаляются)."""

    list_display = ('id', 'action', 'link', 'brigade', 'actor_label', 'created_at')
    list_filter = ('action',)
    search_fields = ('actor_label',)
    readonly_fields = [field.name for field in LinkAuditEvent._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

# --------------------------------------------------------------------------
# S-45 (FR-25): реестр покрытия — только просмотр и история решений
# --------------------------------------------------------------------------

@admin.register(CoverageSection)
class CoverageSectionAdmin(admin.ModelAdmin):
    """Записи реестра покрытия — только просмотр; создание через сервис coverage."""

    list_display = (
        'id', 'code', 'title', 'company', 'project', 'section', 'document',
        'status', 'owner', 'source', 'created_at',
    )
    list_filter = ('status', 'company', 'project')
    search_fields = ('code', 'title', 'project__code', 'section__code')
    readonly_fields = [field.name for field in CoverageSection._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CoverageItem)
class CoverageItemAdmin(admin.ModelAdmin):
    """Позиции покрытия — только просмотр; статус покрытия вычисляется сервисом."""

    list_display = (
        'id', 'section', 'code', 'title', 'status', 'position', 'skill',
        'grant', 'link', 'human_owner', 'human_due_date', 'owner',
    )
    list_filter = ('status', 'section__company')
    search_fields = ('code', 'title', 'section__code', 'position__code', 'skill__code')
    readonly_fields = [field.name for field in CoverageItem._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CoverageDecision)
class CoverageDecisionAdmin(admin.ModelAdmin):
    """Журнал решений покрытия — только чтение (append-only, записи не удаляются)."""

    list_display = ('id', 'item', 'action', 'actor_name', 'actor_role', 'decided_at')
    list_filter = ('action',)
    search_fields = ('actor_name', 'reason')
    readonly_fields = [field.name for field in CoverageDecision._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
