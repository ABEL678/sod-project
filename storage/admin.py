"""Админка storage: регистрация моделей и защита каскадного удаления.

Проект и компания удаляются каскадом, в который попадают циклы работ
(``Wave.project`` — CASCADE). Если в проекте есть цикл вне статуса
«Планируется», сигнал ``pre_delete`` контура циклов
(``waves.domain.models._block_non_planned_wave_delete``) отклоняет
удаление ``ValidationError``. Django эту ошибку в админке **не ловит**
(``ModelAdmin.delete_view``/``delete_queryset`` вызывают удаление без
обработки), поэтому её перехват — здесь: пользователь видит объяснение,
а не HTTP 500 с трейсбеком (правка по повторному аудиту Ф0.1).
"""

from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseRedirect
from django.urls import reverse

from waves.domain.models import Wave, WaveStatusLog

from .domain.services.section_lifecycle import (
    SECTION_ARCHIVED,
    mark_section_archived,
    remove_section,
)
from .domain.models import (
    ChangeSetEntry,
    ChangePermissionOriginal,
    ChangePermissionOriginalRegistry,
    Company, Customer, Project, Section, Document, DocumentVersion, UserProfile, ProjectMembership,
    SectionAssignment,
    DocumentView, Specification, VorItem,
    DesignTask, DesignTaskStatusLog, DesignTaskAttachment, TaskTemplate,
    DesignTaskChecklistItem,
    # Ф2.1 (R20): листы документа как сущность.
    DocumentSheet, VersionSheetChange,
)

# Отказ при каскадном удалении: пользователь видит текст, а не 500.
CASCADE_DELETE_BLOCKED = (
    'Удаление отменено: в проекте есть циклы вне статуса «Планируется». '
    'Сначала завершите их или снимите с планирования — '
    'проект удаляется каскадом только с плановыми циклами.'
)

# В админке цикла удаление выключено по политике (снятие — только
# сервисом remove_planned_cycle, журнал append-only). Django из-за этого
# считает, что пользователь «не имеет прав» удалить цикл каскадом, и
# `perms_needed` блокировал бы удаление любого проекта с циклами — в том
# числе законный каскад, где все циклы «Планируется». Каскад закрыт своей
# проверкой (`_blocking_waves`) и сигналом `pre_delete`, поэтому эти две
# записи из `perms_needed` убираются.
CASCADE_PERM_LABELS = frozenset({
    Wave._meta.verbose_name,
    WaveStatusLog._meta.verbose_name,
})


def _non_planned_waves(lookup: str, ids: list[int]) -> list[Wave]:
    """Циклы, которые блокируют каскадное удаление проекта/компании."""
    return list(
        Wave.objects.filter(**{lookup: ids})
        .exclude(status=Wave.Status.PLANNED)
        .select_related('project')
    )


class WaveCascadeGuardMixin(admin.ModelAdmin):
    """Не даёт удалить проект/компанию с «живым» циклом без объяснения.

    Два уровня, оба проверяемых тестами:

    1. ``get_deleted_objects`` — штатная точка Django: непустой
       ``protected`` показывает страницу отказа и **не выполняет**
       POST-удаление (``delete_view``, ``delete_selected``). Работает и
       для штучного, и для массового удаления, в том числе при
       открытии страницы подтверждения. Плюс снимается ложный
       ``perms_needed`` по циклу (см. ``CASCADE_PERM_LABELS``), иначе
       законный каскад с плановыми циклами был бы запрещён.
    2. ``delete_model``/``delete_queryset`` — страховка от гонки
       (статус цикла изменился между страницей и подтверждением):
       доменное исключение перехватывается и показывается сообщением.
       Удаление обёрнуто в ``atomic()`` (savepoint), иначе отказ
       сигнала помечает текущую транзакцию на откат.
    """

    #: ORM-путь от модели админки к ``Wave`` (каскад), например
    #: ``project_id__in`` или ``project__company_id__in``.
    cascade_wave_lookup = ''

    def _blocking_waves(self, objs) -> list[Wave]:
        ids = [obj.pk for obj in objs]
        if not ids or not self.cascade_wave_lookup:
            return []
        return _non_planned_waves(self.cascade_wave_lookup, ids)

    def get_deleted_objects(self, objs, request):
        deleted_objects, model_count, perms_needed, protected = (
            super().get_deleted_objects(objs, request)
        )
        perms_needed = {
            label for label in perms_needed
            if label not in CASCADE_PERM_LABELS
        }
        if not protected:
            waves = self._blocking_waves(objs)
            if waves:
                listed = '; '.join(str(wave) for wave in waves)
                protected = [
                    f'Циклы вне статуса «Планируется»: {listed}. '
                    'Проект (компания) удаляется каскадом только с '
                    'плановыми циклами — сначала завершите их или снимите '
                    'с планирования.',
                ]
        return deleted_objects, model_count, perms_needed, protected

    def delete_model(self, request, obj):
        try:
            with transaction.atomic():
                super().delete_model(request, obj)
        except ValidationError:
            request.wave_cascade_blocked = True
            self.message_user(request, CASCADE_DELETE_BLOCKED, messages.ERROR)

    def delete_queryset(self, request, queryset):
        try:
            with transaction.atomic():
                super().delete_queryset(request, queryset)
        except ValidationError:
            self.message_user(request, CASCADE_DELETE_BLOCKED, messages.ERROR)

    def response_delete(self, request, obj_display, obj_id):
        # После отказа никакого «удалено успешно»: delete_view всё равно
        # вызвал бы response_delete, а объект остался на месте.
        if getattr(request, 'wave_cascade_blocked', False):
            opts = self.opts
            return HttpResponseRedirect(
                reverse(
                    f'{self.admin_site.name}:{opts.app_label}_{opts.model_name}_changelist'
                )
            )
        return super().response_delete(request, obj_display, obj_id)


@admin.register(Company)
class CompanyAdmin(WaveCascadeGuardMixin):
    list_display = ('name', 'created_at')
    search_fields = ('name',)
    exclude = ('created_at',)
    # Компания → проекты → циклы.
    cascade_wave_lookup = 'project__company_id__in'


@admin.register(Project)
class ProjectAdmin(WaveCascadeGuardMixin):
    list_display = ('code', 'name', 'company', 'customer', 'status', 'gip')
    list_filter = ('company', 'status')
    search_fields = ('code', 'name')
    cascade_wave_lookup = 'project_id__in'


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ('name', 'company')
    list_filter = ('company',)
    search_fields = ('name',)


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    """Раздел проекта: удаление из админки идёт по правилу §3.5.

    Контракт спайна (`docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5, §3.5):
    физическое удаление раздела запрещено при наличии документов и
    назначений — такое «удаление» переводит раздел в ``state='archived'``.
    Раздел без фактов по-прежнему удаляется физически (законное удаление).
    """

    list_display = ('code', 'name', 'project', 'order', 'state', 'origin')
    list_filter = ('project', 'state', 'origin')
    search_fields = ('code', 'name')
    actions = ('archive_sections',)

    def _remove_with_contract(self, request, sections):
        archived, removed = [], []
        for section in sections:
            if remove_section(section) == SECTION_ARCHIVED:
                archived.append(section.code)
            else:
                removed.append(section.code)
        if archived:
            # Админка не должна сообщать о «deleted successfully» после
            # архивации строки (MINOR-4): флаг гасит стандартное сообщение
            # ModelAdmin.response_delete, своё сообщение выдаётся здесь.
            request.section_archived_delete = True
            self.message_user(
                request,
                'Переведены в архив (есть документы или назначения): '
                + ', '.join(archived),
                level=messages.WARNING,
            )
        if removed:
            self.message_user(
                request,
                'Удалены физически: ' + ', '.join(removed),
                level=messages.INFO,
            )

    def delete_model(self, request, obj):
        self._remove_with_contract(request, [obj])

    def delete_queryset(self, request, queryset):
        self._remove_with_contract(request, list(queryset))

    def response_delete(self, request, obj_display, obj_id):
        """Гасит «было удалено успешно», если строка ушла в архив (§3.5).

        MINOR-4 аудита: раздел с документами/назначениями не удаляется —
        пользователь не должен считать документы уничтоженными.
        """
        if getattr(request, 'section_archived_delete', False):
            opts = self.opts
            return HttpResponseRedirect(
                reverse(
                    f'{self.admin_site.name}:{opts.app_label}_{opts.model_name}_changelist'
                )
            )
        return super().response_delete(request, obj_display, obj_id)

    @admin.action(description='Архивировать выбранные разделы')
    def archive_sections(self, request, queryset):
        count = 0
        for section in queryset:
            if section.state != Section.STATE_ARCHIVED:
                mark_section_archived(section)
                count += 1
        self.message_user(request, f'В архив переведено разделов: {count}.')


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


@admin.register(DocumentSheet)
class DocumentSheetAdmin(admin.ModelAdmin):
    """Реестр листов документа (Ф2.1, R20) — чтение; правка на странице реестра."""

    list_display = ('document', 'number', 'title', 'updated_at')
    list_filter = ('document__project',)
    search_fields = ('document__code', 'title')
    list_select_related = ('document',)
    ordering = ('document__code', 'number')
    readonly_fields = (
        'document', 'number', 'title', 'created_at', 'updated_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Удаление в админке обходило бы единственного писателя: у листа —
        # ``delete_sheet()`` (лист истории формы 10), у строки раскладки —
        # ``set_version_sheet_changes()`` (единственный источник граф 1–4).
        # Аудит R20, M-2 — та же защита, что у журнала ``ChangeSetEntry``.
        return False


@admin.register(VersionSheetChange)
class VersionSheetChangeAdmin(admin.ModelAdmin):
    """Изменения листов по версиям (Ф2.1, R20) — чтение.

    Писатель один — сервис ``set_version_sheet_changes`` / вьюха реестра
    листов; в админке только просмотр, как у журнала ``ChangeSetEntry``.
    """

    list_display = ('version', 'sheet', 'kind', 'created_at')
    list_filter = ('kind', 'version__document__project')
    search_fields = ('version__document__code',)
    list_select_related = ('version', 'sheet')
    readonly_fields = ('version', 'sheet', 'kind', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # См. ``DocumentSheetAdmin``: удаление строки раскладки молча стирало
        # бы историю формы 10 (аудит R20, M-2).
        return False
