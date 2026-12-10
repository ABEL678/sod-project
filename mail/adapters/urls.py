"""Маршруты почтового контура (префикс /mail/, монтируется в
sod_core/urls.py). Стиль — по образцу storage/adapters/urls.py."""

from django.urls import path

from mail.adapters import views

app_name = 'mail'

urlpatterns = [
    # P-1: реестр «Почта» — список с фильтрами и HTMX-перегрузкой.
    path('', views.MailInboxView.as_view(), name='inbox'),
    # P-5: дашборд почты — три метрики (MAIL_OPERATOR_ROLES, период 7/30 дней).
    path('dashboard/', views.MailDashboardView.as_view(), name='dashboard'),
    # P-2: ручной (аварийный) сбор — оператор почты (Спека P2).
    path('fetch/', views.MailFetchNowView.as_view(), name='fetch_now'),
    # M-4-UI-3: массовые действия над таблицей реестра/очереди — только
    # POST + CSRF, построчная проверка visible_emails, лимит 200 id.
    path('bulk/spam/', views.MailBulkSpamView.as_view(), name='bulk_spam'),
    path(
        'bulk/archive/',
        views.MailBulkArchiveView.as_view(),
        name='bulk_archive',
    ),
    path(
        'bulk/confirm-binding/',
        views.MailBulkConfirmBindingView.as_view(),
        name='bulk_confirm_binding',
    ),
    # P-6a: рабочий почтовый поток — завоз .eml, очередь владельца,
    # досье объекта, «мои задания».
    path('import/', views.MailImportEmlView.as_view(), name='import_eml'),
    path('queue/', views.MailOwnerQueueView.as_view(), name='owner_queue'),
    path('my-tasks/', views.MailMyTasksView.as_view(), name='my_tasks'),
    path(
        'objects/<int:project_id>/dossier/',
        views.MailObjectDossierView.as_view(),
        name='object_dossier',
    ),
    # P-7б: карточка рабочего ящика Mailbox — реквизиты IMAP, статус
    # последнего сбора и синхронная проверка подключения.
    path('mailboxes/', views.MailboxListView.as_view(), name='mailboxes'),
    path(
        'mailboxes/<int:mailbox_id>/',
        views.MailboxCardView.as_view(),
        name='mailbox_card',
    ),
    path(
        'mailboxes/<int:mailbox_id>/check/',
        views.MailboxCheckView.as_view(),
        name='mailbox_check',
    ),
    path(
        '<int:email_id>/confirm-binding/',
        views.MailConfirmBindingView.as_view(),
        name='confirm_binding',
    ),
    path(
        'tasks/<int:task_id>/status/',
        views.MailTaskStatusActionView.as_view(),
        name='task_status',
    ),
    path('<int:email_id>/', views.MailEmailCardView.as_view(), name='email_card'),
    # М-4-UI-2: «Скачать оригинал .eml» — исходное RFC 822 из карточки,
    # права — как у карточки (своя компания), имя файла — нормализованный
    # Reg. №.
    path(
        '<int:email_id>/original/',
        views.MailOriginalEmlView.as_view(),
        name='email_original',
    ),
    # Действия P-1 (реальные, с проверкой прав в сервисах).
    path(
        '<int:email_id>/assign/',
        views.MailAssignActionView.as_view(),
        name='email_assign',
    ),
    path(
        '<int:email_id>/category/',
        views.MailCategoryActionView.as_view(),
        name='email_category',
    ),
    # P-5: поставить письмо в очередь LLM-сортировки (подсказка).
    path(
        '<int:email_id>/classify/',
        views.MailClassifyNowView.as_view(),
        name='email_classify',
    ),
    path(
        '<int:email_id>/spam/',
        views.MailSpamActionView.as_view(),
        name='email_spam',
    ),
    path(
        '<int:email_id>/spam/restore/',
        views.MailSpamRestoreActionView.as_view(),
        name='email_spam_restore',
    ),
    # Действия P-3 — реальные конвертации (Спека P3): формы с
    # предзаполнением, статусы in_task/registered.
    path(
        '<int:email_id>/create-task/',
        views.MailCreateTaskFormView.as_view(),
        name='email_create_task',
    ),
    path(
        '<int:email_id>/register-document/',
        views.MailRegisterDocumentFormView.as_view(),
        name='email_register_document',
    ),
    path(
        '<int:email_id>/forward/',
        views.MailForwardFormView.as_view(),
        name='email_forward',
    ),
    # P-3: ответ «Re: …» из задания, карточка исходящего и отправка.
    path(
        'tasks/<int:task_id>/reply/',
        views.MailTaskReplyActionView.as_view(),
        name='task_reply',
    ),
    path(
        'outgoing/<int:email_id>/',
        views.MailOutgoingCardView.as_view(),
        name='outgoing_card',
    ),
    path(
        'outgoing/<int:email_id>/send/',
        views.MailOutgoingSendActionView.as_view(),
        name='outgoing_send',
    ),
    path(
        'attachments/<int:attachment_id>/download/',
        views.MailAttachmentDownloadView.as_view(),
        name='attachment_download',
    ),
]
