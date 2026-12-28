"""Маршруты панели «Институт» (S-17/S-20) и экспорта ведомости (S-34).

Все вьюхи закрыты гейтом ``AI_CHECKS_ENABLED`` (404 при False) и RBAC/Company
(``institute.domain.access``). Префикс ``/institute/`` подключается в
``sod_core/urls.py``.
"""

from django.urls import path

from institute import views, views_agents, views_grants, views_observability

app_name = 'institute'

urlpatterns = [
    # Волна 2: каталог «Агенты института» — витрина 28 должностей и карточка.
    path('agents/', views_agents.agent_catalog_list, name='agent_catalog'),
    path(
        'agents/<str:code>/', views_agents.agent_catalog_detail,
        name='agent_detail',
    ),
    # Волна 3: форма запуска агента должности (границы волны 1–2 не меняются).
    path(
        'agents/<str:code>/run/', views_agents.agent_position_launch,
        name='agent_launch',
    ),
    # agent-config-contract: профиль агента должности (JSON GET/PATCH).
    path(
        'agents/<str:code>/profile/', views_agents.agent_profile_view,
        name='agent_profile',
    ),
    # Волна 5: выдачи и аттестация навыков — нативный интерфейс института
    # (вместо Django-админки). Просмотр — как у панелей института, действия —
    # staff + право управления аттестацией (POST+CSRF, доменные сервисы).
    path('grants/', views_grants.skill_grant_list, name='skill_grant_list'),
    path('grants/issue/', views_grants.grant_issue, name='grant_issue'),
    path(
        'grants/<int:pk>/attest/', views_grants.grant_attest,
        name='grant_attest',
    ),
    path(
        'grants/<int:pk>/suspend/', views_grants.grant_suspend,
        name='grant_suspend',
    ),
    path(
        'grants/<int:pk>/revoke/', views_grants.grant_revoke,
        name='grant_revoke',
    ),
    path('skills/', views_grants.skill_list, name='skill_list'),
    # Карточка навыка (read-only): исследовательская карточка v2 + версии и
    # выдачи из реестра; код в пути (напр. ПЖ-RD-development).
    path(
        'skills/<str:code>/', views_grants.skill_detail,
        name='skill_detail',
    ),
    path(
        'skills/<int:pk>/approve/', views_grants.skill_approve,
        name='skill_approve',
    ),
    path(
        'observability/', views_observability.observability_dashboard,
        name='observability_dashboard',
    ),
    path(
        'observability/traces/', views_observability.observability_traces,
        name='observability_traces',
    ),
    path(
        'observability/runs/<int:pk>/',
        views_observability.observability_run_detail,
        name='observability_run_detail',
    ),
    # Волна 4: покрытие навыков (4.3) и запуски агентов должностей (4.4).
    path(
        'observability/skill-coverage/',
        views_observability.skill_coverage_panel,
        name='skill_coverage',
    ),
    path(
        'observability/position-runs/',
        views_observability.position_runs_panel,
        name='position_runs',
    ),
    path(
        'observability/position-runs/export.csv',
        views_observability.position_runs_export,
        name='position_runs_export',
    ),
    path(
        'observability/position-runs/<int:pk>/',
        views_observability.position_run_detail,
        name='position_run_detail',
    ),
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
