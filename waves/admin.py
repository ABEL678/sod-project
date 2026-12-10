"""Админка контура циклов (веха Ф0, пакет Ф0.1).

Статус цикла в админке только для чтения: переходы выполняются
сервисами (модель отклоняет прямую смену статуса). Создание цикла —
сценарий UI (ГИП/админ), не админка; здесь — просмотр и правка цели и
дат без обхода статусной машины.

Удаление цикла в админке запрещено полностью (и штучное, и массовое):
физическое снятие с планирования — единственный путь
``remove_planned_cycle``, который проверяет статус «Планируется» и
возвращает данные для записи в PROGRESS.md (спека 4.0, §2.1).
"""

from django.contrib import admin
from django.contrib.admin.options import ActionLocation

from waves.domain.models import Wave, WaveStatusLog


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
        # массовое действие delete_selected (Django скрывает действия
        # без права 'delete').
        return False

    def get_actions(self, request, action_location=ActionLocation.CHANGE_LIST):
        # Явный второй слой: даже если массовое удаление появится из
        # стороннего источника действий, у цикла его не будет.
        actions = super().get_actions(
            request, action_location=action_location,
        )
        actions.pop('delete_selected', None)
        return actions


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
