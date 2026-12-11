from django.urls import path

from external_api.views import (
    ApiRfiListView,
    ApiTaskListView,
    IssuePendingView,
    IssueSyncView,
    ProjectCreateView,
    ProjectPresentationsView,
    ProjectSectionsView,
    ProjectSpeedView,
    SectionPresetView,
    SpecificationListView,
    VorCreateView,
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
    path(
        "section-presets/<str:stage>/<str:object_type>/",
        SectionPresetView.as_view(),
        name="api_section_preset",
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
    # К4/К5: источников данных в СОД нет — явный 501 not_implemented (П3).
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
]
