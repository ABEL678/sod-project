"""Кэш результатов сверки с инвалидацией (S-32, FR-12).

Канонический ключ — детерминированный SHA-256 от канонического JSON:

    (kind, key_version, company_id, project_id, access_scope,
     corpus_snapshot_hash, input_hash, version_id, version_hash, issue_id,
     document_id, skill_id + code + version + skill_snapshot_hash, step_id,
     prompt_version + prompt_hash, model, position_id, generation-токены)

В ключ входят ФАКТИЧЕСКИЕ входные данные (вопрос замечания, текст/чанки
корпуса, версия документа, снимок скилла/шага, версия промпта, модель), а не
только идентификаторы: одинаковая ссылка с изменённым содержимым даёт другой
ключ. ``company_id``/``project_id`` и отпечаток прав ``access_scope``
исключают совпадение ключей между компаниями, проектами и пользователями с
разными правами.

Хранилище — Django-модели ``VerificationCacheEntry``/``CacheGeneration``
(обычные таблицы; Redis и новые зависимости не нужны). Запись содержит только
безопасный результат/метаданные (статус, цитату, конфликты, ссылки на
версии) — без сырого ответа LLM, промпта, ключей и ПД (FR-9). TTL —
``INSTITUTE_CACHE_TTL_SECONDS`` (по умолчанию 3600 с).

Инвалидация — двумя механизмами сразу:
1. явное удаление записей ``invalidate_for_*`` (компания/проект/документ/
   замечание/скилл/должность/выдача/права/внутренний корпус);
2. версионируемые generation-токены (``CacheGeneration``), входящие в ключ:
   даже запись, записанная после инвалидации по гонке, имеет старый токен и
   никогда не будет прочитана.

Сигналы-хуки (``institute.domain.cache_signals``) вызывают ``invalidate_for_*``
при сохранении/удалении соответствующих сущностей; сбой хука не ломает
существующие сервисы (логируется).

Публичный API:
- ``canonical_cache_key(inputs)`` — детерминированный SHA-256;
- ``get_cached(key)`` / ``store_cached(key, payload, ...)`` / ``get_or_compute``
  (callback + проверка прав ``authorize``; кэшируется только то, что разрешил
  ``cacheable``);
- ``build_collector_cache_inputs`` / ``build_verifier_cache_inputs`` — сборка
  ключевых входов из реального контекста сборщика/верификатора;
- ``invalidate_for_*``, ``bump_generation``, ``purge_expired``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Iterable

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from institute.domain.cache_models import CacheGeneration, VerificationCacheEntry

logger = logging.getLogger(__name__)

#: Версия схемы ключа: смена правил ключа — новая версия (старые записи мимо).
KEY_VERSION = 'institute.verification_cache.v1'
DEFAULT_TTL_SECONDS = 3600
GENERATION_ACCESS = 'access'
GENERATION_INTERNAL_CORPUS = 'corpus:internal'


# --------------------------------------------------------------------------
# Канонический JSON и SHA-256
# --------------------------------------------------------------------------

def canonical_json(value: Any) -> str:
    """Канонический JSON: сортировка ключей, без пробелов, UTF-8 как есть."""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
        allow_nan=False, default=str,
    )


def sha256_text(text: str) -> str:
    """SHA-256 UTF-8 текста (hex)."""
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def canonical_sha256(value: Any) -> str:
    """SHA-256 канонического JSON значения."""
    return sha256_text(canonical_json(value))


@dataclass(frozen=True)
class CacheKeyInputs:
    """Входы канонического ключа кэша (все поля входят в SHA-256)."""

    kind: str
    company_id: int | None
    project_id: int | None
    access_scope: str
    corpus_snapshot_hash: str
    input_hash: str
    version_id: int | None
    version_hash: str
    issue_id: int | None = None
    document_id: int | None = None
    skill_id: int | None = None
    skill_code: str = ''
    skill_version: int | None = None
    skill_snapshot_hash: str = ''
    step_id: str = ''
    prompt_version: str = ''
    prompt_hash: str = ''
    model: str = ''
    position_id: int | None = None
    generations: tuple[tuple[str, str], ...] = ()
    key_version: str = KEY_VERSION


def canonical_cache_key(inputs: CacheKeyInputs) -> str:
    """Детерминированный SHA-256-ключ из ``CacheKeyInputs``."""
    if not isinstance(inputs, CacheKeyInputs):
        raise TypeError('canonical_cache_key ожидает CacheKeyInputs')
    payload = {
        'key_version': inputs.key_version,
        'kind': inputs.kind,
        'company_id': inputs.company_id,
        'project_id': inputs.project_id,
        'access_scope': inputs.access_scope,
        'corpus_snapshot_hash': inputs.corpus_snapshot_hash,
        'input_hash': inputs.input_hash,
        'version_id': inputs.version_id,
        'version_hash': inputs.version_hash,
        'issue_id': inputs.issue_id,
        'document_id': inputs.document_id,
        'skill_id': inputs.skill_id,
        'skill_code': inputs.skill_code,
        'skill_version': inputs.skill_version,
        'skill_snapshot_hash': inputs.skill_snapshot_hash,
        'step_id': inputs.step_id,
        'prompt_version': inputs.prompt_version,
        'prompt_hash': inputs.prompt_hash,
        'model': inputs.model,
        'position_id': inputs.position_id,
        'generations': {name: token for name, token in sorted(inputs.generations)},
    }
    return canonical_sha256(payload)


# --------------------------------------------------------------------------
# Отпечаток прав и входные хэши
# --------------------------------------------------------------------------

def access_scope_for_user(user) -> str:
    """Отпечаток прав пользователя для ключа (SHA-256 канонического снимка).

    Включает идентификатор пользователя, признак superuser/active, роль,
    компанию, разрешённые разделы и членство в проектах (роль в проекте).
    Разные права → разный отпечаток; аноним/система — отдельный ``system``.
    """
    if user is None:
        return canonical_sha256({'scope': 'system'})
    data: dict[str, Any] = {
        'scope': 'user',
        'user_id': getattr(user, 'pk', None),
        'is_superuser': bool(getattr(user, 'is_superuser', False)),
        'is_active': bool(getattr(user, 'is_active', True)),
        'is_authenticated': bool(getattr(user, 'is_authenticated', False)),
        'role': None,
        'company_id': None,
        'allowed_section_ids': [],
        'memberships': [],
    }
    # Пользователя перечитываем из БД, чтобы кэш обратной связи
    # user.userprofile не скрыл смену роли/компании/членства. ORM ядра не
    # импортируем (архитектурный барьер И1): читаем через отношения
    # userprofile / projectmembership_set модели пользователя.
    fresh = user
    try:
        pk = getattr(user, 'pk', None)
        if pk:
            model = type(user)
            if not hasattr(model, 'objects'):
                model = type(getattr(user, '_wrapped', user))
            if hasattr(model, 'objects'):
                fresh = model.objects.filter(pk=pk).first() or user
    except Exception:  # noqa: BLE001 — снимок прав не должен ломать ключ
        logger.warning('S-32: не удалось перечитать пользователя #%s', getattr(user, 'pk', None))
    data['is_superuser'] = bool(getattr(fresh, 'is_superuser', False))
    data['is_active'] = bool(getattr(fresh, 'is_active', True))
    data['is_authenticated'] = bool(getattr(fresh, 'is_authenticated', False))
    profile = getattr(fresh, 'userprofile', None)
    if profile is not None:
        data['role'] = profile.role
        data['company_id'] = profile.company_id
        if profile.pk:
            data['allowed_section_ids'] = sorted(
                str(pk) for pk in profile.allowed_sections.values_list('pk', flat=True)
            )
    if getattr(fresh, 'pk', None):
        try:
            data['memberships'] = [
                [int(pid), str(role)]
                for pid, role in sorted(
                    fresh.projectmembership_set.all()
                    .values_list('project_id', 'role_in_project')
                )
            ]
        except Exception:  # noqa: BLE001 — снимок прав не должен ломать ключ
            logger.warning('S-32: не удалось прочитать членство пользователя #%s', getattr(user, 'pk', None))
    return canonical_sha256(data)


def corpus_snapshot_hash(fragments: Iterable, parsed_text: str | None = None) -> str:
    """Хэш фактического снимка корпуса: фрагменты (текст/мета) + текст версии."""
    items = []
    for fragment in fragments or ():
        items.append({
            'index': int(fragment.index),
            'source_type': fragment.source_type or '',
            'chunk_id': int(fragment.chunk_id),
            'text_sha256': sha256_text(fragment.text or ''),
            'document_title': fragment.document_title or '',
            'norm_document': fragment.norm_document or '',
            'norm_clause': fragment.norm_clause or '',
            'norm_revision': fragment.norm_revision or '',
            'section': fragment.section or '',
            'page_from': fragment.page_from,
            'page_to': fragment.page_to,
            'ocr_confidence': (
                None if fragment.ocr_confidence is None
                else round(float(fragment.ocr_confidence), 6)
            ),
        })
    return canonical_sha256({
        'fragments': items,
        'parsed_text_sha256': None if parsed_text is None else sha256_text(parsed_text),
    })


def issue_input_hash(task) -> str:
    """Хэш входа-вопроса: замечание, его текст, документ и версия задачи."""
    issue = task.issue if getattr(task, 'issue_id', None) else None
    question = ((getattr(issue, 'description', '') or '').strip()) if issue is not None else ''
    return canonical_sha256({
        'issue_id': getattr(issue, 'pk', None),
        'question': question,
        'document_id': getattr(task, 'document_id', None),
        'version_id': getattr(task, 'version_id', None),
    })


def version_hash(task) -> str:
    """Хэш редакции версии документа задачи."""
    version = getattr(task, 'version', None) if getattr(task, 'version_id', None) else None
    if version is None:
        return canonical_sha256({'version_id': getattr(task, 'version_id', None)})
    return canonical_sha256({
        'version_id': version.pk,
        'version_number': getattr(version, 'version_number', None),
        'file_hash': getattr(version, 'file_hash', '') or '',
        'document_id': getattr(task, 'document_id', None),
    })


def skill_snapshot_hash(skill, step=None) -> str:
    """Хэш снимка версии скилла (статус утверждения + шаги) и выбранного шага."""
    steps = []
    if getattr(skill, 'pk', None):
        for s in skill.steps.all().order_by('order', 'step_id'):
            steps.append({
                'step_id': s.step_id or '',
                'order': s.order,
                'kind': s.kind or '',
                'action': s.action or '',
                'prompt_ref': s.prompt_ref or '',
                'tools': list(s.tools or []),
                'requires_citations': bool(s.requires_citations),
                'description': s.description or '',
            })
    payload: dict[str, Any] = {
        'skill_id': skill.pk,
        'code': skill.code or '',
        'version': skill.version,
        'status': str(skill.status or ''),
        'steps': steps,
    }
    if step is not None:
        payload['selected_step'] = {
            'pk': step.pk,
            'step_id': step.step_id or '',
            'kind': step.kind or '',
            'action': step.action or '',
            'prompt_ref': step.prompt_ref or '',
            'description': step.description or '',
            'tools': list(step.tools or []),
            'requires_citations': bool(step.requires_citations),
        }
    return canonical_sha256(payload)


# --------------------------------------------------------------------------
# Generation-токены
# --------------------------------------------------------------------------

def current_generations(names: Iterable[str]) -> tuple[tuple[str, str], ...]:
    """Текущие токены поколений для имён (отсутствующее имя → '')."""
    wanted = sorted({str(name) for name in names if name})
    if not wanted:
        return ()
    rows = dict(
        CacheGeneration.objects.filter(name__in=wanted).values_list('name', 'token')
    )
    return tuple((name, rows.get(name, '')) for name in wanted)


def bump_generation(name: str) -> str:
    """Новый токен поколения области; возвращает токен ('' при сбое)."""
    name = (name or '').strip()
    if not name:
        return ''
    token = uuid.uuid4().hex
    now = timezone.now()
    try:
        updated = CacheGeneration.objects.filter(name=name).update(
            token=token, updated_at=now,
        )
        if not updated:
            try:
                with transaction.atomic():
                    CacheGeneration.objects.create(name=name, token=token)
            except IntegrityError:
                CacheGeneration.objects.filter(name=name).update(
                    token=token, updated_at=now,
                )
        return token
    except Exception:  # noqa: BLE001 — токен не должен ломать бизнес-операцию
        logger.exception('S-32: не удалось обновить поколение кэша %r', name)
        return ''


def _bump(*names: str) -> None:
    for name in names:
        bump_generation(name)


# --------------------------------------------------------------------------
# Чтение/запись записей
# --------------------------------------------------------------------------

def cache_ttl_seconds(ttl_seconds: int | None = None) -> int:
    """TTL записи: явный аргумент → настройка → значение по умолчанию."""
    if ttl_seconds is not None:
        return max(1, int(ttl_seconds))
    value = getattr(settings, 'INSTITUTE_CACHE_TTL_SECONDS', DEFAULT_TTL_SECONDS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return DEFAULT_TTL_SECONDS
    return value


def get_cached(key: str, *, now=None) -> dict | None:
    """Прочитать безопасный payload по ключу; истёкшая запись удаляется → None."""
    if not key:
        return None
    entry = VerificationCacheEntry.objects.filter(key=key).first()
    if entry is None:
        return None
    now = now or timezone.now()
    if entry.expires_at <= now:
        VerificationCacheEntry.objects.filter(pk=entry.pk, expires_at__lte=now).delete()
        return None
    updated = VerificationCacheEntry.objects.filter(
        pk=entry.pk, expires_at__gt=now,
    ).update(hit_count=F('hit_count') + 1, last_hit_at=now)
    if not updated:
        return None
    payload = entry.payload
    return dict(payload) if isinstance(payload, dict) else None


def store_cached(
    key: str,
    payload: dict,
    *,
    kind: str = 'generic',
    company_id: int | None = None,
    project_id: int | None = None,
    document_id: int | None = None,
    issue_id: int | None = None,
    skill_id: int | None = None,
    position_id: int | None = None,
    access_scope: str = '',
    ttl_seconds: int | None = None,
    now=None,
) -> VerificationCacheEntry:
    """Атомарно записать/перезаписать запись кэша (upsert по уникальному ключу).

    Гонка двух писателей одного ключа безопасна: PostgreSQL
    ``INSERT ... ON CONFLICT (key) DO UPDATE`` — одна строка, последний
    писатель выигрывает; payload детерминирован для одного ключа.
    """
    if not key:
        raise ValueError('S-32: пустой ключ кэша')
    if not isinstance(payload, dict):
        raise TypeError('S-32: payload кэша должен быть JSON-объектом')
    now = now or timezone.now()
    ttl = cache_ttl_seconds(ttl_seconds)
    entry = VerificationCacheEntry(
        key=key,
        kind=(kind or 'generic')[:32],
        company_id=company_id,
        project_id=project_id,
        document_id=document_id,
        issue_id=issue_id,
        skill_id=skill_id,
        position_id=position_id,
        access_scope=(access_scope or '')[:64],
        payload=payload,
        expires_at=now + timedelta(seconds=ttl),
    )
    VerificationCacheEntry.objects.bulk_create(
        [entry],
        update_conflicts=True,
        unique_fields=['key'],
        update_fields=[
            'kind', 'company_id', 'project_id', 'document_id', 'issue_id',
            'skill_id', 'position_id', 'access_scope', 'payload', 'expires_at',
            'created_at', 'hit_count', 'last_hit_at',
        ],
    )
    return entry


def get_or_compute(
    key: str,
    compute: Callable[[], dict],
    *,
    authorize: Callable[[], Any] | None = None,
    cacheable: Callable[[Any], bool] | None = None,
    kind: str = 'generic',
    company_id: int | None = None,
    project_id: int | None = None,
    document_id: int | None = None,
    issue_id: int | None = None,
    skill_id: int | None = None,
    position_id: int | None = None,
    access_scope: str = '',
    ttl_seconds: int | None = None,
    now=None,
    on_hit: Callable[[dict], Any] | None = None,
) -> Any:
    """Публичный get-or-compute: права → кэш → callback → (условная) запись.

    - ``authorize`` вызывается ВСЕГДА до чтения кэша (в т.ч. на хите): хит не
      обходит проверку прав. Исключение из ``authorize`` = отказ, кэш не читается.
    - ``cacheable(result)`` решает, можно ли сохранять результат; по умолчанию
      (``None``) НЕ сохраняется — безопасно по умолчанию (неуспешные/сырые/
      рукописные ответы не кэшируются без явного разрешения).
    - ``on_hit(payload)`` — явная фиксация хита в трассе вызывающего.
    - Ключ должен быть построен из актуальных входов вызывающим (см.
      ``build_*_cache_inputs`` + ``canonical_cache_key``).
    """
    if not callable(compute):
        raise TypeError('get_or_compute: compute должен быть callable')
    if authorize is not None:
        authorize()
    cached = get_cached(key, now=now)
    if cached is not None:
        if on_hit is not None:
            on_hit(cached)
        return cached
    result = compute()
    if cacheable is not None and cacheable(result):
        if not isinstance(result, dict):
            raise TypeError('get_or_compute: кэшируемый результат должен быть JSON-объектом')
        store_cached(
            key, result, kind=kind, company_id=company_id, project_id=project_id,
            document_id=document_id, issue_id=issue_id, skill_id=skill_id,
            position_id=position_id, access_scope=access_scope,
            ttl_seconds=ttl_seconds, now=now,
        )
    return result


def purge_expired(*, now=None) -> int:
    """Удалить истёкшие записи; возвращает число удалённых."""
    now = now or timezone.now()
    return VerificationCacheEntry.objects.filter(expires_at__lte=now).delete()[0]


# --------------------------------------------------------------------------
# Явная инвалидация по областям
# --------------------------------------------------------------------------

def _delete_entries(**filters) -> int:
    qs = VerificationCacheEntry.objects.all()
    if filters:
        qs = qs.filter(**filters)
    return qs.delete()[0]


def invalidate_for_company(company_id: int | None) -> int:
    if company_id is None:
        return 0
    _bump(f'company:{company_id}')
    return _delete_entries(company_id=company_id)


def invalidate_for_project(project_id: int | None) -> int:
    if project_id is None:
        return 0
    _bump(f'project:{project_id}')
    return _delete_entries(project_id=project_id)


def invalidate_for_document(document_id: int | None, *, project_id: int | None = None) -> int:
    if document_id is None:
        return 0
    names = [f'document:{document_id}']
    if project_id is not None:
        names.append(f'project:{project_id}')
    _bump(*names)
    qs = VerificationCacheEntry.objects.filter(document_id=document_id)
    if project_id is not None:
        qs = VerificationCacheEntry.objects.filter(
            Q(document_id=document_id) | Q(project_id=project_id)
        )
    return qs.delete()[0]


def invalidate_for_issue(issue_id: int | None) -> int:
    if issue_id is None:
        return 0
    _bump(f'issue:{issue_id}')
    return _delete_entries(issue_id=issue_id)


def invalidate_for_skill(skill_id: int | None) -> int:
    if skill_id is None:
        return 0
    _bump(f'skill:{skill_id}')
    return _delete_entries(skill_id=skill_id)


def invalidate_for_position(position_id: int | None) -> int:
    if position_id is None:
        return 0
    _bump(f'position:{position_id}')
    return _delete_entries(position_id=position_id)


def invalidate_for_grant(position_id: int | None, skill_id: int | None) -> int:
    names = []
    if position_id is not None:
        names.append(f'position:{position_id}')
    if skill_id is not None:
        names.append(f'skill:{skill_id}')
    _bump(*names)
    q = Q()
    if position_id is not None:
        q |= Q(position_id=position_id)
    if skill_id is not None:
        q |= Q(skill_id=skill_id)
    if not q:
        return 0
    return VerificationCacheEntry.objects.filter(q).delete()[0]


def invalidate_for_access(company_id: int | None = None) -> int:
    """Права/членство/роль: новый access-токен + удаление записей компании."""
    _bump(GENERATION_ACCESS)
    if company_id is None:
        return _delete_entries()
    return VerificationCacheEntry.objects.filter(
        Q(company_id=company_id) | Q(company_id__isnull=True)
    ).delete()[0]


def invalidate_for_internal_corpus() -> int:
    """Изменение внутреннего корпуса (InternalChunk) — общий для всех."""
    _bump(GENERATION_INTERNAL_CORPUS)
    return 0


def invalidate_all() -> int:
    """Полный сброс: новый access-токен + удаление всех записей."""
    _bump(GENERATION_ACCESS)
    return _delete_entries()


# --------------------------------------------------------------------------
# Сборка ключевых входов из контекста сборщика/верификатора
# --------------------------------------------------------------------------

def _scope_generations(
    *, company_id, project_id, skill_id, position_id, issue_id, document_id,
) -> tuple[tuple[str, str], ...]:
    names = [GENERATION_ACCESS, GENERATION_INTERNAL_CORPUS]
    if company_id is not None:
        names.append(f'company:{company_id}')
    if project_id is not None:
        names.append(f'project:{project_id}')
    if skill_id is not None:
        names.append(f'skill:{skill_id}')
    if position_id is not None:
        names.append(f'position:{position_id}')
    if issue_id is not None:
        names.append(f'issue:{issue_id}')
    if document_id is not None:
        names.append(f'document:{document_id}')
    return current_generations(names)


def build_collector_cache_inputs(
    task,
    *,
    position,
    skill,
    step,
    model: str,
    company_id: int | None,
    project_id: int | None,
    user,
    fragments,
    parsed_text: str | None,
    prompt_version: str,
    prompt_hash: str,
) -> CacheKeyInputs:
    """Входы ключа сборщика: фактические входы, версии, права, поколения."""
    access_scope = access_scope_for_user(user)
    return CacheKeyInputs(
        kind='collector',
        company_id=company_id,
        project_id=project_id,
        access_scope=access_scope,
        corpus_snapshot_hash=corpus_snapshot_hash(fragments, parsed_text),
        input_hash=issue_input_hash(task),
        version_id=getattr(task, 'version_id', None),
        version_hash=version_hash(task),
        issue_id=getattr(task, 'issue_id', None),
        document_id=getattr(task, 'document_id', None),
        skill_id=skill.pk,
        skill_code=skill.code or '',
        skill_version=skill.version,
        skill_snapshot_hash=skill_snapshot_hash(skill, step),
        step_id=step.step_id or '',
        prompt_version=prompt_version or '',
        prompt_hash=prompt_hash or '',
        model=(model or '').strip(),
        position_id=position.pk,
        generations=_scope_generations(
            company_id=company_id, project_id=project_id, skill_id=skill.pk,
            position_id=position.pk, issue_id=getattr(task, 'issue_id', None),
            document_id=getattr(task, 'document_id', None),
        ),
    )


def build_verifier_cache_inputs(
    task,
    *,
    config,
    fragments,
    parsed_text: str | None,
    prompt_version: str,
    prompt_hash: str,
    user,
) -> CacheKeyInputs:
    """Входы ключа верификатора: чистая инструкция, модель, снимок корпуса."""
    from institute.domain.services.evidence import task_scope

    company_id, project_id = task_scope(task)
    access_scope = access_scope_for_user(user)
    position = config.position
    skill = config.skill
    step = config.step
    return CacheKeyInputs(
        kind='verifier',
        company_id=company_id,
        project_id=project_id,
        access_scope=access_scope,
        corpus_snapshot_hash=corpus_snapshot_hash(fragments, parsed_text),
        input_hash=issue_input_hash(task),
        version_id=getattr(task, 'version_id', None),
        version_hash=version_hash(task),
        issue_id=getattr(task, 'issue_id', None),
        document_id=getattr(task, 'document_id', None),
        skill_id=skill.pk,
        skill_code=skill.code or '',
        skill_version=skill.version,
        skill_snapshot_hash=skill_snapshot_hash(skill, step),
        step_id=step.step_id or '',
        prompt_version=prompt_version or '',
        prompt_hash=prompt_hash or '',
        model=(config.model or '').strip(),
        position_id=position.pk,
        generations=_scope_generations(
            company_id=company_id, project_id=project_id, skill_id=skill.pk,
            position_id=position.pk, issue_id=getattr(task, 'issue_id', None),
            document_id=getattr(task, 'document_id', None),
        ),
    )


__all__ = [
    'CacheKeyInputs',
    'DEFAULT_TTL_SECONDS',
    'GENERATION_ACCESS',
    'GENERATION_INTERNAL_CORPUS',
    'KEY_VERSION',
    'access_scope_for_user',
    'build_collector_cache_inputs',
    'build_verifier_cache_inputs',
    'bump_generation',
    'cache_ttl_seconds',
    'canonical_cache_key',
    'canonical_json',
    'canonical_sha256',
    'corpus_snapshot_hash',
    'current_generations',
    'get_cached',
    'get_or_compute',
    'invalidate_all',
    'invalidate_for_access',
    'invalidate_for_company',
    'invalidate_for_document',
    'invalidate_for_grant',
    'invalidate_for_internal_corpus',
    'invalidate_for_issue',
    'invalidate_for_position',
    'invalidate_for_project',
    'invalidate_for_skill',
    'issue_input_hash',
    'purge_expired',
    'sha256_text',
    'skill_snapshot_hash',
    'store_cached',
    'version_hash',
]
