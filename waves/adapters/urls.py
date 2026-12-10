"""Маршруты контура циклов (веха Ф0, пакет Ф0.1).

Вкладка проекта «Циклы» — часть карточки проекта (?tab=cycles,
storage.ProjectDetailView); здесь — форма создания, карточка цикла,
POST-переходы статусов и привязка задания к циклу.
"""

from django.urls import path

from waves.adapters import views

app_name = 'waves'

urlpatterns = [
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
]
