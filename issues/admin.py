from django.contrib import admin

from .models import Issue, IssueClosureLog, IssueFlagLog


@admin.register(Issue)
class IssueAdmin(admin.ModelAdmin):
    """Замечания в админке: блокирующий флаг — только чтение.

    Смена флага выполняется в интерфейсе замечания через сервис
    (автор или ГИП проекта, с обоснованием и записью в журнал).
    """

    list_display = (
        'id', 'document', 'status', 'is_blocking', 'author', 'created_at',
    )
    list_filter = ('status', 'is_blocking')
    search_fields = ('description', 'document__code', 'document__name')
    readonly_fields = (
        'is_blocking', 'created_at', 'updated_at', 'closed_at', 'closed_by',
    )


@admin.register(IssueClosureLog)
class IssueClosureLogAdmin(admin.ModelAdmin):
    """Журнал закрытия замечаний: только чтение — история снятия/аннулирования.

    Записи создаются сервисом ``update_issue_status`` при закрытии замечания
    человеком; смена цикла, возврат в следующий цикл и переприём их не создают
    (решение владельца 22.12.2026).
    """

    list_display = ('issue', 'status', 'previous_status', 'closed_by', 'closed_at')
    list_filter = ('status',)
    search_fields = ('issue__description',)
    readonly_fields = (
        'issue', 'status', 'previous_status', 'closed_by', 'closed_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(IssueFlagLog)
class IssueFlagLogAdmin(admin.ModelAdmin):
    list_display = ('issue', 'old_value', 'new_value', 'changed_by', 'created_at')
    list_filter = ('old_value', 'new_value')
    search_fields = ('issue__description', 'justification')
    readonly_fields = (
        'issue', 'old_value', 'new_value', 'justification', 'changed_by',
        'created_at',
    )

    def has_add_permission(self, request):
        return False
