from django.contrib import admin
from .domain.models import (
    ChangeSetEntry,
    ChangePermissionOriginal,
    ChangePermissionOriginalRegistry,
    Company, Customer, Project, Section, Document, DocumentVersion, UserProfile, ProjectMembership,
    SectionAssignment,
    DocumentView, Specification, VorItem,
    DesignTask, DesignTaskStatusLog, DesignTaskAttachment, TaskTemplate,
    DesignTaskChecklistItem,
)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'created_at')
    search_fields = ('name',)
    exclude = ('created_at',)


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'company', 'customer', 'status', 'gip')
    list_filter = ('company', 'status')
    search_fields = ('code', 'name')


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ('name', 'company')
    list_filter = ('company',)
    search_fields = ('name',)


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'project', 'order')
    list_filter = ('project',)
    search_fields = ('code', 'name')


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'project', 'section', 'doc_type', 'state', 'is_attached')
    list_filter = ('project', 'section', 'doc_type', 'state', 'is_attached')
    search_fields = ('code', 'name')
    readonly_fields = ('state',)


@admin.register(DocumentVersion)
class DocumentVersionAdmin(admin.ModelAdmin):
    list_display = ('document', 'version_number', 'uploaded_at', 'uploaded_by')
    list_filter = ('document__project',)
    # W7: «Исходная версия» валидна в данных, но не в choices поля модели
    # (без миграции) — форма админки отвергла бы её как недопустимый
    # вариант. Причина версии правится только загрузкой через сервис.
    readonly_fields = ('reason_type',)


@admin.register(ChangeSetEntry)
class ChangeSetEntryAdmin(admin.ModelAdmin):
    """Журнал изменений — только чтение (аудиторский след, SPEC 2.0 w0 п.8)."""

    list_display = (
        'version', 'entry_type', 'created_by', 'created_at',
    )
    list_filter = ('entry_type', 'version__document__project')
    search_fields = (
        'version__document__code', 'affected_sheets', 'text',
    )
    readonly_fields = (
        'version', 'entry_type', 'text', 'affected_sheets',
        'created_by', 'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ChangePermissionOriginal)
class ChangePermissionOriginalAdmin(admin.ModelAdmin):
    """Инвентарная книга подлинников РВИ — только чтение (архив)."""

    list_display = (
        'permission', 'record_type', 'inventory_number', 'sha256',
        'recorded_at',
    )
    list_filter = ('record_type',)
    search_fields = ('permission__code', 'inventory_number')
    readonly_fields = (
        'permission', 'file', 'sha256', 'inventory_number', 'recorded_at',
        'record_type',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ChangePermissionOriginalRegistry)
class ChangePermissionOriginalRegistryAdmin(admin.ModelAdmin):
    list_display = ('organization', 'last_number')
    search_fields = ('organization__name',)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'company')
    list_filter = ('role', 'company')
    filter_horizontal = ('allowed_sections',)


@admin.register(ProjectMembership)
class ProjectMembershipAdmin(admin.ModelAdmin):
    list_display = ('project', 'user', 'role_in_project')
    list_filter = ('project', 'role_in_project')


@admin.register(SectionAssignment)
class SectionAssignmentAdmin(admin.ModelAdmin):
    """Руководитель группы на разделе (Ф0.1, ТЗ 4.0 R22).

    Черновой путь назначения до UI Ф0.2: администратор выбирает проект,
    раздел и участника. ``is_gap`` (подпись «ГАП») допустим только для
    раздела АР — проверка в сервисе assign_section_leader; админка
    показывает флажок для всех разделов, поэтому назначение ГАП здесь
    делать не следует (UI Ф0.2 ограничит выбор).
    """

    list_display = ('project', 'section', 'user', 'is_gap', 'created_by', 'created_at')
    list_filter = ('project', 'is_gap')
    search_fields = ('user__username', 'section__code')
    list_select_related = ('project', 'section', 'user', 'created_by')


@admin.register(DocumentView)
class DocumentViewAdmin(admin.ModelAdmin):
    list_display = ('name', 'project', 'user', 'is_shared', 'created_at')
    list_filter = ('project', 'is_shared')
    search_fields = ('name',)


@admin.register(Specification)
class SpecificationAdmin(admin.ModelAdmin):
    list_display = (
        'code', 'name', 'section_code', 'unit', 'quantity', 'project',
    )
    list_filter = ('project', 'section_code')
    search_fields = ('code', 'name')


@admin.register(VorItem)
class VorItemAdmin(admin.ModelAdmin):
    list_display = (
        'code', 'name', 'section_code', 'unit', 'quantity', 'project',
    )
    list_filter = ('project', 'section_code')
    search_fields = ('code', 'name')


# === Модуль «Задания» (DesignTask), Этап 1 — базовая регистрация ===


@admin.register(DesignTask)
class DesignTaskAdmin(admin.ModelAdmin):
    """Задание: поле «Цикл» только для чтения.

    Привязку задания к циклу выполняет сервис
    ``waves.domain.services.assign_task``: он проверяет права правки
    задания, совпадение проекта и статус цикла (planned / in_progress).
    Правка ``wave`` в админке обошла бы эти инварианты (цикл чужого
    проекта, цикл в review/closed) — поле показывается, но не
    редактируется.
    """

    list_display = (
        'id', 'title', 'project', 'source_section', 'target_section',
        'author', 'assignee', 'status', 'priority', 'due_date', 'created_at',
    )
    list_filter = ('project', 'status', 'priority')
    search_fields = ('title', 'description', 'external_id')
    readonly_fields = ('wave',)
    list_select_related = (
        'project', 'source_section', 'target_section', 'author',
        'assignee', 'template',
    )


@admin.register(DesignTaskStatusLog)
class DesignTaskStatusLogAdmin(admin.ModelAdmin):
    list_display = ('task', 'old_status', 'new_status', 'changed_by', 'created_at')
    list_filter = ('new_status',)
    search_fields = ('task__title', 'comment')
    list_select_related = ('task', 'changed_by')


@admin.register(DesignTaskAttachment)
class DesignTaskAttachmentAdmin(admin.ModelAdmin):
    list_display = ('task', 'kind', 'document', 'file', 'uploaded_by', 'created_at')
    list_filter = ('kind',)
    search_fields = ('task__title',)
    list_select_related = ('task', 'document', 'uploaded_by')


@admin.register(TaskTemplate)
class TaskTemplateAdmin(admin.ModelAdmin):
    list_display = (
        'title', 'company', 'source_section', 'target_section',
        'default_duration_days', 'is_active',
    )
    list_filter = ('company', 'is_active')
    search_fields = ('title', 'description')


@admin.register(DesignTaskChecklistItem)
class DesignTaskChecklistItemAdmin(admin.ModelAdmin):
    list_display = ('task', 'text', 'is_done', 'done_by', 'done_at')
    list_filter = ('is_done',)
    search_fields = ('text', 'task__title')
    list_select_related = ('task', 'done_by')
