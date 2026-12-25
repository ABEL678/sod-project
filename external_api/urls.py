from django.urls import path

from external_api.views import (
    ApiRfiListView,
    ApiTaskListView,
    IssuePendingView,
    IssueSyncView,
    ProjectAssignmentSyncView,
    ProjectCreateView,
    ProjectSectionsView,
    SectionPresetView,
    SpecificationListView,
    VorCreateView,
)
from external_api.views_k3 import ProjectIncrementsView
from external_api.views_demo_access import DemoAccessView
from external_api.views_k4 import ProjectSpeedView
from external_api.views_k5 import ProjectPresentationsView
from external_api.views_backlog import ProjectBacklogSyncView
from external_api.views_release_stage import ProjectReleaseStageSyncView
from external_api.views_k7 import (
    K7GraphDetailView,
    K7GraphListView,
    K7RunCancelView,
    K7RunDetailView,
    K7RunEventsView,
    K7RunListView,
    K7RunResumeView,
    K7RunTraceView,
    K7TemplateListView,
    K7ValidateView,
)

urlpatterns = [
    path(
        "projects/",
        ProjectCreateView.as_view(),
        name="api_project_create",
    ),
    # К0 спайна (SPINE_CONTRACTS_K1_K5 §3): актуальный состав разделов и
    # дефолтный пресет-образец по паре «стадия + тип объекта».
    path(
        "projects/<str:code>/sections/",
        ProjectSectionsView.as_view(),
        name="api_project_sections",
    ),
    # Задание сверху (С14): входящий поток ГИП → СОД, схема `k6-assignment-v1`,
    # отдельный write-scope `project:assign` (§3.7 контракта ред. 2.5).
    path(
        "projects/<str:code>/assignments/sync/",
        ProjectAssignmentSyncView.as_view(),
        name="api_project_assignment_sync",
    ),
    # Приём этапа выпуска (К2, пакет С4): входящий поток ГИП → СОД, схема
    # `k2-stage-v1`, write-scope `release-stage:sync` (§5 контракта ред. 2.5).
    # Путь не менялся при переименовании схемы `k2-frame-v1` → `k2-stage-v1`
    # (решение В9); `DELETE` не заводится: удаление этапа не поддержано (§5.4).
    path(
        "projects/<str:code>/release-stage/sync/",
        ProjectReleaseStageSyncView.as_view(),
        name="api_project_release_stage_sync",
    ),
    # К1 вниз (Э5): входящий поток ГИП → СОД, схема `k1-backlog-v1`, write-scope
    # `backlog:sync` (§1.1, §13 контракта ред. 2.6). Приём поэлементный: плохой
    # элемент уходит в `rejected[]`, пакет не отбрасывается (§3.5).
    path(
        "projects/<str:code>/backlog/sync/",
        ProjectBacklogSyncView.as_view(),
        name="api_project_backlog_sync",
    ),
    path(
        "section-presets/<str:stage>/<str:object_type>/",
        SectionPresetView.as_view(),
        name="api_section_preset",
    ),
    # К3 спайна (С6 + С13): статусы комплектов, группировка по этапу и отчёт о
    # покрытии разделов. Схема `k3-sets-v1`, обязательный query-параметр
    # `release_stage_external_id` (§4 контракта ред. 2.5). Путь и имя схемы —
    # те, которые уже вызывает ГИП (`PULL_PATHS[K3]`).
    path(
        "projects/<str:code>/increments/",
        ProjectIncrementsView.as_view(),
        name="api_project_increments",
    ),
    path(
        "projects/<str:code>/specifications/",
        SpecificationListView.as_view(),
        name="api_project_specifications",
    ),
    path(
        "projects/<str:code>/vor/",
        VorCreateView.as_view(),
        name="api_project_vor",
    ),
    path(
        "projects/<str:code>/issues/sync/",
        IssueSyncView.as_view(),
        name="api_project_issue_sync",
    ),
    path(
        "projects/<str:code>/issues/pending/",
        IssuePendingView.as_view(),
        name="api_project_issue_pending",
    ),
    path(
        "projects/<str:code>/tasks/",
        ApiTaskListView.as_view(),
        name="api_project_tasks",
    ),
    path(
        "projects/<str:code>/rfis/",
        ApiRfiListView.as_view(),
        name="api_project_rfis",
    ),
    # К4 и К5: с ревизии 2.7 оба маршрута отдают частичный `200` по своим
    # схемам (`k4-speed-v1` — §4.1, `k5-presentations-v1` — §4.2) с
    # обязательным `not_implemented[]`; прежнее требование «501 на весь роут»
    # (С10) снято решением владельца «включить оба сразу» (§4.3).
    path(
        "projects/<str:code>/speed/",
        ProjectSpeedView.as_view(),
        name="api_project_speed",
    ),
    path(
        "projects/<str:code>/presentations/",
        ProjectPresentationsView.as_view(),
        name="api_project_presentations",
    ),
    # К7 «Конструктор агентов» (волна 2.1B, docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md):
    # внешний REST-доступ ГИП-Ассистента к графам, шаблонам, запускам, событиям,
    # трассе, отмене и HITL. Bearer ApiToken + scope agent:*.
    path(
        "agent-builder/graphs/",
        K7GraphListView.as_view(),
        name="api_k7_graphs",
    ),
    path(
        "agent-builder/graphs/<str:graph_id>/",
        K7GraphDetailView.as_view(),
        name="api_k7_graph_detail",
    ),
    path(
        "agent-builder/templates/",
        K7TemplateListView.as_view(),
        name="api_k7_templates",
    ),
    path(
        "agent-builder/validate/",
        K7ValidateView.as_view(),
        name="api_k7_validate",
    ),
    path(
        "agent-builder/runs/",
        K7RunListView.as_view(),
        name="api_k7_runs",
    ),
    path(
        "agent-builder/runs/<str:run_id>/",
        K7RunDetailView.as_view(),
        name="api_k7_run_detail",
    ),
    path(
        "agent-builder/runs/<str:run_id>/events/",
        K7RunEventsView.as_view(),
        name="api_k7_run_events",
    ),
    path(
        "agent-builder/runs/<str:run_id>/trace/",
        K7RunTraceView.as_view(),
        name="api_k7_run_trace",
    ),
    path(
        "agent-builder/runs/<str:run_id>/cancel/",
        K7RunCancelView.as_view(),
        name="api_k7_run_cancel",
    ),
    path(
        "agent-builder/runs/<str:run_id>/resume/",
        K7RunResumeView.as_view(),
        name="api_k7_run_resume",
    ),
    # Автозаведение демо-доступа (внутренний маршрут, не контракт спайна):
    # заголовок `X-Demo-Token` из env `DEMO_ACCESS_TOKEN`, DRF-аутентификация
    # отключена. Создаёт компанию и администратора с demo_expires_at = now+30д.
    path(
        "demo-access/",
        DemoAccessView.as_view(),
        name="api_demo_access",
    ),
]
