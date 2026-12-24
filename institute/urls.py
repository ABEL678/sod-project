"""Маршруты панели «Институт» (S-17/S-20) и экспорта ведомости (S-34).

Все вьюхи закрыты гейтом ``AI_CHECKS_ENABLED`` (404 при False) и RBAC/Company
(``institute.domain.access``). Префикс ``/institute/`` подключается в
``sod_core/urls.py``.
"""

from django.urls import path

from institute import views

app_name = 'institute'

urlpatterns = [
    path('reviews/', views.review_list, name='review_list'),
    path('reviews/<int:pk>/', views.review_detail, name='review_detail'),
    path(
        'reviews/<int:pk>/report/<str:fmt>/',
        views.report_download, {'scope': 'task'}, name='review_report',
    ),
    path(
        'documents/<int:pk>/report/<str:fmt>/',
        views.report_download, {'scope': 'document'}, name='document_report',
    ),
    path(
        'projects/<int:pk>/report/<str:fmt>/',
        views.report_download, {'scope': 'project'}, name='project_report',
    ),
    path('findings/', views.finding_list, name='finding_list'),
    path('findings/<int:pk>/', views.finding_detail, name='finding_detail'),
    path(
        'findings/<int:pk>/decision/',
        views.finding_decision, name='finding_decision',
    ),
    path('coverage/', views.coverage_list, name='coverage_list'),
    path('coverage/<int:pk>/', views.coverage_detail, name='coverage_detail'),
    path(
        'coverage/items/<int:pk>/assign/',
        views.coverage_item_assign, name='coverage_item_assign',
    ),
    path(
        'coverage/items/<int:pk>/human-only/',
        views.coverage_item_human_only, name='coverage_item_human_only',
    ),
    path(
        'coverage/items/<int:pk>/reopen/',
        views.coverage_item_reopen, name='coverage_item_reopen',
    ),
    path(
        'coverage/items/<int:pk>/archive/',
        views.coverage_item_archive, name='coverage_item_archive',
    ),
]
