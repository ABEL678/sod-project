"""URL-маршруты приложения agent_builder.

Волна 6: внутренний JSON API конструктора по префиксу
``/agent-builder/api/`` (в `sod_core/urls.py` подключён префикс
`/agent-builder/`). Страницы интерфейса — волна 7.

Графы и версии (6.1): список/создание, детали, версии, validate, экспорт, импорт.
Запуски (6.3): список/создание, детали, cancel, resume.
Наблюдение (6.4): события ``?after_seq=N`` и трасса.

Страницы волны 7 (7.1, 7.12): список графов «Графы агентов» и создание
графа, редактор графа, список запусков с фильтрами ``?status=&graph=``
(HTMX-фрагмент при ``HX-Request: true``), детальная трасса запуска;
``/agent-builder/`` ведёт на список графов.
"""

from django.urls import path

from agent_builder import views
from agent_builder import views_graphs
from agent_builder.api import graphs, runs

app_name = 'agent_builder'

urlpatterns = [
    # Страница «Графы агентов» (волна 7): список и создание (GET/POST).
    path('graphs/', views_graphs.graphs_view, name='graphs'),
    # Страница редактора графа (волна 7, шаг 7.1): React-остров в шаблоне.
    path(
        'graphs/<int:graph_id>/edit/',
        views.editor_view, name='editor',
    ),
    # Страницы запусков (волна 7, шаг 7.12).
    path('', views.runs_index, name='runs-index'),
    path('runs/', views.runs_view, name='runs'),
    path('runs/<int:run_id>/', views.run_detail_view, name='run-detail'),
    path('api/graphs/', graphs.GraphListView.as_view(), name='api-graphs'),
    path(
        'api/graphs/<int:graph_id>/',
        graphs.GraphDetailView.as_view(), name='api-graph-detail',
    ),
    path(
        'api/graphs/<int:graph_id>/versions/',
        graphs.GraphVersionListView.as_view(), name='api-graph-versions',
    ),
    path(
        'api/graphs/<int:graph_id>/versions/<int:version>/',
        graphs.GraphVersionDetailView.as_view(), name='api-graph-version',
    ),
    path(
        'api/graphs/<int:graph_id>/export/',
        graphs.GraphExportView.as_view(), name='api-graph-export',
    ),
    path('api/import/', graphs.GraphImportView.as_view(), name='api-import'),
    path('api/validate/', graphs.ValidateView.as_view(), name='api-validate'),
    path('api/runs/', runs.RunListView.as_view(), name='api-runs'),
    path(
        'api/runs/<int:run_id>/',
        runs.RunDetailView.as_view(), name='api-run-detail',
    ),
    path(
        'api/runs/<int:run_id>/cancel/',
        runs.RunCancelView.as_view(), name='api-run-cancel',
    ),
    path(
        'api/runs/<int:run_id>/resume/',
        runs.RunResumeView.as_view(), name='api-run-resume',
    ),
    path(
        'api/runs/<int:run_id>/events/',
        runs.RunEventsView.as_view(), name='api-run-events',
    ),
    path(
        'api/runs/<int:run_id>/trace/',
        runs.RunTraceView.as_view(), name='api-run-trace',
    ),
]
