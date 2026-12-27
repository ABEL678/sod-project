"""Нативные страницы «Выдачи и аттестация навыков» института (волна 5).

Управление выдачами и аттестацией навыков вынесено из Django-админки в
собственный интерфейс СОД (Bootstrap, как страницы института):

- ``GET /institute/grants/`` — список SkillGrant: фильтры (должность/код,
  навык/код, статус, поиск), счётчики по статусам, пагинация; по умолчанию
  показаны все статусы;
- ``GET /institute/skills/`` — каталог всех навыков (258 v2 + старые записи
  Skill): код/дисциплина/стадия/функция/должность-держатель/версия/статус/
  владелец/eval_ref/активные выдачи, фильтры и счётчики, форма выдачи
  навыка должности и «Одобрить версию» для черновиков;
- ``GET /institute/skills/<code>/`` — карточка навыка (read-only): содержимое
  исследовательской карточки v2 (``research_cards_v2``) + версии Skill и
  фактические выдачи/аттестации по должностям своей компании;
- ``POST /institute/skills/<pk>/approve/`` — ``registry.approve_skill``;
- ``POST /institute/grants/issue/`` — ``registry.issue_grant`` (pending);
- ``POST /institute/grants/<pk>/attest/`` — ``registry.attest_grant``;
- ``POST /institute/grants/<pk>/suspend/`` — ``attestation_core.suspend_grant``;
- ``POST /institute/grants/<pk>/revoke/`` — ``registry.revoke_grant``.

Права: просмотр — как у панелей института (гейт ``AI_CHECKS_ENABLED`` →
404, ``login_required`` → 302, ``ensure_panel_access`` → 403); действия —
только ``access.can_manage_skill_registry`` (staff + право управления
аттестацией), иначе POST → 403. Область действия — своя компания:
выдача проверяет ``ensure_position_scope``, аттестация/приостановка/отзыв —
``ensure_grant_scope`` (как S-35; чужая компания → 403, superuser — любая).
Чтение выдач и выбор должностей — только по должностям своей компании
(``PositionEmployment``; superuser — все). Skill — общий реестр института
(компании не принадлежит): версии навыков и «Одобрить версию» глобальны.
Все записи идут через доменные сервисы: инварианты И6 и журнал аттестации
сохраняются (issue → ``grant_issued``, attest → ``grant_activated`` + ``grant_revoked``
по замещённым, suspend → ``grant_suspended``, revoke → ``grant_revoked``;
актор и компания должности — в событии). После действия — PRG-редирект
с сообщением (``django.contrib.messages``), исходные данные не теряются.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from institute.domain import access
from institute.domain import agent_skills as matrix
from institute.domain.models import (
    GrantStatus,
    Position,
    Skill,
    SkillGrant,
    SkillStatus,
)
from institute.domain.position_aliases import position_code_variants
from institute.domain.position_aliases import canonical_position_code
from institute.domain.services import registry
from institute.domain.services.attestation_core import (
    ensure_grant_scope,
    ensure_position_scope,
    suspend_grant,
)
from institute.domain.violations import InvariantViolation
from institute.views import _gated
from institute.views_skill_detail import skill_detail

__all__ = [
    'skill_grant_list', 'skill_list', 'skill_detail', 'skill_approve',
    'grant_issue', 'grant_attest', 'grant_suspend', 'grant_revoke',
]

GRANTS_PAGE_SIZE = 25
SKILLS_PAGE_SIZE = 25

_GRANT_STATUS_VALUES = {value for value, _ in GrantStatus.choices}
_SKILL_STATUS_VALUES = {value for value, _ in SkillStatus.choices}
_MANAGE_ERRORS = (ValidationError, ValueError, InvariantViolation)


def _actor(user) -> str:
    """Человек-актор для granted_by/attested_by/revoked_by."""
    full_name = (user.get_full_name() or '').strip()
    return full_name or user.get_username()


def _error_text(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return '; '.join(str(item) for item in exc.messages)
    return str(exc)


def _post_int(request, name: str) -> int | None:
    try:
        return int((request.POST.get(name) or '').strip())
    except (TypeError, ValueError):
        return None


def _clean_grant_filters(params) -> dict:
    return {
        'position': (params.get('position') or '').strip()[:120],
        'skill': (params.get('skill') or '').strip()[:120],
        'status': (
            (params.get('status') or '').strip()
            if (params.get('status') or '').strip() in _GRANT_STATUS_VALUES
            else ''
        ),
        'q': (params.get('q') or '').strip()[:200],
    }


def _clean_skill_filters(params) -> dict:
    stage = (params.get('stage') or '').strip()
    function = (params.get('function') or '').strip()
    catalog = (params.get('catalog') or '').strip()
    return {
        'q': (params.get('q') or '').strip()[:200],
        'status': (
            (params.get('status') or '').strip()
            if (params.get('status') or '').strip() in _SKILL_STATUS_VALUES
            else ''
        ),
        'discipline': (params.get('discipline') or '').strip()[:40],
        'stage': stage if stage in matrix.STAGES else '',
        'function': function if function in matrix.FUNCTION_TITLES else '',
        'position': (params.get('position') or '').strip()[:120],
        'catalog': catalog if catalog in ('v2', 'legacy') else '',
    }


def _page_prefix(filters: dict) -> str:
    query = urlencode({key: value for key, value in filters.items() if value})
    return f'?{query}&' if query else '?'


def _grant_list_url(*, position: str = '', skill: str = '') -> str:
    base = reverse('institute:skill_grant_list')
    query = urlencode({
        key: value for key, value in {'position': position, 'skill': skill}.items()
        if value
    })
    return f'{base}?{query}' if query else base


def _grant_counts(user) -> list[dict]:
    raw = {
        row['status']: row['n']
        for row in access.accessible_skill_grants(user)
        .values('status').annotate(n=Count('id'))
    }
    return [
        {'code': code, 'label': label, 'count': raw.get(code, 0)}
        for code, label in GrantStatus.choices
    ]


def _skill_counts() -> dict:
    raw = {
        row['status']: row['n']
        for row in Skill.objects.values('status').annotate(n=Count('id'))
    }
    return {code: raw.get(code, 0) for code in _SKILL_STATUS_VALUES}


def _skill_holder_map(user) -> dict[str, list[str]]:
    """Должности-держатели навыка: матрица v2 + фактические выдачи своей компании."""
    holders: dict[str, list[str]] = {}
    for spec in matrix.SKILLS:
        items = []
        for pos in spec.positions:
            pos_spec = matrix.POSITION_BY_CODE.get(pos)
            items.append(f'{pos_spec.title} ({pos})' if pos_spec else pos)
        holders[spec.code] = items
    rows = (
        access.accessible_skill_grants(user)
        .values_list('skill__code', 'position__code', 'position__title')
        .distinct()
    )
    for skill_code, pos_code, pos_title in rows:
        items = holders.setdefault(skill_code, [])
        label = f'{pos_title} ({pos_code})'
        if label not in items:
            items.append(label)
    return holders


def _skill_codes_for_position(user, query: str) -> set[str]:
    """Коды навыков, у которых должность-держатель совпадает с запросом.

    Учитываются должности матрицы (slug и алиасы прод-кодов, название) и
    фактические выдачи по доступным пользователю должностям (своя компания).
    """
    needle = query.strip().lower()
    if not needle:
        return set()
    canonical = canonical_position_code(query)
    codes: set[str] = set()
    for spec in matrix.SKILLS:
        for pos in spec.positions:
            pos_spec = matrix.POSITION_BY_CODE.get(pos)
            if pos_spec is None:
                continue
            if (
                canonical == pos or needle == pos.lower()
                or needle in pos.lower()
                or needle in pos_spec.title.lower()
                or canonical.lower() in pos_spec.title.lower()
            ):
                codes.add(spec.code)
                break
    granted = (
        access.accessible_skill_grants(user)
        .filter(
            Q(position__code__icontains=query)
            | Q(position__title__icontains=query),
        )
        .values_list('skill__code', flat=True)
    )
    codes.update(granted)
    return codes


# --------------------------------------------------------------------------
# GET: списки
# --------------------------------------------------------------------------

@_gated
@require_GET
def skill_grant_list(request):
    """``GET /institute/grants/`` — выдачи навыков своей компании (все статусы)."""
    access.ensure_panel_access(request.user)
    filters = _clean_grant_filters(request.GET)
    qs = access.accessible_skill_grants(request.user).select_related(
        'position', 'skill',
    )
    if filters['position']:
        codes = position_code_variants(filters['position'])
        condition = (
            Q(position__code__icontains=filters['position'])
            | Q(position__title__icontains=filters['position'])
        )
        if codes:
            condition |= Q(position__code__in=codes)
        qs = qs.filter(condition)
    if filters['skill']:
        qs = qs.filter(
            Q(skill__code__icontains=filters['skill'])
            | Q(skill__title__icontains=filters['skill'])
        )
    if filters['status']:
        qs = qs.filter(status=filters['status'])
    if filters['q']:
        query = filters['q']
        qs = qs.filter(
            Q(position__code__icontains=query)
            | Q(position__title__icontains=query)
            | Q(skill__code__icontains=query)
            | Q(skill__title__icontains=query)
            | Q(granted_by__icontains=query)
            | Q(attested_by__icontains=query)
            | Q(attestation_ref__icontains=query)
            | Q(eval_ref__icontains=query)
        )
    qs = qs.order_by('-granted_at', '-pk')
    page_obj = Paginator(qs, GRANTS_PAGE_SIZE).get_page(request.GET.get('page'))
    status_counts = _grant_counts(request.user)
    context = {
        'page_obj': page_obj,
        'grants': page_obj.object_list,
        'total_count': page_obj.paginator.count,
        'filters': filters,
        'page_prefix': _page_prefix(filters),
        'status_choices': list(GrantStatus.choices),
        'status_counts': status_counts,
        'grants_total': sum(item['count'] for item in status_counts),
        'has_filters': any(filters.values()),
        'can_manage': access.can_manage_skill_registry(request.user),
        'skill_list_url': reverse('institute:skill_list'),
    }
    return render(request, 'institute/skill_grant_list.html', context)


@_gated
@require_GET
def skill_list(request):
    """``GET /institute/skills/`` — каталог всех навыков (264 записи Skill).

    Показывает все версии навыков реестра (258 v2 из матрицы + старые записи
    вне матрицы), с фильтрами по дисциплине/стадии/функции/статусу/каталогу
    (v2/старые)/должности-держателю и поиском; счётчики по статусам и стадиям;
    в строке — должность-держатель и ссылка на карточку навыка (``skill_detail``).
    """
    access.ensure_panel_access(request.user)
    filters = _clean_skill_filters(request.GET)
    # Skill — общий реестр института (без компании); счётчики выдач — по
    # должностям своей компании (superuser — все).
    grant_scope = Q(grants__position__in=access.accessible_institute_positions(
        request.user,
    ))
    qs = Skill.objects.annotate(
        active_grants=Count(
            'grants',
            filter=grant_scope & Q(grants__status=GrantStatus.ACTIVE),
            distinct=True,
        ),
        pending_grants=Count(
            'grants',
            filter=grant_scope & Q(grants__status=GrantStatus.PENDING),
            distinct=True,
        ),
    )
    if filters['q']:
        query = filters['q']
        qs = qs.filter(
            Q(code__icontains=query) | Q(title__icontains=query)
            | Q(owner__icontains=query) | Q(eval_ref__icontains=query)
        )
    if filters['status']:
        qs = qs.filter(status=filters['status'])
    if filters['discipline'] or filters['stage'] or filters['function']:
        allowed_codes = [
            spec.code for spec in matrix.SKILLS
            if (not filters['discipline'] or spec.discipline == filters['discipline'])
            and (not filters['stage'] or spec.stage == filters['stage'])
            and (not filters['function'] or spec.function == filters['function'])
        ]
        qs = qs.filter(code__in=allowed_codes) if allowed_codes else qs.none()
    if filters['catalog'] == 'v2':
        qs = qs.filter(code__in=list(matrix.SKILL_CODES))
    elif filters['catalog'] == 'legacy':
        qs = qs.exclude(code__in=list(matrix.SKILL_CODES))
    if filters['position']:
        position_codes = _skill_codes_for_position(request.user, filters['position'])
        qs = qs.filter(code__in=list(position_codes)) if position_codes else qs.none()
    qs = qs.order_by('code', '-version', '-pk')
    page_obj = Paginator(qs, SKILLS_PAGE_SIZE).get_page(request.GET.get('page'))
    holders = _skill_holder_map(request.user)
    rows = []
    for skill in page_obj.object_list:
        spec = matrix.SKILL_BY_CODE.get(skill.code)
        rows.append({
            'skill': skill,
            'in_matrix': spec is not None,
            'discipline': spec.discipline if spec else '',
            'stage_label': matrix.STAGE_LABELS.get(spec.stage, '') if spec else '',
            'function_title': (
                matrix.FUNCTION_TITLES.get(spec.function, '') if spec else ''
            ),
            'holders': holders.get(skill.code, []),
            'detail_url': reverse('institute:skill_detail', kwargs={'code': skill.code}),
            'grants_url': _grant_list_url(skill=skill.code),
        })
    all_codes = list(Skill.objects.values_list('code', flat=True))
    v2_total = sum(1 for item_code in all_codes if item_code in matrix.SKILL_BY_CODE)
    legacy_total = len(all_codes) - v2_total
    stage_counter = {code: 0 for code in matrix.STAGES}
    for item_code in all_codes:
        spec = matrix.SKILL_BY_CODE.get(item_code)
        if spec is not None and spec.stage in stage_counter:
            stage_counter[spec.stage] += 1
    can_manage = access.can_manage_skill_registry(request.user)
    approved_skills = (
        Skill.objects.filter(status=SkillStatus.APPROVED)
        .order_by('code', '-version', '-pk')
        if can_manage else Skill.objects.none()
    )
    positions = (
        access.accessible_institute_positions(request.user).order_by('code', 'pk')
        if can_manage
        else Position.objects.none()
    )
    context = {
        'page_obj': page_obj,
        'rows': rows,
        'total_count': page_obj.paginator.count,
        'filters': filters,
        'page_prefix': _page_prefix(filters),
        'has_filters': any(filters.values()),
        'status_choices': list(SkillStatus.choices),
        'skill_status_counts': _skill_counts(),
        'skills_total': Skill.objects.count(),
        'v2_total': v2_total,
        'legacy_total': legacy_total,
        'stage_counter_rows': [
            {'code': code, 'label': matrix.STAGE_LABELS[code], 'count': stage_counter[code]}
            for code in matrix.STAGES
        ],
        'catalog_choices': [
            {'code': '', 'label': f'Все навыки ({len(all_codes)})'},
            {'code': 'v2', 'label': f'Новые v2 — матрица ({v2_total})'},
            {'code': 'legacy', 'label': f'Старые, без карточки v2 ({legacy_total})'},
        ],
        'discipline_choices': [
            {'code': item.code, 'title': item.title} for item in matrix.DISCIPLINES
        ],
        'stage_choices': [
            {'code': code, 'label': matrix.STAGE_LABELS[code]}
            for code in matrix.STAGES
        ],
        'function_choices': [
            {'code': code, 'title': title}
            for code, title in matrix.FUNCTION_TITLES.items()
        ],
        'can_manage': can_manage,
        'approved_skills': approved_skills,
        'positions': positions,
        'skills_url': reverse('institute:skill_list'),
        'grants_url': reverse('institute:skill_grant_list'),
    }
    return render(request, 'institute/skill_list.html', context)


# --------------------------------------------------------------------------
# POST: действия администратора института (staff + право аттестации)
# --------------------------------------------------------------------------

@_gated
@require_POST
def skill_approve(request, pk: int):
    """«Одобрить версию»: draft → approved через ``registry.approve_skill``."""
    access.ensure_panel_access(request.user)
    access.ensure_manage_skill_registry(request.user)
    skill = get_object_or_404(Skill, pk=pk)
    eval_ref = (request.POST.get('eval_ref') or '').strip()[:255]
    try:
        if skill.status != SkillStatus.DRAFT:
            raise ValidationError('Утвердить можно только черновик версии навыка.')
        registry.approve_skill(skill, eval_ref=eval_ref or None)
    except _MANAGE_ERRORS as exc:
        messages.error(
            request,
            f'Не удалось одобрить версию {skill.code} v{skill.version}: '
            f'{_error_text(exc)}',
        )
    else:
        messages.success(
            request,
            f'Версия навыка {skill.code} v{skill.version} утверждена '
            f'(eval_ref: {skill.eval_ref or "—"}).',
        )
    return redirect(f'{reverse("institute:skill_list")}?{urlencode({"q": skill.code})}')


@_gated
@require_POST
def grant_issue(request):
    """«Выдать навык должности»: ``registry.issue_grant`` (pending)."""
    access.ensure_panel_access(request.user)
    access.ensure_manage_skill_registry(request.user)
    position_id = _post_int(request, 'position')
    skill_id = _post_int(request, 'skill')
    owner = (request.POST.get('owner') or '').strip()[:255]
    position = Position.objects.filter(pk=position_id).first() if position_id else None
    skill = Skill.objects.filter(pk=skill_id).first() if skill_id else None
    try:
        if position is None:
            raise ValidationError('Выберите должность из реестра (Position).')
        # S-35: выдавать можно только должности своей компании (superuser — любой).
        ensure_position_scope(request.user, position)
        if skill is None:
            raise ValidationError('Выберите версию навыка (Skill).')
        grant = registry.issue_grant(
            position=position,
            skill=skill,
            granted_by=_actor(request.user),
            owner=owner,
            actor=request.user,
        )
    except _MANAGE_ERRORS as exc:
        messages.error(request, f'Не удалось выдать навык: {_error_text(exc)}')
        url = _grant_list_url(
            position=position.code if position else '',
            skill=skill.code if skill else '',
        )
    else:
        messages.success(
            request,
            f'Навык {grant.skill.code} v{grant.skill.version} выдан должности '
            f'{grant.position.code} — выдача #{grant.pk} в статусе pending '
            '(допуск закрыт до аттестации).',
        )
        url = _grant_list_url(position=grant.position.code, skill=grant.skill.code)
    return redirect(url)


@_gated
@require_POST
def grant_attest(request, pk: int):
    """«Аттестовать выдачу»: pending → active через ``registry.attest_grant``."""
    access.ensure_panel_access(request.user)
    access.ensure_manage_skill_registry(request.user)
    grant = get_object_or_404(
        SkillGrant.objects.select_related('position', 'skill'), pk=pk,
    )
    ensure_grant_scope(request.user, grant)
    actor = _actor(request.user)
    attestation_ref = (request.POST.get('attestation_ref') or '').strip()[:255]
    eval_ref = (request.POST.get('eval_ref') or '').strip()[:255] or None
    try:
        if not attestation_ref:
            raise ValidationError(
                'Укажите протокол аттестации (ссылку на протокол).',
            )
        registry.attest_grant(
            grant,
            attested_by=actor,
            attestation_ref=attestation_ref,
            eval_ref=eval_ref,
            actor=request.user,
        )
    except _MANAGE_ERRORS as exc:
        messages.error(
            request,
            f'Не удалось аттестовать выдачу #{grant.pk}: {_error_text(exc)}',
        )
    else:
        grant.refresh_from_db()
        messages.success(
            request,
            f'Выдача #{grant.pk} ({grant.skill.code} v{grant.skill.version} → '
            f'{grant.position.code}) аттестована: статус active, '
            f'протокол {grant.attestation_ref}.',
        )
    return redirect(_grant_list_url(position=grant.position.code, skill=grant.skill.code))


@_gated
@require_POST
def grant_suspend(request, pk: int):
    """«Приостановить выдачу»: active → suspended (нужна новая аттестация)."""
    access.ensure_panel_access(request.user)
    access.ensure_manage_skill_registry(request.user)
    grant = get_object_or_404(
        SkillGrant.objects.select_related('position', 'skill'), pk=pk,
    )
    ensure_grant_scope(request.user, grant)
    reason = (request.POST.get('reason') or '').strip()[:500]
    try:
        if grant.status != GrantStatus.ACTIVE:
            raise ValidationError('Приостановить можно только активную (active) выдачу.')
        if not reason:
            raise ValidationError('Укажите причину приостановки.')
        # Статус перепроверяется под select_for_update внутри сервиса.
        suspend_grant(grant, reason=reason, actor=request.user)
    except _MANAGE_ERRORS as exc:
        messages.error(
            request,
            f'Не удалось приостановить выдачу #{grant.pk}: {_error_text(exc)}',
        )
    else:
        messages.success(
            request,
            f'Выдача #{grant.pk} ({grant.skill.code} v{grant.skill.version} → '
            f'{grant.position.code}) приостановлена: нужна новая аттестация.',
        )
    return redirect(_grant_list_url(position=grant.position.code, skill=grant.skill.code))


@_gated
@require_POST
def grant_revoke(request, pk: int):
    """«Отозвать выдачу»: pending/active/suspended → revoked."""
    access.ensure_panel_access(request.user)
    access.ensure_manage_skill_registry(request.user)
    grant = get_object_or_404(
        SkillGrant.objects.select_related('position', 'skill'), pk=pk,
    )
    ensure_grant_scope(request.user, grant)
    reason = (request.POST.get('reason') or '').strip()[:500]
    try:
        if not reason:
            raise ValidationError('Укажите причину отзыва.')
        registry.revoke_grant(
            grant, by=_actor(request.user), reason=reason, actor=request.user,
        )
    except _MANAGE_ERRORS as exc:
        messages.error(
            request,
            f'Не удалось отозвать выдачу #{grant.pk}: {_error_text(exc)}',
        )
    else:
        messages.success(
            request,
            f'Выдача #{grant.pk} ({grant.skill.code} v{grant.skill.version} → '
            f'{grant.position.code}) отозвана.',
        )
    return redirect(_grant_list_url(position=grant.position.code, skill=grant.skill.code))
