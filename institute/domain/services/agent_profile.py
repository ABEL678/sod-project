"""Профиль агента должности в контексте компании: документ, доступ, патч limits.

Сервисный слой (Django ORM разрешён): собирает документ ``AgentProfile`` из
``Position`` и привязанного к должности графа компании, отдаёт его и применяет
частичный патч company-специфичных ``limits`` с оптимистичной блокировкой.

Правила (см. design.md D3, D4, D7):
* компания — только из ``user.userprofile.company``;
* доступ к должности — ``accessible_institute_positions(user)``
  (``PositionEmployment``; superuser — все); нет доступа/нет в реестре → ``None``
  (для GET) или ``AgentConfigError('position_not_found')`` (для PATCH);
* выбор графа — последний изменённый ``(-updated_at, -pk)``, как в
  ``agent_position_runs.bound_graph``; в PATCH блокируются ВСЕ кандидаты
  ``AgentGraph`` должности в компании в порядке ``pk``, затем выбор
  пересчитывается после блокировки, затем блокируется ``Position``;
* ``apply_agent_config_patch`` вызывается ровно один раз (конверт/секреты/
  read-only/ревизия), ``patch_settings`` — ровно один раз (merge + валидация
  значений ``limits``);
* no-op (пустой патч или канонически равные ``limits``) не создаёт версию
  графа, не пишет аудит и возвращает текущий документ;
* успешный PATCH создаёт новую версию графа через ``save_version`` с
  ``base_version``, пересчитывает унаследованные лимиты узлов (узел, чьё
  значение равно старому ``settings[k]``, получает новое; явный override
  сохраняется) и пишет ``AgentAuditLog`` в той же транзакции.
"""

from __future__ import annotations

import copy
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from agent_builder.domain.graph_schema import NODE_LIMIT_KEYS
from agent_builder.domain.validation.settings_schema import (
    limits_schema,
    patch_settings,
)
from agent_builder.models import AgentAuditLog, AgentGraph, AgentRun
from agent_builder.services import graphs as graph_service
from agent_builder.services.errors import (
    GraphServiceError,
    GraphVersionConflictError,
    InvalidGraphError,
)
from institute.domain import access
from institute.domain.agent_profile import (
    API_VERSION,
    KIND,
    AgentConfigError,
    agent_config_revision,
    apply_agent_config_patch,
    canonical_agent_config,
    parse_agent_config,
)
from institute.domain.models import Position
from institute.domain.position_aliases import find_position

__all__ = [
    'PROFILE_WRITE_ROLES',
    'resolve_profile_access',
    'build_profile',
    'patch_profile',
]

#: Роли записи графов своей компании (совпадают с ролями редактора графов:
#: admin/gip). can_manage_skill_registry не используется — он глобальный и
#: относится к реестру/глобальным полям Position.
PROFILE_WRITE_ROLES = frozenset({'admin', 'gip'})

PATCH_ACTION = 'agent_profile.patched'


def resolve_profile_access(user, *, write=False):
    """Вернуть ``(company, role)`` из профиля пользователя или доменную ошибку.

    * нет профиля/компании (включая superuser без компании) →
      ``AgentConfigError('company_required')`` (403);
    * superuser с компанией — эффективная роль ``admin`` (полные права);
    * иначе чтение — предикат ``access.can_view_panel(user)`` (как карточка
      должности); запись — роль из ``PROFILE_WRITE_ROLES``; отказ →
      ``AgentConfigError('permission_denied')`` (403).
    Django ``PermissionDenied`` из ``ensure_panel_access`` не используется.
    """
    profile = getattr(user, 'userprofile', None)
    company = getattr(profile, 'company', None)
    if profile is None or company is None:
        raise AgentConfigError(
            'company_required', 'Профиль пользователя с компанией не найден.',
        )
    if getattr(user, 'is_superuser', False):
        return company, 'admin'
    if not access.can_view_panel(user):
        raise AgentConfigError(
            'permission_denied', 'Нет доступа к панели своей компании.',
        )
    role = str(getattr(profile, 'role', '') or '')
    if write and role not in PROFILE_WRITE_ROLES:
        raise AgentConfigError(
            'permission_denied',
            'Недостаточно прав: для изменения профиля требуется роль admin '
            'или gip.',
        )
    return company, role


def _find_accessible_position(position_code, user):
    """Должность из реестра, доступная пользователю, или ``None``."""
    position = find_position(position_code)
    if position is None:
        return None
    accessible = access.accessible_institute_positions(user)
    if not accessible.filter(pk=position.pk).exists():
        return None
    return position


def _select_graph(position, company):
    """Последний изменённый граф должности в компании (как bound_graph)."""
    return (
        AgentGraph.objects.filter(position=position, company_id=company.pk)
        .order_by('-updated_at', '-pk')
        .first()
    )


def _latest_version(graph):
    if graph is None:
        return None
    return graph.versions.order_by('-version').first()


def _format_cost(value):
    """Decimal/None → строка с двумя знаками (или ``None``)."""
    if value is None:
        return None
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return str(value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _spec_for(position, version):
    limits = None
    if version is not None:
        limits = copy.deepcopy((version.graph_json or {}).get('settings') or {})
    return {
        'position': position.code,
        'title': position.title,
        'department': position.department,
        'model': {
            'primary': position.primary_model,
            'fallback': position.fallback_model or '',
        },
        'tools': list(position.tools or []),
        'memory': {
            'personal': bool(position.memory_personal),
            'department': position.memory_department or '',
        },
        'task_limits': {
            'cost': _format_cost(position.task_cost_limit),
            'time_seconds': position.task_time_limit_seconds,
            'parallel': position.parallel_tasks,
        },
        'limits': limits,
    }


def _observed_for(graph, version, company):
    if graph is None:
        return {'graph': None, 'last_run': None}
    graph_part = {
        'id': graph.pk,
        'version': version.version if version is not None else None,
    }
    run = (
        AgentRun.objects.filter(
            company_id=company.pk, graph_version__graph_id=graph.pk,
        )
        .order_by('-created_at', '-pk')
        .first()
    )
    last_run = {'id': run.pk, 'status': run.status} if run is not None else None
    return {'graph': graph_part, 'last_run': last_run}


def _build_document(position, graph, version, company):
    spec = _spec_for(position, version)
    document = {
        'apiVersion': API_VERSION,
        'kind': KIND,
        'spec': spec,
        'observed': _observed_for(graph, version, company),
        'configurationRevision': agent_config_revision(spec),
    }
    parse_agent_config(document)
    return document


def build_profile(position_code, *, company, user):
    """Документ ``AgentProfile`` для должности в компании или ``None``.

    ``None`` — должность не найдена в реестре или недоступна пользователю
    (``accessible_institute_positions``). Документ проходит ``parse_agent_config``
    (сохранённые расширения ``limits`` допускаются).
    """
    position = _find_accessible_position(position_code, user)
    if position is None:
        return None
    graph = _select_graph(position, company)
    version = _latest_version(graph)
    return _build_document(position, graph, version, company)


def _lock_candidates(position, company):
    """Заблокировать всех кандидатов AgentGraph должности в компании по pk."""
    return list(
        AgentGraph.objects.select_for_update()
        .filter(position=position, company_id=company.pk)
        .order_by('pk')
    )


def _pick_graph(candidates):
    """Последний изменённый граф среди заблокированных кандидатов."""
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item.updated_at, item.pk))


def _next_graph_document(version, current_limits, merged_limits):
    """Новый документ графа: settings + пересчёт унаследованных лимитов узлов."""
    graph_json = copy.deepcopy(version.graph_json or {})
    graph_json['settings'] = copy.deepcopy(merged_limits)
    changed = {
        key for key in NODE_LIMIT_KEYS
        if merged_limits.get(key) != current_limits.get(key)
    }
    if changed:
        for node in graph_json.get('nodes') or ():
            data = node.get('data')
            if not isinstance(data, dict):
                continue
            for key in changed:
                if data.get(key) == current_limits.get(key):
                    data[key] = merged_limits.get(key)
    return graph_json


def _changed_keys(current_limits, merged_limits):
    keys = set(current_limits) | set(merged_limits)
    return sorted(
        key for key in keys
        if current_limits.get(key) != merged_limits.get(key)
    )


def patch_profile(position_code, body, *, company, user):
    """Частично обновить company-специфичные ``limits`` профиля должности.

    Возвращает новый (или текущий при no-op) документ. Доменные ошибки —
    :class:`AgentConfigError` (маппинг HTTP — во вьюхе).
    """
    with transaction.atomic():
        position = _find_accessible_position(position_code, user)
        if position is None:
            raise AgentConfigError(
                'position_not_found',
                f'Должность {position_code!r} не найдена или недоступна.',
                path='position',
            )
        # Блокировки: все кандидаты AgentGraph в порядке pk → пересчёт выбора
        # после блокировки → Position. Порядок блокировок фиксирован.
        candidates = _lock_candidates(position, company)
        position = Position.objects.select_for_update().get(pk=position.pk)
        graph = _pick_graph(candidates)
        version = _latest_version(graph)
        document = _build_document(position, graph, version, company)
        expected = (
            body.get('expectedConfigurationRevision')
            if isinstance(body, dict) else None
        )
        limits_patch = apply_agent_config_patch(
            document, body, expected_revision=expected,
        )
        if not limits_patch:
            return document
        if graph is None:
            raise AgentConfigError(
                'graph_not_bound',
                'К должности не привязан граф компании — лимиты не изменить.',
                path='limits',
            )
        if version is None:
            raise AgentConfigError(
                'graph_version_missing',
                'У графа компании нет ни одной версии — лимиты не изменить.',
                path='limits',
            )
        current_limits = copy.deepcopy(
            (version.graph_json or {}).get('settings') or {},
        )
        merged_limits, issues = patch_settings(
            source=current_limits,
            patch=limits_patch,
            schema=limits_schema(),
        )
        if issues:
            first = issues[0]
            raise AgentConfigError(first.code, first.message, path=first.path)
        if canonical_agent_config(merged_limits) == canonical_agent_config(
            current_limits,
        ):
            return document
        new_graph_json = _next_graph_document(
            version, current_limits, merged_limits,
        )
        try:
            _graph, new_version = graph_service.save_version(
                company, graph.pk, new_graph_json,
                base_version=version.version, user=user,
            )
        except GraphVersionConflictError:
            raise AgentConfigError(
                'revision_conflict',
                'revision_conflict: граф изменён конкурентно — обновите '
                'документ и повторите патч.',
                path='expectedConfigurationRevision',
            ) from None
        except InvalidGraphError as exc:
            raise AgentConfigError(
                'invalid_limits',
                f'Лимиты не прошли проверку графа: {exc.message}',
                path='limits',
            ) from None
        except GraphServiceError as exc:
            code = (
                'invalid_limits' if getattr(exc, 'http_status', 0) == 422
                else 'revision_conflict'
            )
            raise AgentConfigError(code, exc.message, path='limits') from None
        new_document = _build_document(position, graph, new_version, company)
        changed = _changed_keys(current_limits, merged_limits)
        AgentAuditLog.objects.create(
            company=company,
            actor=user if getattr(user, 'pk', None) else None,
            action=PATCH_ACTION,
            details={
                'position_code': position.code,
                'graph_id': graph.pk,
                'old_revision': document['configurationRevision'],
                'new_revision': new_document['configurationRevision'],
                'changed_keys': changed,
            },
        )
        return new_document
