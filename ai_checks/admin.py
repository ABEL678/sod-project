"""Админка ИИ-контура (Этап 19).

Доступна только при AI_CHECKS_ENABLED=True (ARCHITECTURE.md 8.1):
флаг включает UI контура, миграции применяются независимо.
"""

from django.conf import settings
from django.contrib import admin, messages

from ai_checks.domain.models import (
    CompanyAISettings,
    InternalChunk,
    InternalDocument,
)
from ai_checks.domain.services import index_document


if settings.AI_CHECKS_ENABLED:

    @admin.register(InternalDocument)
    class InternalDocumentAdmin(admin.ModelAdmin):
        list_display = (
            'title', 'tenant_scope', 'doc_type', 'source_document',
            'is_active', 'indexed_at',
        )
        list_filter = ('tenant_scope', 'doc_type', 'is_active')
        search_fields = ('title', 'source_document__code', 'source_document__name')
        autocomplete_fields = ()
        readonly_fields = ('embedding_model', 'indexed_at', 'created_at', 'updated_at')
        actions = ['index_selected']

        @admin.action(description='Проиндексировать выбранные')
        def index_selected(self, request, queryset):
            indexed = 0
            for internal_doc in queryset:
                version = internal_doc.source_document.current_version
                if version is None or not version.file:
                    self.message_user(
                        request,
                        f'«{internal_doc.title}»: у исходного документа нет '
                        'текущей версии с файлом.',
                        level=messages.ERROR,
                    )
                    continue
                try:
                    count = index_document(internal_doc, version.file.path)
                except (OSError, RuntimeError, ValueError) as exc:
                    # RuntimeError — битый PDF (PdfiumError из ai_checks.pdfium_tools
                    # наследует RuntimeError).
                    self.message_user(
                        request,
                        f'«{internal_doc.title}»: ошибка индексации — {exc}',
                        level=messages.ERROR,
                    )
                    continue
                indexed += 1
                self.message_user(
                    request,
                    f'«{internal_doc.title}»: создано фрагментов — {count}.',
                    level=messages.SUCCESS,
                )
            if not indexed and queryset.exists():
                self.message_user(
                    request, 'Ни один документ не проиндексирован.',
                    level=messages.WARNING,
                )

    @admin.register(InternalChunk)
    class InternalChunkAdmin(admin.ModelAdmin):
        list_display = ('document', 'seq', 'page_from', 'page_to')
        list_filter = ('document',)
        readonly_fields = ('document', 'seq', 'text', 'page_from', 'page_to')

    @admin.register(CompanyAISettings)
    class CompanyAISettingsAdmin(admin.ModelAdmin):
        """Настройки ИИ компании: ключи в админке не показываются.

        Поля ключей исключены из формы целиком (образец — ``mail.admin``:
        секрет ящика там write-only): в T2 сервиса шифрования ещё нет, а
        ``CompanyAISettings.save()`` отклоняет не-Fernet значение, поэтому
        ввод ключа из админки дал бы либо ошибку, либо открытый текст.
        Ввод ключей — через страницу «ИИ компании» (T7), где значение
        шифруется сервисом; здесь видно только «ключ задан/не задан».

        Базовые URL (``llm_base_url``/``embedding_base_url``) тоже read-only
        (правка по аудиту P1, M-1): произвольный URL — риск SSRF, а ввод
        должен идти через форму T7, где действует ``net_guard`` (синтаксис,
        https, allowlist) и серверные права. Здесь видно сохранённое
        значение, но менять его из админки нельзя.
        """

        list_display = (
            'company', 'llm_use_system', 'llm_provider', 'llm_key_set',
            'embedding_use_system', 'embedding_provider',
            'embedding_key_set', 'updated_at',
        )
        list_filter = (
            'llm_use_system', 'llm_provider',
            'embedding_use_system', 'embedding_provider',
        )
        search_fields = ('company__name',)
        readonly_fields = (
            'llm_key_set', 'embedding_key_set', 'created_at', 'updated_at',
            'llm_base_url', 'embedding_base_url',
        )
        # Токены ключей не выводятся и не редактируются в админке.
        exclude = ('llm_api_key_encrypted', 'embedding_api_key_encrypted')
        fieldsets = (
            (
                'Компания',
                {'fields': ('company', 'updated_by')},
            ),
            (
                'LLM',
                {
                    'fields': (
                        'llm_use_system', 'llm_provider', 'llm_model',
                        'llm_base_url',
                    ),
                },
            ),
            (
                'Эмбеддинги',
                {
                    'fields': (
                        'embedding_use_system', 'embedding_provider',
                        'embedding_model', 'embedding_base_url',
                    ),
                },
            ),
            (
                'Ключи и аудит',
                {
                    'fields': (
                        'llm_key_set', 'embedding_key_set',
                        'created_at', 'updated_at',
                    ),
                },
            ),
        )
