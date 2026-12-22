"""Импорт конфигурации института из JSON/YAML (S-11, FR-17/FR-18).

Механизм наполнения реестров: должности, версии скиллов, выдачи. Реальные
пилотные скиллы (владелец-человек, eval_ref) ждут D-08/S-43a — импортёр не
выдумывает данные и не содержит встроенного seed-файла. Формат — YAML
(``yaml.safe_load`` читает и JSON); образцы полей — ТЗ, приложение А.

Поведение:
- всё в одной транзакции (``dry_run`` откатывает в конце);
- существующая запись с теми же полями — пропуск (идемпотентность);
- существующая запись с другими полями — ``SeedError`` (конфликт; правка
  утверждённой версии скилла — только новой версией);
- валидация — сервисами реестра и валидатором инвариантов И1–И8.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone as dt_timezone

import yaml
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from institute.domain.invariants import InvariantViolation
from institute.domain.models import (
    GrantStatus,
    Position,
    Skill,
    SkillGrant,
    SkillStatus,
)
from institute.domain.services import registry
from institute.domain.services.registry import normalize_steps


class SeedError(Exception):
    """Ошибка импорта конфигурации института."""


@dataclass
class ImportResult:
    positions_created: int = 0
    positions_skipped: int = 0
    skills_created: int = 0
    skills_skipped: int = 0
    grants_created: int = 0
    grants_skipped: int = 0

    def summary(self) -> str:
        return (
            'должности: создано {positions_created}, пропущено {positions_skipped}; '
            'скиллы: создано {skills_created}, пропущено {skills_skipped}; '
            'выдачи: создано {grants_created}, пропущено {grants_skipped}'
        ).format(**self.__dict__)


def _parse_dt(value) -> datetime | None:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time(0, 0))
    else:
        try:
            moment = datetime.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise SeedError(f'Некорректная дата/время: {value!r}') from exc
    if timezone.is_naive(moment):
        moment = moment.replace(tzinfo=dt_timezone.utc)
    return moment


def _decimal_or_none(value):
    if value is None or value == '':
        return None
    from decimal import Decimal
    try:
        return Decimal(str(value))
    except Exception as exc:  # noqa: BLE001 - любое нечисловое значение → SeedError
        raise SeedError(f'Некорректный лимит стоимости: {value!r}') from exc


# --------------------------------------------------------------------------
# Должности
# --------------------------------------------------------------------------

def _position_fields_from_entry(entry: dict) -> dict:
    return {
        'title': entry.get('title', '') or '',
        'department': entry.get('department', '') or '',
        'status': str(entry.get('status', 'active') or 'active'),
        'primary_model': entry.get('primary_model', '') or '',
        'fallback_model': entry.get('fallback_model', '') or '',
        'propose_artifacts': list(entry.get('propose_artifacts') or ()),
        'tools': list(entry.get('tools') or ()),
        'task_cost_limit': _decimal_or_none(entry.get('task_cost_limit')),
        'task_time_limit_seconds': entry.get('task_time_limit_seconds'),
        'parallel_tasks': entry.get('parallel_tasks'),
        'memory_personal': bool(entry.get('memory_personal', False)),
        'memory_department': entry.get('memory_department', '') or '',
        'notes': entry.get('notes', '') or '',
    }


def _position_fields_from_model(position: Position) -> dict:
    return {
        'title': position.title,
        'department': position.department,
        'status': str(position.status),
        'primary_model': position.primary_model,
        'fallback_model': position.fallback_model,
        'propose_artifacts': list(position.propose_artifacts or ()),
        'tools': list(position.tools or ()),
        'task_cost_limit': position.task_cost_limit,
        'task_time_limit_seconds': position.task_time_limit_seconds,
        'parallel_tasks': position.parallel_tasks,
        'memory_personal': bool(position.memory_personal),
        'memory_department': position.memory_department,
        'notes': position.notes,
    }


def _import_position(entry: dict, result: ImportResult) -> None:
    if not isinstance(entry, dict):
        raise SeedError('Запись должности должна быть объектом.')
    code = str(entry.get('code', '') or '').strip()
    if not code:
        raise SeedError('Должность без кода.')
    wanted = _position_fields_from_entry(entry)
    existing = Position.objects.filter(code=code).first()
    if existing is not None:
        if _position_fields_from_model(existing) != wanted:
            raise SeedError(
                f'Должность {code}: конфликт с существующей записью реестра.'
            )
        result.positions_skipped += 1
        return
    try:
        registry.create_position(code=code, **wanted)
    except (ValidationError, InvariantViolation) as exc:
        raise SeedError(f'Должность {code}: {exc}') from exc
    result.positions_created += 1


# --------------------------------------------------------------------------
# Версии скиллов
# --------------------------------------------------------------------------

def _skill_fields_from_entry(entry: dict, normalized_steps: list[dict]) -> dict:
    return {
        'title': entry.get('title', '') or '',
        'status': str(entry.get('status', 'draft') or 'draft'),
        'owner': entry.get('owner', '') or '',
        'description': entry.get('description', '') or '',
        'changelog': entry.get('changelog', '') or '',
        'eval_ref': entry.get('eval_ref', '') or '',
        'inputs': list(entry.get('inputs') or ()),
        'outputs': list(entry.get('outputs') or ()),
        'acceptance_criteria': list(entry.get('acceptance_criteria') or ()),
        'citation_rules': dict(entry.get('citation_rules') or {}),
        'abstention_rules': dict(entry.get('abstention_rules') or {}),
        'steps': normalized_steps,
    }


def _skill_fields_from_model(skill: Skill) -> dict:
    steps = [
        {
            'step_id': step.step_id,
            'order': step.order,
            'kind': str(step.kind),
            'action': step.action,
            'prompt_ref': step.prompt_ref,
            'tools': list(step.tools or ()),
            'requires_citations': bool(step.requires_citations),
            'description': step.description,
        }
        for step in skill.steps.all().order_by('order', 'step_id')
    ]
    return {
        'title': skill.title,
        'status': str(skill.status),
        'owner': skill.owner,
        'description': skill.description,
        'changelog': skill.changelog,
        'eval_ref': skill.eval_ref,
        'inputs': list(skill.inputs or ()),
        'outputs': list(skill.outputs or ()),
        'acceptance_criteria': list(skill.acceptance_criteria or ()),
        'citation_rules': dict(skill.citation_rules or {}),
        'abstention_rules': dict(skill.abstention_rules or {}),
        'steps': steps,
    }


def _import_skill(entry: dict, result: ImportResult) -> None:
    if not isinstance(entry, dict):
        raise SeedError('Запись скилла должна быть объектом.')
    code = str(entry.get('code', '') or '').strip()
    if not code:
        raise SeedError('Скилл без кода.')
    raw_version = entry.get('version')
    if raw_version is None:
        raise SeedError(f'Скилл {code}: не указана версия.')
    try:
        version = int(raw_version)
    except (TypeError, ValueError) as exc:
        raise SeedError(f'Скилл {code}: некорректная версия {raw_version!r}.') from exc
    status = str(entry.get('status', 'draft') or 'draft')
    if status not in (SkillStatus.DRAFT, SkillStatus.APPROVED):
        raise SeedError(
            f'Скилл {code} v{version}: seed поддерживает только draft/approved '
            '(retired — через сервис вывода из обращения).'
        )
    normalized_steps = normalize_steps(entry.get('steps') or ())
    wanted = _skill_fields_from_entry(entry, normalized_steps)
    existing = Skill.objects.filter(code=code, version=version).first()
    if existing is not None:
        if _skill_fields_from_model(existing) != wanted:
            raise SeedError(
                f'Скилл {code} v{version}: конфликт с существующей записью '
                '(правка — только новой версией).'
            )
        result.skills_skipped += 1
        return
    try:
        skill = registry.create_skill_version(
            code=code,
            title=wanted['title'],
            owner=wanted['owner'],
            steps=normalized_steps,
            version=version,
            description=wanted['description'],
            changelog=wanted['changelog'],
            inputs=wanted['inputs'],
            outputs=wanted['outputs'],
            acceptance_criteria=wanted['acceptance_criteria'],
            citation_rules=wanted['citation_rules'],
            abstention_rules=wanted['abstention_rules'],
        )
        if status == SkillStatus.APPROVED:
            registry.approve_skill(skill, eval_ref=wanted['eval_ref'])
    except (ValidationError, InvariantViolation) as exc:
        raise SeedError(f'Скилл {code} v{version}: {exc}') from exc
    result.skills_created += 1


# --------------------------------------------------------------------------
# Выдачи
# --------------------------------------------------------------------------

def _same_moment(left, right) -> bool:
    if left is None or right is None:
        return left is None and right is None
    return left.date() == right.date()


def _import_grant(entry: dict, result: ImportResult) -> None:
    if not isinstance(entry, dict):
        raise SeedError('Запись выдачи должна быть объектом.')
    position_code = str(entry.get('position', '') or '').strip()
    skill_code = str(entry.get('skill', '') or '').strip()
    raw_version = entry.get('version')
    if not position_code or not skill_code or raw_version is None:
        raise SeedError('Выдача требует position, skill и version.')
    try:
        version = int(raw_version)
    except (TypeError, ValueError) as exc:
        raise SeedError(
            f'Выдача {position_code} × {skill_code}: некорректная версия {raw_version!r}.'
        ) from exc
    position = Position.objects.filter(code=position_code).first()
    if position is None:
        raise SeedError(
            f'Выдача {position_code} × {skill_code} v{version}: должность не найдена.'
        )
    skill = Skill.objects.filter(code=skill_code, version=version).first()
    if skill is None:
        raise SeedError(
            f'Выдача {position_code} × {skill_code} v{version}: скилл не найден.'
        )
    status = str(entry.get('status', 'pending') or 'pending')
    if status not in (GrantStatus.PENDING, GrantStatus.ACTIVE):
        raise SeedError(
            f'Выдача {position_code} × {skill_code} v{version}: seed создаёт '
            'только pending/active.'
        )
    granted_by = str(entry.get('granted_by', '') or '')
    attested_by = str(entry.get('attested_by', '') or '')
    attestation_ref = str(entry.get('attestation_ref', '') or '')
    eval_ref = str(entry.get('eval_ref', '') or '')
    if status == GrantStatus.ACTIVE and not eval_ref:
        # Аттестация всегда ссылается на eval_ref этой версии скилла (И6);
        # пустой eval_ref в seed означает «взять eval_ref версии» — то же
        # значение по умолчанию использует сервис attest_grant.
        eval_ref = skill.eval_ref or ''
    attested_at = _parse_dt(entry.get('attested_at'))
    if status == GrantStatus.ACTIVE and attested_at is None:
        # Дата аттестации — факт протокола, а не «сегодня»: не выдумываем её.
        raise SeedError(
            f'Выдача {position_code} × {skill_code} v{version}: активная выдача '
            'требует дату аттестации (attested_at); автоматическая подстановка '
            'даты запрещена.'
        )
    existing = SkillGrant.objects.filter(position=position, skill=skill).first()
    if existing is not None:
        same = (
            str(existing.status) == status
            and existing.granted_by == granted_by
            and existing.attested_by == attested_by
            and existing.attestation_ref == attestation_ref
            and existing.eval_ref == eval_ref
            and _same_moment(existing.attested_at, attested_at)
        )
        if not same:
            raise SeedError(
                f'Выдача {position_code} × {skill_code} v{version}: конфликт с '
                'существующей записью.'
            )
        result.grants_skipped += 1
        return
    try:
        grant = registry.issue_grant(
            position=position,
            skill=skill,
            granted_by=granted_by,
            status=GrantStatus.PENDING,
        )
        if status == GrantStatus.ACTIVE:
            grant = registry.attest_grant(
                grant,
                attested_by=attested_by,
                attestation_ref=attestation_ref,
                eval_ref=eval_ref,
                attested_at=attested_at,
            )
    except (ValidationError, InvariantViolation) as exc:
        raise SeedError(
            f'Выдача {position_code} × {skill_code} v{version}: {exc}'
        ) from exc
    result.grants_created += 1


# --------------------------------------------------------------------------
# Публичный API
# --------------------------------------------------------------------------

_ALLOWED_TOP_KEYS = {'positions', 'skills', 'grants', 'meta', 'notes', 'version'}


def import_seed(data: dict, *, dry_run: bool = False) -> ImportResult:
    """Импортировать конфигурацию (dict) в реестры института."""
    if not isinstance(data, dict):
        raise SeedError('Корень seed-документа должен быть объектом.')
    unknown = set(data) - _ALLOWED_TOP_KEYS
    if unknown:
        raise SeedError(f'Неизвестные разделы seed-документа: {sorted(unknown)}')
    result = ImportResult()
    with transaction.atomic():
        for entry in data.get('positions') or ():
            _import_position(entry, result)
        for entry in data.get('skills') or ():
            _import_skill(entry, result)
        for entry in data.get('grants') or ():
            _import_grant(entry, result)
        if dry_run:
            transaction.set_rollback(True)
    return result


def import_seed_file(path, *, dry_run: bool = False) -> ImportResult:
    """Прочитать YAML/JSON-файл и импортировать конфигурацию."""
    try:
        with open(path, encoding='utf-8') as handle:
            data = yaml.safe_load(handle)
    except OSError as exc:
        raise SeedError(f'Не удалось прочитать файл {path}: {exc}') from exc
    except yaml.YAMLError as exc:
        raise SeedError(f'Некорректный YAML/JSON в {path}: {exc}') from exc
    if data is None:
        data = {}
    return import_seed(data, dry_run=dry_run)
