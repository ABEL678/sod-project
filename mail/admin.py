"""Админка почтового контура К10 (волна P).

Регистрируются ВСЕ модели mail (ARCHITECTURE.md §10.2):

- EmailAccount, IncomingEmail, EmailAttachment, OutgoingEmail,
  EmailTaskLink, EmailDocumentLink, EmailNumberRegistry;
- EmailCategory — справочник категорий сортировки P5 (ТЗ 5.2/8.3:
  правка администратором без релиза; аудит п. 5).

Секрет ящика (EmailAccount.secret) в админке недоступен на чтение:
модельное поле исключено из формы, вместо него — write-only поле
``secret_raw`` (PasswordInput без вывода значения). Открытый пароль
попадает в ``EmailAccount.save()``, который шифрует его Fernet-токеном
(mail/domain/crypto.py, ключ MAIL_SECRET_KEY); в БД и в HTML админки
токен не показывается. Пустое поле при редактировании означает
«не менять секрет».

Служебные watermark-поля сборщика (last_uid, uidvalidity, last_fetch_at,
last_error, failure_count, alert_sent_at) — только чтение (аудит п. 3–4
списка кодера): их пишет сборщик, ручная правка сбивает продолжение
с UID и счётчики останова.
"""

from django import forms
from django.contrib import admin, messages

from mail.domain.models import (
    EmailAccount,
    EmailAttachment,
    EmailCategory,
    EmailDocumentLink,
    EmailNumberRegistry,
    EmailTaskLink,
    IncomingEmail,
    Mailbox,
    MailTask,
    OutgoingEmail,
)

# Служебные поля сбора — только чтение в админке (часть Е.1).
EMAIL_ACCOUNT_READONLY_FIELDS = (
    'last_uid',
    'uidvalidity',
    'last_fetch_at',
    'last_error',
    'failure_count',
    'alert_sent_at',
)


class EmailAccountAdminForm(forms.ModelForm):
    """Форма ящика: пароль — только запись, без вывода текущего значения."""

    secret_raw = forms.CharField(
        label='Пароль / секрет',
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={'autocomplete': 'new-password'},
        ),
        help_text=(
            'Только для записи. Хранится Fernet-токеном (MAIL_SECRET_KEY); '
            'пусто — секрет не меняется.'
        ),
    )

    class Meta:
        model = EmailAccount
        # Модельное поле secret исключено: значение токена не выводится.
        # Watermark/счётчики сбора — readonly_fields админки (часть Е.1).
        exclude = ('secret',)
        fields = (
            'company',
            'name',
            'protocol',
            'host',
            'port',
            'smtp_host',
            'smtp_port',
            'login',
            'folder_filters',
            'active',
            'poll_interval',
        )

    def clean_folder_filters(self):
        """P-2-fix-2 (F-7): не более одной папки на ящик.

        Legacy-сборщик P-2 хранит ОДИН watermark ``last_uid``/``uidvalidity``
        на ящик, а UIDVALIDITY у IMAP — на папку: при двух и более папках
        пары не сходятся, и часть писем не собирается. Per-folder
        watermark не реализуется (решение этапа); ограничение — одна
        папка, пустой список означает INBOX по умолчанию.
        """
        value = self.cleaned_data.get('folder_filters')
        if value in (None, ''):
            return []
        if not isinstance(value, (list, tuple)):
            raise forms.ValidationError(
                'Правила папок должны быть списком имён папок (JSON-массив), '
                'например ["INBOX"].',
            )
        folders = [str(item).strip() for item in value if str(item).strip()]
        if len(folders) > 1:
            raise forms.ValidationError(
                'P-2 поддерживает не более одной папки: watermark '
                'last_uid/uidvalidity у ящика один, а UIDVALIDITY у IMAP — '
                'на папку. Укажите одну папку (например, INBOX) или пустой '
                'список.',
            )
        return folders


@admin.register(EmailAccount)
class EmailAccountAdmin(admin.ModelAdmin):
    """Ящики: человекочитаемый список, поиск по логину/хосту, секрет скрыт."""

    form = EmailAccountAdminForm
    list_display = ('name', 'login', 'host', 'port', 'active', 'company')
    list_filter = ('active', 'protocol', 'company')
    search_fields = ('name', 'login', 'host')
    ordering = ('company__name', 'name')
    # Часть Е.1: watermark и счётчики останова пишет только сборщик.
    readonly_fields = EMAIL_ACCOUNT_READONLY_FIELDS
    fieldsets = (
        (
            'Ящик',
            {'fields': ('company', 'name', 'active', 'protocol', 'login')},
        ),
        (
            'Подключение',
            {
                'fields': (
                    'host', 'port', 'smtp_host', 'smtp_port',
                    'secret_raw', 'folder_filters', 'poll_interval',
                ),
            },
        ),
        (
            'Состояние сбора',
            {
                'classes': ('collapse',),
                'fields': EMAIL_ACCOUNT_READONLY_FIELDS,
            },
        ),
    )

    def save_model(self, request, obj, form, change):
        """Записанный пароль уходит в save() — там шифруется Fernet.

        Часть Е.2: активный ящик без секрета — не блокирующее
        предупреждение администратору (fail-closed при сборе уже
        гарантирует безопасность: без ключа/секрета сбор не стартует,
        ошибка уходит в last_error и алерт-канал).
        """
        raw_secret = form.cleaned_data.get('secret_raw') or ''
        if raw_secret:
            obj.secret = raw_secret
        super().save_model(request, obj, form, change)
        if obj.active and not obj.secret:
            self.message_user(
                request,
                f'Ящик «{obj.name}» активен, но секрет не задан: сбор '
                'завершится ошибкой (fail-closed), пока пароль не указан.',
                level=messages.WARNING,
            )


@admin.register(EmailCategory)
class EmailCategoryAdmin(admin.ModelAdmin):
    """Справочник категорий P5: правка администратором без релиза.

    Удаление категории, используемой письмами, запрещено (часть А.1):
    иначе письма остались бы с «висячим» кодом. Вместо удаления —
    отключение (is_active=False): категория пропадает из выбора, старые
    письма сохраняют код.
    """

    list_display = ('code', 'title', 'notify_route', 'sort_order', 'is_active')
    list_editable = ('title', 'notify_route', 'sort_order', 'is_active')
    list_filter = ('is_active', 'notify_route')
    search_fields = ('code', 'title', 'description')
    ordering = ('sort_order', 'code')

    def get_readonly_fields(self, request, obj=None):
        # Код — технический ключ ссылки IncomingEmail.category: после
        # создания не меняется, чтобы не оставить письма с чужим кодом.
        if obj is not None:
            return ('code',)
        return ()

    def delete_model(self, request, obj):
        if IncomingEmail.objects.filter(category=obj.code).exists():
            self.message_user(
                request,
                f'Категория «{obj.code}» используется письмами — удаление '
                'запрещено. Отключите её (снимите «Активна»).',
                level=messages.ERROR,
            )
            return
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        used_codes = set(
            IncomingEmail.objects.filter(
                category__in=queryset.values_list('code', flat=True),
            ).values_list('category', flat=True),
        )
        if used_codes:
            self.message_user(
                request,
                'Не удалены категории, используемые письмами: '
                f'{", ".join(sorted(used_codes))}. Отключите их вместо удаления.',
                level=messages.ERROR,
            )
        super().delete_queryset(request, queryset.exclude(code__in=used_codes))


@admin.register(IncomingEmail)
class IncomingEmailAdmin(admin.ModelAdmin):
    list_display = (
        'registered_no', 'subject', 'sender_email', 'status', 'received_at',
    )
    list_filter = ('company', 'status', 'urgency')
    search_fields = ('registered_no', 'subject', 'sender_email', 'message_id')
    ordering = ('-received_at', '-pk')


@admin.register(EmailAttachment)
class EmailAttachmentAdmin(admin.ModelAdmin):
    list_display = ('filename', 'incoming_email', 'size', 'ocr_status', 'created_at')
    list_filter = ('ocr_status',)
    search_fields = ('filename', 'sha256')


@admin.register(OutgoingEmail)
class OutgoingEmailAdmin(admin.ModelAdmin):
    list_display = ('registered_no', 'subject', 'status', 'sent_at', 'created_at')
    list_filter = ('company', 'status')
    search_fields = ('registered_no', 'subject')
    ordering = ('-created_at',)


@admin.register(EmailTaskLink)
class EmailTaskLinkAdmin(admin.ModelAdmin):
    list_display = ('incoming_email', 'task', 'created_by', 'created_at')
    search_fields = (
        'incoming_email__registered_no', 'incoming_email__subject', 'task__title',
    )


@admin.register(EmailDocumentLink)
class EmailDocumentLinkAdmin(admin.ModelAdmin):
    list_display = ('incoming_email', 'document', 'created_at')
    search_fields = (
        'incoming_email__registered_no', 'document__code', 'document__name',
    )


@admin.register(EmailNumberRegistry)
class EmailNumberRegistryAdmin(admin.ModelAdmin):
    list_display = ('company', 'last_incoming', 'last_outgoing', 'updated_at')
    search_fields = ('company__name',)


MAILBOX_READONLY_FIELDS = (
    'last_seen_uid',
    'uidvalidity',
    'last_fetch_at',
    'last_fetch_created',
    'last_error',
    'failure_count',
)


class MailboxAdminForm(forms.ModelForm):
    """Форма ящика сотрудника: секрет — только запись, без вывода значения.

    P-7б: тот же контракт, что у EmailAccountAdminForm — открытый пароль
    попадает в Mailbox.save() и шифруется Fernet-токеном
    (MAIL_SECRET_KEY); в БД и в HTML админки токен не показывается.
    """

    secret_raw = forms.CharField(
        label='Пароль / секрет (IMAP)',
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={'autocomplete': 'new-password'},
        ),
        help_text=(
            'Только для записи. Хранится Fernet-токеном (MAIL_SECRET_KEY); '
            'пусто — секрет не меняется.'
        ),
    )

    class Meta:
        model = Mailbox
        exclude = ('secret',)
        fields = (
            'company',
            'user',
            'email',
            'display_name',
            'status',
            'host',
            'port',
            'encryption',
            'login',
            'poll_interval',
        )


@admin.register(Mailbox)
class MailboxAdmin(admin.ModelAdmin):
    """Рабочие ящики сотрудников (P-7а/б): подключение, секрет скрыт."""

    form = MailboxAdminForm
    list_display = (
        'email', 'user', 'status', 'host', 'last_fetch_at', 'company',
    )
    list_filter = ('status', 'company')
    search_fields = ('email', 'display_name', 'login', 'user__username')
    ordering = ('company__name', 'email')
    # Watermark и счётчики сбора пишет только поллер.
    readonly_fields = MAILBOX_READONLY_FIELDS
    fieldsets = (
        (
            'Ящик',
            {'fields': ('company', 'user', 'email', 'display_name', 'status')},
        ),
        (
            'IMAP-подключение',
            {
                'fields': (
                    'host', 'port', 'encryption', 'login', 'secret_raw',
                    'poll_interval',
                ),
            },
        ),
        (
            'Состояние сбора',
            {
                'classes': ('collapse',),
                'fields': MAILBOX_READONLY_FIELDS,
            },
        ),
    )

    def save_model(self, request, obj, form, change):
        """Записанный пароль уходит в save() — там шифруется Fernet."""
        raw_secret = form.cleaned_data.get('secret_raw') or ''
        if raw_secret:
            obj.secret = raw_secret
        super().save_model(request, obj, form, change)


@admin.register(MailTask)
class MailTaskAdmin(admin.ModelAdmin):
    """Задания почтового потока (P-6a): объект, ответственный, срок."""

    list_display = (
        'title', 'object', 'assignee', 'due_date', 'status', 'created_at',
    )
    list_filter = ('status', 'company')
    search_fields = ('title', 'object__code', 'object__name')
    raw_id_fields = ('email', 'object', 'assignee')
    ordering = ('-created_at',)
