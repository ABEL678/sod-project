"""URL-маршруты конвейера ИИ-задач (шаг 2.2, change ``agent-task-conveyor``).

Подключаются в корневом urlconf (``sod_core/urls.py``) без префикса — пути
начинаются с ``projects/<id>/conveyor/`` и не конфликтуют со storage-маршрутами
(у storage после ``projects/<int:project_id>/`` идут ``tasks/…``, ``rfis/…``,
``sections/…`` и т. п., слова ``conveyor`` среди них нет).

Именованные маршруты — группа ``conveyor``:

* ``conveyor:panel``           GET  /projects/<id>/conveyor/ — панель вкладки;
* ``conveyor:preview``         GET  …/conveyor/preview/?anchor_type=&anchor_id=;
* ``conveyor:batch_create``    GET/POST …/conveyor/new/;
* ``conveyor:batch_detail``    GET  …/conveyor/<batch_id>/;
* ``conveyor:batch_start``     POST …/conveyor/<batch_id>/start/;
* ``conveyor:batch_stop``      POST …/conveyor/<batch_id>/stop/;
* ``conveyor:batch_pause``     POST …/conveyor/<batch_id>/pause/;
* ``conveyor:batch_resume``    POST …/conveyor/<batch_id>/resume/;
* ``conveyor:batch_report``    POST …/conveyor/<batch_id>/report/;
* ``conveyor:batch_tasks``     GET  …/conveyor/<batch_id>/tasks/ (partial);
* ``conveyor:task_start``      POST …/conveyor/<batch_id>/tasks/<task_id>/start/.
"""

from django.urls import path

from agent_builder import views_conveyor

app_name = 'conveyor'

urlpatterns = [
    path(
        'projects/<int:project_id>/conveyor/',
        views_conveyor.conveyor_tab_view, name='panel',
    ),
    path(
        'projects/<int:project_id>/conveyor/preview/',
        views_conveyor.conveyor_preview_view, name='preview',
    ),
    path(
        'projects/<int:project_id>/conveyor/new/',
        views_conveyor.batch_create_view, name='batch_create',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/',
        views_conveyor.batch_detail_view, name='batch_detail',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/start/',
        views_conveyor.batch_start_view, name='batch_start',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/stop/',
        views_conveyor.batch_stop_view, name='batch_stop',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/pause/',
        views_conveyor.batch_pause_view, name='batch_pause',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/resume/',
        views_conveyor.batch_resume_view, name='batch_resume',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/report/',
        views_conveyor.batch_report_view, name='batch_report',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/tasks/',
        views_conveyor.batch_tasks_view, name='batch_tasks',
    ),
    path(
        'projects/<int:project_id>/conveyor/<int:batch_id>/tasks/<int:task_id>/start/',
        views_conveyor.task_start_view, name='task_start',
    ),
]
