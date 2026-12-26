"""Сервисы графов и версий agent_builder (волна 6, шаг 6.1).

Бизнес-логика волны 6: список/создание графов, сохранение новой версии с
оптимистичной проверкой ``base_version`` (409), список/детали версий,
валидация документа, экспорт и атомарный импорт JSON. Вьюхи API тонкие —
только разбор входа, проверка прав и вызов сервисов.

Компания передаётся вызывающим кодом (API берёт её ТОЛЬКО из
``request.user.userprofile.company``); все выборки фильтруются по компании,
чужой id → :class:`GraphNotFoundError` (404). Проект графа проверяется на
принадлежность компании (:class:`GraphServiceError` ``project_forbidden`` 403,
``project_not_found`` 404).

Хранимый ``graph_json`` — проверенный ``validate_graph`` и нормализованный
``normalize_graph`` (канонические поля + безопасные значения по умолчанию,
``schema_version: 1``). Граф с ошибками валидации не сохраняется
(:class:`InvalidGraphError`, 422, ``.issues``).
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from agent_builder.domain.graph_schema import GraphSchemaError, normalize_graph
from agent_builder.domain.validation import validate_graph
from agent_builder.models import AgentGraph, AgentGraphVersion
from storage.domain.models import Project

from . import templates as template_service
from .errors import (
    GraphNotFoundError,
    GraphServiceError,
    GraphVersionConflictError,
    GraphVersionNotFoundError,
    InvalidGraphError,
)

__all__ = [
    'validate_document',
    'list_graphs',
    'get_graph',
    'graph_versions',
    'get_version',
    'create_graph',
    'save_version',
    'export_graph',
    'import_graph',
    'resolve_project',
]

#: Максимум id узлов/пробелов в сообщении об ошибке валидации.
_ISSUE_TEXT_LIMIT = 3


def _company_pk(company):
    pk = getattr(company, 'pk', None)
    if pk is None:
        raise GraphServiceError(
            'Компания не определена.', code='company_required', http_status=403,
        )
    return pk


def _invalid_graph(issues, message=None):
    """``InvalidGraphError`` с форматированным сообщением по первым замечаниям."""
    if message is None:
        message = 'Граф не прошёл валидацию: ' + '; '.join(
            str(item.get('message') or item.get('code'))
            for item in issues[:_ISSUE_TEXT_LIMIT]
        )
    return InvalidGraphError(message, issues=issues)


def _checked_document(graph_json):
    """Провалидировать и нормализовать документ графа (dict)."""
    if not isinstance(graph_json, dict):
        raise _invalid_graph(
            [{
                'severity': 'error', 'code': 'invalid_graph',
                'message': 'Граф должен быть JSON-объектом.',
                'node_id': None, 'path': '',
            }],
            'Граф должен быть JSON-объектом.',
        )
    result = validate_graph(graph_json)
    if not result.is_valid:
        raise _invalid_graph([item.to_dict() for item in result.errors])
    try:
        return normalize_graph(graph_json)
    except GraphSchemaError as exc:  # pragma: no cover - validate_graph уже проверил форму
        raise _invalid_graph(
            [{
                'severity': 'error', 'code': exc.code, 'message': exc.message,
                'node_id': exc.node_id, 'path': exc.path,
            }],
            exc.message,
        ) from exc


def _int_id(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def validate_document(graph_json):
    """Результат ``validate_graph`` как dict ``{is_valid, issues[]}``."""
    return validate_graph(graph_json).to_dict()


def list_graphs(company):
    """Графы компании (новые/изменённые сверху) с текущей версией и числом версий."""
    _company_pk(company)
    return (
        AgentGraph.objects.filter(company=company)
        .select_related('project', 'created_by')
        .annotate(
            current_version=Max('versions__version'),
            versions_count=Count('versions'),
        )
        .order_by('-updated_at', '-id')
    )


def _load_graph(company, graph_id, *, lock=False):
    pk = _company_pk(company)
    graph_pk = _int_id(graph_id)
    if graph_pk is None:
        raise GraphNotFoundError('Граф не найден.')
    queryset = AgentGraph.objects.filter(pk=graph_pk, company_id=pk)
    if lock:
        queryset = queryset.select_for_update(of=('self',))
    graph = queryset.select_related('project', 'created_by').first()
    if graph is None:
        raise GraphNotFoundError('Граф не найден.')
    return graph


def get_graph(company, graph_id):
    """Граф компании по id; чужой/несуществующий → 404."""
    return _load_graph(company, graph_id)


def graph_versions(company, graph_id):
    """Версии графа компании (новые сверху); чужой граф → 404."""
    graph = _load_graph(company, graph_id)
    return list(graph.versions.select_related('created_by').order_by('-version'))


def get_version(company, graph_id, version_number):
    """Версия графа компании по номеру; чужая/несуществующая → 404."""
    graph = _load_graph(company, graph_id)
    number = _int_id(version_number)
    version = None
    if number is not None:
        version = (
            graph.versions.select_related('created_by').filter(version=number).first()
        )
    if version is None:
        raise GraphVersionNotFoundError('Версия графа не найдена.')
    return version


def resolve_project(company, project_id):
    """Проект компании для привязки графа (``None``/пусто → ``None``)."""
    if project_id is None or project_id == '':
        return None
    pk = _int_id(project_id)
    project = Project.objects.filter(pk=pk).first() if pk is not None else None
    if project is None:
        raise GraphServiceError(
            'Проект не найден.', code='project_not_found', http_status=404,
        )
    if project.company_id != _company_pk(company):
        raise GraphServiceError(
            'Проект принадлежит другой компании.', code='project_forbidden',
            http_status=403,
        )
    return project


def _bind_institute_position(graph, graph_document):
    """Привязать граф к должности по шаблону ``institute:<code>`` (MAJOR-1).

    Единая точка авто-привязки для всех путей создания графа: веб-форма
    (``import_graph``), внутренний API (``create_graph``/``import_graph``) и
    К7 (``create_graph``). Документ сверяется с шаблонами должностей
    (:func:`agent_builder.services.templates.institute_position_code_for_document`);
    для ``builtin:*`` и обычных графов код не находится — поведение прежнее.

    * ``position`` уже задан → не перетирается;
    * должности с таким кодом нет в реестре БД → граф остаётся без привязки;
    * вызывается только для нового графа (или новой версии без привязки), в
      той же транзакции, что и создание.
    """
    if graph.position_id is not None:
        return graph
    position_code = template_service.institute_position_code_for_document(
        graph_document,
    )
    if not position_code:
        return graph
    from institute.domain.models import Position

    position = Position.objects.filter(code=position_code).first()
    if position is None:
        return graph
    graph.position = position
    graph.save(update_fields=['position', 'updated_at'])
    return graph


def create_graph(company, *, name, graph_json, description='', mode='workflow',
                 project=None, user=None):
    """Создать граф компании с первой версией (1) в одной транзакции.

    Невалидный граф/секрет в графе → :class:`InvalidGraphError` (422),
    граф и версия не создаются. Чужой проект → 403 без создания.
    """
    _company_pk(company)
    project_obj = resolve_project(company, project)
    checked = _checked_document(graph_json)
    with transaction.atomic():
        graph = AgentGraph.objects.create(
            company=company, project=project_obj, name=str(name)[:255],
            description=str(description or ''), mode=mode, created_by=user,
        )
        version = AgentGraphVersion.objects.create(
            graph=graph, version=1, graph_json=checked, created_by=user,
        )
        _bind_institute_position(graph, checked)
    return graph, version


def _append_version(graph, graph_json, base_version, user):
    """Добавить версию под блокировкой строки графа (вызывать в atomic)."""
    current = graph.versions.aggregate(last=Max('version'))['last'] or 0
    expected = current if base_version is None else _int_id(base_version)
    if expected != current:
        raise GraphVersionConflictError(
            f'Конфликт версий: base_version={base_version!r}, '
            f'текущая версия графа — {current}.',
            details={'current_version': current},
        )
    checked = _checked_document(graph_json)
    version = AgentGraphVersion.objects.create(
        graph=graph, version=current + 1, graph_json=checked, created_by=user,
    )
    update_fields = []
    doc_name = str(checked.get('name') or '').strip()
    if doc_name and doc_name != graph.name:
        graph.name = doc_name[:255]
        update_fields.append('name')
    doc_mode = checked.get('mode')
    if doc_mode and doc_mode != graph.mode:
        graph.mode = doc_mode
        update_fields.append('mode')
    if update_fields:
        update_fields.append('updated_at')
        graph.save(update_fields=update_fields)
    return version


def save_version(company, graph_id, graph_json, base_version, *, user=None):
    """Сохранить новую версию графа; ``base_version`` ≠ текущей → 409 без записи."""
    _company_pk(company)
    with transaction.atomic():
        graph = _load_graph(company, graph_id, lock=True)
        version = _append_version(graph, graph_json, base_version, user)
    return graph, version


def export_graph(company, graph_id, version_number=None):
    """Экспорт графа (последней или указанной версии) в самодостаточный JSON.

    Документ = сохранённый ``graph_json`` + ``name`` текущего графа,
    ``version`` (номер экспортируемой версии), ``graph_id`` и ``exported_at``.
    Его можно импортировать обратно (``import_graph``) без потерь.
    """
    graph = _load_graph(company, graph_id)
    versions = graph.versions.order_by('-version')
    if version_number is None or version_number == '':
        version = versions.first()
    else:
        number = _int_id(version_number)
        version = versions.filter(version=number).first() if number is not None else None
    if version is None:
        raise GraphVersionNotFoundError('Версия графа не найдена.')
    document = dict(version.graph_json or {})
    document['name'] = graph.name
    document['version'] = version.version
    document['graph_id'] = graph.pk
    document['exported_at'] = timezone.now().isoformat()
    return document


def import_graph(company, *, graph, target_graph_id=None, base_version=None,
                 project=None, name=None, user=None):
    """Атомарно импортировать JSON графа.

    * ``target_graph_id`` задан → новая версия этого графа компании
      (чужой/несуществующий → 404; ``base_version``, если задан, сверяется —
      несовпадение → 409; не задан — версия добавляется к текущей);
    * ``target_graph_id`` не задан → новый граф компании с версией 1.

    Любая ошибка структуры/версии/валидации/проекта откатывает транзакцию:
    графы и версии не меняются. Возвращает ``(graph, version, created)``.
    """
    _company_pk(company)
    with transaction.atomic():
        if target_graph_id is not None:
            target = _load_graph(company, target_graph_id, lock=True)
            version = _append_version(target, graph, base_version, user)
            _bind_institute_position(target, version.graph_json)
            return target, version, False
        checked = _checked_document(graph)
        project_obj = resolve_project(company, project)
        doc_name = str(name or '').strip() or str(checked.get('name') or '').strip()
        graph_obj = AgentGraph.objects.create(
            company=company, project=project_obj,
            name=(doc_name or 'Импортированный граф')[:255],
            description='', mode=checked.get('mode') or 'workflow', created_by=user,
        )
        version = AgentGraphVersion.objects.create(
            graph=graph_obj, version=1, graph_json=checked, created_by=user,
        )
        _bind_institute_position(graph_obj, checked)
        return graph_obj, version, True
