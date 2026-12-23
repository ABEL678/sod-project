"""Маршруты панели «Институт» (S-17/S-20).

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
    path('findings/', views.finding_list, name='finding_list'),
    path('findings/<int:pk>/', views.finding_detail, name='finding_detail'),
    path(
        'findings/<int:pk>/decision/',
        views.finding_decision, name='finding_decision',
    ),
]
