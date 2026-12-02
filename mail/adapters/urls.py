"""Маршруты почтового контура (префикс /mail/, монтируется в
sod_core/urls.py). Стиль — по образцу storage/adapters/urls.py."""

from django.urls import path

from mail.adapters import views

app_name = 'mail'

urlpatterns = [
    # P-1: реестр «Почта» — список с фильтрами и HTMX-перегрузкой.
    path('', views.MailInboxView.as_view(), name='inbox'),
    path('<int:email_id>/', views.MailEmailCardView.as_view(), name='email_card'),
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
    # Действия P-3 — вьюхи-заглушки (501), панель и маршруты есть.
    path(
        '<int:email_id>/create-task/',
        views.MailCreateTaskStubView.as_view(),
        name='email_create_task',
    ),
    path(
        '<int:email_id>/register-document/',
        views.MailRegisterDocumentStubView.as_view(),
        name='email_register_document',
    ),
    path(
        '<int:email_id>/forward/',
        views.MailForwardStubView.as_view(),
        name='email_forward',
    ),
    path(
        'attachments/<int:attachment_id>/download/',
        views.MailAttachmentDownloadView.as_view(),
        name='attachment_download',
    ),
]
