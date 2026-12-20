"""Админка контура циклов (веха Ф0, пакеты Ф0.1–Ф0.2).

Статус цикла и статус комплекта в админке только для чтения: переходы
выполняются сервисами (модели ``Wave`` и ``Increment`` отклоняют прямую
смену статуса). Создание цикла — сценарий UI (ГИП/админ), не админка;
здесь — просмотр и правка цели и дат без обхода статусной машины.

Удаление закрыто полностью (и штучное, и массовое):

- цикла — физическое снятие с планирования выполняет сервис
  ``remove_planned_cycle`` (проверка статуса + запись в PROGRESS.md);
- комплекта — удаление только сервисом ``delete_draft_increment``
  (только «Черновик»);
- позиции состава — ``remove_item`` (пересобирает пункты готовности
  разделов, которых больше нет в составе);
- пункта гейта — ``set_dod_item`` (снятие пишет ``done_by``/``done_at``);
- пункта шаблона — ``update_dod_template`` (набор пунктов заменяется
  целиком, шаблон без пунктов не собирает гейт).

Шаблоны контроля готовности в админке только читаются: активный шаблон
включается сервисом ``activate_dod_template`` (активный один, включение
снимает признак с прежнего), а пункты пишутся набором через
``create_dod_template``/``update_dod_template``.
"""

from django.contrib import admin

from waves.domain.models import (
    DoDItem,
    DoDTemplate,
    DoDTemplateItem,
    Increment,
    IncrementItem,
    IncrementStatusLog,
    Wave,
    WaveStatusLog,
)


@admin.register(Wave)
class WaveAdmin(admin.ModelAdmin):
    list_display = (
        'project', 'number', 'goal', 'status', 'start_date', 'end_date',
        'created_by', 'created_at',
    )
    list_filter = ('project', 'status')
    search_fields = ('goal', 'project__code')
    readonly_fields = ('status', 'created_by', 'created_at', 'updated_at')
    list_select_related = ('project', 'created_by')

    def has_add_permission(self, request):
        # Цикл создаётся в интерфейсе проекта: номер и статус выдаёт
        # сервис create_wave, ручное добавление обошло бы нумерацию.
        return False

    def has_delete_permission(self, request, obj=None):
        # Снятие с планирования — только сервис remove_planned_cycle:
        # админка удаляет без проверки статуса и без записи в PROGRESS.md.
        # ``has_delete_permission`` отключает и карточку удаления, и
        # массовое действие: Django сам скрывает ``delete_selected`` без
        # права ``delete`` (явный ``get_actions``-pop был бы дублем).
        return False


@admin.register(WaveStatusLog)
class WaveStatusLogAdmin(admin.ModelAdmin):
    list_display = (
        'wave', 'old_status', 'new_status', 'changed_by', 'created_at',
    )
    list_filter = ('new_status',)
    search_fields = ('wave__goal', 'comment')
    list_select_related = ('wave', 'changed_by')
    readonly_fields = (
        'wave', 'old_status', 'new_status', 'changed_by', 'comment',
        'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Журнал статусов append-only: записи пишет только сервис
        # перехода, удаление уничтожило бы аудит цикла.
        return False


# =====================================================================
# Пакет Ф0.2 «Комплект и контроль готовности»
# =====================================================================


@admin.register(Increment)
class IncrementAdmin(admin.ModelAdmin):
    """Комплект: номер, состав и статус выдаёт сервис, админка — чтение."""

    list_display = (
        'number', 'name', 'project', 'wave', 'status', 'created_by',
        'created_at',
    )
    list_filter = ('project', 'status', 'wave')
    search_fields = ('name', 'project__code', 'external_id')
    list_select_related = ('project', 'wave', 'created_by')
    readonly_fields = (
        'project', 'wave', 'number', 'status', 'created_by', 'created_at',
        'updated_at',
    )

    def has_add_permission(self, request):
        # Номер комплекта выдаёт сервис (max+1 под блокировкой проекта),
        # чек-лист гейта снимается с активного шаблона при сборке.
        return False

    def has_delete_permission(self, request, obj=None):
        # Удаление — только delete_draft_increment (статус «Черновик»).
        return False


@admin.register(IncrementItem)
class IncrementItemAdmin(admin.ModelAdmin):
    """Позиция состава: ссылка на версию документа, состав — только сервис."""

    list_display = ('increment', 'document_version', 'comment')
    list_filter = ('increment__project',)
    search_fields = (
        'increment__name', 'document_version__document__code',
    )
    list_select_related = (
        'increment', 'document_version__document',
    )
    readonly_fields = ('increment', 'document_version', 'comment')

    def has_add_permission(self, request):
        # Состав собирается сервисами add_item/create_increment.
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Удаление позиции пересобирает пункты готовности разделов —
        # это делает только сервис remove_item.
        return False


@admin.register(IncrementStatusLog)
class IncrementStatusLogAdmin(admin.ModelAdmin):
    """Журнал статусов комплекта: append-only, пишет только сервис."""

    list_display = (
        'increment', 'old_status', 'new_status', 'changed_by', 'created_at',
    )
    list_filter = ('new_status',)
    search_fields = ('increment__name', 'comment')
    list_select_related = ('increment', 'changed_by')
    readonly_fields = (
        'increment', 'old_status', 'new_status', 'changed_by', 'comment',
        'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DoDTemplate)
class DoDTemplateAdmin(admin.ModelAdmin):
    """Шаблон контроля готовности: включение — только сервис."""

    list_display = (
        'name', 'company', 'scope', 'is_active', 'items_count', 'created_by',
        'created_at',
    )
    list_filter = ('company', 'scope', 'is_active')
    search_fields = ('name',)
    list_select_related = ('created_by', 'company')
    readonly_fields = (
        # М-1 (аудит 2026-12-20): компания-владелец задаётся сервисом
        # create_dod_template (профиль создателя); в админке — только чтение.
        'company', 'is_active', 'created_by', 'created_at', 'updated_at',
    )

    @admin.display(description="Пунктов")
    def items_count(self, obj):
        # Счётчик из аннотации queryset: без N+1 по списку шаблонов.
        return getattr(obj, '_items_count', None) or 0

    def get_queryset(self, request):
        from django.db.models import Count

        return super().get_queryset(request).annotate(
            _items_count=Count('items'),
        )

    def has_add_permission(self, request):
        # Шаблон создаётся страницей «Шаблоны контроля готовности»:
        # админка не умеет писать пункты набором (create_dod_template).
        return False

    def has_delete_permission(self, request, obj=None):
        # Удаление шаблона не предусмотрено сервисами контура: историю
        # гейта держат DoDItem (снимок), но и шаблон — источник подписи.
        return False


@admin.register(DoDTemplateItem)
class DoDTemplateItemAdmin(admin.ModelAdmin):
    """Пункт шаблона: набор пунктов пишется сервисом целиком."""

    list_display = ('template', 'order', 'label', 'kind', 'section',
                    'is_required')
    list_filter = ('kind', 'is_required')
    search_fields = ('label', 'template__name')
    list_select_related = ('template', 'section')
    readonly_fields = (
        'template', 'label', 'kind', 'section', 'order', 'is_required',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Набор пунктов заменяется целиком в update_dod_template.
        return False


@admin.register(DoDItem)
class DoDItemAdmin(admin.ModelAdmin):
    """Пункт гейта комплекта: закрывается только сервисом set_dod_item."""

    list_display = (
        'increment', 'order', 'label', 'kind', 'section', 'is_required',
        'is_done', 'done_by', 'done_at',
    )
    list_filter = ('kind', 'is_done', 'is_required')
    search_fields = ('label', 'increment__name')
    list_select_related = ('increment', 'section', 'done_by')
    readonly_fields = (
        'increment', 'label', 'kind', 'section', 'order', 'is_required',
        'is_done', 'done_by', 'done_at', 'comment',
    )

    def has_add_permission(self, request):
        # Пункт — снимок шаблона при сборке комплекта.
        return False

    def has_change_permission(self, request, obj=None):
        # Закрытие пункта пишет done_by/done_at/comment и проверяет роль
        # по виду пункта (can_close_dod_item) — только сервис.
        return False

    def has_delete_permission(self, request, obj=None):
        return False
