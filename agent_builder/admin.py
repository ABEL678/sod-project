"""Админка конструктора ИИ-агентов (волна 2, шаг 2.6).

Запуски, события, трассы, аудит и версии графов — только чтение:
has_add/change/delete_permission=False, все поля readonly. Графы доступны
для правки. Модуль подхватывается autodiscover (django.contrib.admin).
"""

from django.contrib import admin

from agent_builder.models import (
    AgentAuditLog,
    AgentGraph,
    AgentGraphVersion,
    AgentRun,
    AgentRunEvent,
    AgentTraceSpan,
)


class ReadOnlyModelAdmin(admin.ModelAdmin):
    """Только просмотр: add/change/delete запрещены, все поля readonly."""

    actions = None

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AgentGraph)
class AgentGraphAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'name', 'company', 'project', 'position', 'mode', 'created_by',
        'updated_at',
    )
    list_filter = ('mode', 'position')
    search_fields = ('name', 'description', 'position__code', 'position__title')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(AgentGraphVersion)
class AgentGraphVersionAdmin(ReadOnlyModelAdmin):
    list_display = ('id', 'graph', 'version', 'created_by', 'created_at')
    list_filter = ('graph',)
    search_fields = ('graph__name',)
    readonly_fields = tuple(f.name for f in AgentGraphVersion._meta.fields)


@admin.register(AgentRun)
class AgentRunAdmin(ReadOnlyModelAdmin):
    list_display = (
        'id', 'graph_version', 'company', 'status', 'created_at',
        'started_at', 'finished_at',
    )
    list_filter = ('status', 'company')
    search_fields = ('error_code', 'error_message')
    readonly_fields = tuple(f.name for f in AgentRun._meta.fields)


@admin.register(AgentRunEvent)
class AgentRunEventAdmin(ReadOnlyModelAdmin):
    list_display = ('id', 'run', 'seq', 'type', 'created_at')
    list_filter = ('type',)
    search_fields = ('type',)
    readonly_fields = tuple(f.name for f in AgentRunEvent._meta.fields)


@admin.register(AgentTraceSpan)
class AgentTraceSpanAdmin(ReadOnlyModelAdmin):
    list_display = (
        'id', 'run', 'parent', 'node_id', 'kind', 'name', 'status',
        'started_at', 'duration_ms',
    )
    list_filter = ('kind', 'status')
    search_fields = ('name', 'node_id', 'model')
    readonly_fields = tuple(f.name for f in AgentTraceSpan._meta.fields)


@admin.register(AgentAuditLog)
class AgentAuditLogAdmin(ReadOnlyModelAdmin):
    list_display = ('id', 'company', 'run', 'actor', 'action', 'created_at')
    list_filter = ('action', 'company')
    search_fields = ('action',)
    readonly_fields = tuple(f.name for f in AgentAuditLog._meta.fields)
