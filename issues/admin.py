from django.contrib import admin

from .models import Issue, IssueClosureLog, IssueFlagLog


@admin.register(Issue)
class IssueAdmin(admin.ModelAdmin):
    """Замечания в админке: флаг и статус — только чтение.

    Смена флага выполняется в интерфейсе замечания через сервис
    (автор или ГИП проекта, с обоснованием и записью в журнал).
    Статус — тем же путём: закрытие/аннулирование и переоткрытие делает
    только ``update_issue_status()`` (журнал ``IssueClosureLog``, ``closed_at``,
    ``closed_by``). Редактирование статуса в админке шло бы мимо сервиса:
    замечание закрывалось бы «анонимно» и без строки журнала
    (аудит ``docs/audit/2026-12-15-remarks-stay-with-document.md``, M-1).

    Удаление запрещено (аудит ``docs/audit/2026-12-15-remarks-closure-hardening.md``
    §3.1). Штатное действие «удалить выбранные» вызывает ``QuerySet.delete()``,
    а не ``delete_issue()``: журнал ``IssueClosureLog`` уходил каскадом мимо
    ``IssueClosureLogQuerySet`` (M-3) и мимо запрета M-4 — тот же акт «человек
    стирает след», который M-4 объявляет недопустимым. Образец — ``WaveAdmin``
    и ``IssueClosureLogAdmin``: ``has_delete_permission → False`` (Django сам
    скрывает и карточку удаления, и массовое действие).

    Категория — тоже только чтение (аудит ``docs/audit/2026-12-15-remark-categories.md``,
    I-1). Правка ``category`` прямо в админке шла бы мимо
    ``issues.services.set_issue_category()``: блокирующий флаг не
    пересчитался бы, ``IssueFlagLog`` не появился бы — получилась бы
    категория «формальное» при ``is_blocking=True``. Пересчёт в
    ``save``/сигнале отвергнут: он либо теряет автора и обоснование
    (в админке нечем их взять), либо фальсифицирует журнал, а сигнал
    срабатывал бы и на служебных записях. Поэтому в админке — просмотр,
    смена — штатным путём в интерфейсе замечания (автор или ГИП проекта).
    """

    list_display = (
        'id', 'document', 'status', 'category', 'is_blocking', 'author',
        'created_at',
    )
    list_filter = ('status', 'category', 'is_blocking')
    search_fields = ('description', 'document__code', 'document__name')
    readonly_fields = (
        'status', 'category', 'is_blocking', 'created_at', 'updated_at',
        'closed_at', 'closed_by',
    )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(IssueClosureLog)
class IssueClosureLogAdmin(admin.ModelAdmin):
    """Журнал закрытия замечаний: только чтение — история снятия/аннулирования.

    Записи создаются сервисом ``update_issue_status`` при закрытии замечания
    человеком; смена цикла, возврат в следующий цикл и переприём их не создают
    (решение владельца 22.12.2026).

    Удаление запрещено явно (аудит 2026-12-15, M-2): штатное действие «удалить
    выбранные» вызывает ``QuerySet.delete()``, а не ``delete()`` экземпляра,
    поэтому заглушка модели его не отбивает. Запрет набора запросов —
    ``IssueClosureLogQuerySet`` (M-3).
    """

    list_display = ('issue', 'status', 'previous_status', 'closed_by', 'closed_at')
    list_filter = ('status',)
    search_fields = ('issue__description',)
    readonly_fields = (
        'issue', 'status', 'previous_status', 'closed_by', 'closed_by_name',
        'closed_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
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
