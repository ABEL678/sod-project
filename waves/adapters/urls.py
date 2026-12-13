"""Маршруты контура циклов (веха Ф0, пакеты Ф0.1–Ф0.2).

Вкладка проекта «Циклы» — часть карточки проекта (?tab=cycles,
storage.ProjectDetailView); здесь — форма создания, карточка цикла,
POST-переходы статусов и привязка задания к циклу (Ф0.1), комплект с
контролем готовности, страница шаблонов и назначения руководителей
разделов (Ф0.2).
"""

from django.urls import path

from waves.adapters import (
    dod_views,
    increment_views,
    presentation_return_views,
    section_views,
    views,
)

app_name = 'waves'

urlpatterns = [
    # --- Ф0.1: цикл работ -------------------------------------------
    path(
        'projects/<int:project_id>/waves/new/',
        views.WaveCreateView.as_view(),
        name='wave_create',
    ),
    path(
        'waves/<int:pk>/',
        views.WaveDetailView.as_view(),
        name='wave_detail',
    ),
    path(
        'waves/<int:wave_id>/action/',
        views.WaveStatusActionView.as_view(),
        name='wave_status',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/wave/',
        views.TaskWaveAssignView.as_view(),
        name='task_wave',
    ),
    # --- Ф0.2: комплект и контроль готовности -----------------------
    path(
        'waves/<int:wave_id>/increments/new/',
        increment_views.IncrementCreateView.as_view(),
        name='increment_create',
    ),
    path(
        'increments/<int:pk>/',
        increment_views.IncrementDetailView.as_view(),
        name='increment_detail',
    ),
    path(
        'increments/<int:increment_id>/items/add/',
        increment_views.IncrementItemAddView.as_view(),
        name='increment_item_add',
    ),
    path(
        'increments/<int:increment_id>/items/<int:item_id>/remove/',
        increment_views.IncrementItemRemoveView.as_view(),
        name='increment_item_remove',
    ),
    path(
        'increments/<int:increment_id>/dod/<int:item_id>/',
        increment_views.IncrementDoDItemView.as_view(),
        name='increment_dod_item',
    ),
    path(
        'increments/<int:increment_id>/ready/',
        increment_views.IncrementReadyView.as_view(),
        name='increment_ready',
    ),
    path(
        'increments/<int:increment_id>/delete/',
        increment_views.IncrementDeleteView.as_view(),
        name='increment_delete',
    ),
    # --- Ф0.2: шаблоны контроля готовности --------------------------
    path(
        'dod-templates/',
        dod_views.DoDTemplateListView.as_view(),
        name='dod_template_list',
    ),
    path(
        'dod-templates/new/',
        dod_views.DoDTemplateCreateView.as_view(),
        name='dod_template_create',
    ),
    path(
        'dod-templates/<int:pk>/edit/',
        dod_views.DoDTemplateEditView.as_view(),
        name='dod_template_edit',
    ),
    path(
        'dod-templates/<int:pk>/activate/',
        dod_views.DoDTemplateActivateView.as_view(),
        name='dod_template_activate',
    ),
    path(
        'dod-templates/<int:pk>/deactivate/',
        dod_views.DoDTemplateDeactivateView.as_view(),
        name='dod_template_deactivate',
    ),
    # --- Ф0.2: руководитель группы ----------------------------------
    path(
        'projects/<int:project_id>/section-leaders/assign/',
        section_views.SectionLeaderAssignView.as_view(),
        name='section_leader_assign',
    ),
    path(
        'projects/<int:project_id>/section-leaders/<int:section_id>/remove/',
        section_views.SectionLeaderRemoveView.as_view(),
        name='section_leader_remove',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/accept/',
        section_views.TaskAcceptWorkView.as_view(),
        name='task_accept',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/assignee/',
        section_views.TaskAssigneeView.as_view(),
        name='task_assignee',
    ),
    # --- Ф2.1 (R8-часть 2): возврат замечаний предъявления -----------
    path(
        'projects/<int:project_id>/remarks-returns/',
        presentation_return_views.RemarksReturnsView.as_view(),
        name='remark_returns',
    ),
    path(
        'projects/<int:project_id>/remarks-returns/api/',
        presentation_return_views.RemarksReturnsApiView.as_view(),
        name='remark_returns_api',
    ),
    path(
        'projects/<int:project_id>/presentations/<int:record_id>/returns/',
        presentation_return_views.PresentationReturnApiView.as_view(),
        name='presentation_return',
    ),
]
