"""Карточка навыка института (read-only, GET ``/institute/skills/<code>/``).

Вынесено из ``views_grants`` (лимит 800 строк на файл): показывает содержимое
исследовательской карточки v2 (``research_cards_v2``) — purpose, scope,
inputs/outputs, method, checklist, acceptance_criteria, citation_rules/
abstention_rules, norms с пометкой неподтверждённых, examples, gaps, sources,
notes — плюс фактические версии ``Skill`` и выдачи/аттестации по доступным
должностям (своя компания; superuser — все). Для старых навыков без карточки
показывается то, что есть в БД (название/описание/шаги). Код вне карточек и
вне реестра ``Skill`` → 404. Ссылки в шаблоне — только http(s).
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from institute.domain import access
from institute.domain import agent_skills as matrix
from institute.domain import research_cards_v2
from institute.domain.models import Skill
from institute.views import _gated

__all__ = ['skill_detail']


def _grant_list_url(*, position: str = '', skill: str = '') -> str:
    base = reverse('institute:skill_grant_list')
    query = urlencode({
        key: value for key, value in {'position': position, 'skill': skill}.items()
        if value
    })
    return f'{base}?{query}' if query else base


def _safe_url(value) -> str:
    """Только http(s)-ссылки: прочие схемы (javascript: и т.п.) не выводятся."""
    raw = str(value or '').strip()
    return raw if raw.lower().startswith(('http://', 'https://')) else ''


def _as_text_list(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item not in (None, '')]
    if value in (None, ''):
        return []
    return [str(value)]


def _as_rule_list(value) -> list[str]:
    """Правила из JSON-поля Skill (dict или list) → строки для шаблона."""
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            if isinstance(item, (list, tuple)):
                lines.append(f'{key}: ' + '; '.join(str(x) for x in item))
            elif isinstance(item, dict):
                lines.append(
                    f'{key}: ' + '; '.join(f'{k}={v}' for k, v in item.items()),
                )
            elif item not in (None, ''):
                lines.append(f'{key}: {item}')
        return lines
    return _as_text_list(value)


def _norm_unconfirmed(point, verification_status) -> bool:
    """Норма не подтверждена: пустой пункт, TODO или статус «требует проверки»."""
    point_text = str(point or '')
    status_text = str(verification_status or '').lower()
    return (
        not point_text.strip()
        or 'TODO' in point_text.upper()
        or 'требует проверки' in status_text
        or 'не подтвержд' in status_text
    )


def _card_sections(card: dict) -> dict:
    """Нормализовать YAML-карточку исследования для шаблона (кэш не меняем)."""
    norms = []
    for item in card.get('norms') or []:
        if not isinstance(item, dict):
            continue
        point = str(item.get('point') or '')
        status = str(item.get('verification_status') or '')
        norms.append({
            'document': str(item.get('document') or ''),
            'section': str(item.get('section') or ''),
            'point': point or '—',
            'verification_status': status or '—',
            'source_id': str(item.get('source_id') or ''),
            'source_url': _safe_url(item.get('source_url')),
            'note': str(item.get('note') or ''),
            'unconfirmed': _norm_unconfirmed(point, status),
        })
    sources = []
    for item in card.get('sources') or []:
        if not isinstance(item, dict):
            continue
        sources.append({
            'id': str(item.get('id') or ''),
            'title': str(item.get('title') or ''),
            'url': _safe_url(item.get('url')),
            'type_label': str(item.get('type_label') or item.get('type') or ''),
            'license': str(item.get('license') or ''),
            'accessed': str(item.get('accessed') or ''),
            'status_note': str(item.get('status_note') or ''),
        })
    examples = []
    for item in card.get('examples') or []:
        if isinstance(item, dict):
            examples.append({
                'input': str(item.get('input') or ''),
                'expected_result': str(item.get('expected_result') or ''),
            })
        elif item not in (None, ''):
            examples.append({'input': str(item), 'expected_result': ''})
    return {
        'purpose': str(card.get('purpose') or ''),
        'scope_boundaries': str(card.get('scope_boundaries') or ''),
        'inputs': _as_text_list(card.get('inputs')),
        'outputs': _as_text_list(card.get('outputs')),
        'method': _as_text_list(card.get('method')),
        'checklist': _as_text_list(card.get('checklist')),
        'acceptance_criteria': _as_text_list(card.get('acceptance_criteria')),
        'citation_rules': _as_text_list(card.get('citation_rules')),
        'abstention_rules': _as_text_list(card.get('abstention_rules')),
        'tools': _as_text_list(card.get('tools')),
        'gaps': _as_text_list(card.get('gaps')),
        'notes': str(card.get('notes') or ''),
        'readiness': str(card.get('readiness') or ''),
        'needs_owner_review': bool(card.get('needs_owner_review')),
        'content_level': str(card.get('content_level') or ''),
        'generated_at': str(card.get('generated_at') or ''),
        'norms': norms,
        'sources': sources,
        'examples': examples,
    }


@_gated
@require_GET
def skill_detail(request, code: str):
    """``GET /institute/skills/<code>/`` — карточка навыка (read-only).

    Содержимое — исследовательская карточка ``institute/data/research_v2/cards/
    <code>.yaml`` (через ``research_cards_v2.load_cards``) плюс фактические
    версии Skill и выдачи/аттестации по доступным должностям (своя компания;
    superuser — все). Для старых навыков без карточки — то, что есть в БД
    (название/описание/шаги). Код вне карточек и вне реестра Skill → 404.
    """
    access.ensure_panel_access(request.user)
    code = (code or '').strip()[:64]
    card = research_cards_v2.load_cards().get(code) if code else None
    versions = (
        list(
            Skill.objects.filter(code=code)
            .prefetch_related('steps')
            .order_by('-version', '-pk')
        )
        if code else []
    )
    if card is None and not versions:
        raise Http404('Навык не найден.')
    spec = matrix.SKILL_BY_CODE.get(code)
    latest = versions[0] if versions else None
    grants = (
        list(
            access.accessible_skill_grants(request.user)
            .filter(skill__code=code)
            .select_related('position', 'skill')
            .order_by('-granted_at', '-pk')
        )
        if code else []
    )
    holders = []
    seen = set()
    if spec is not None:
        for pos in spec.positions:
            if pos in seen:
                continue
            seen.add(pos)
            pos_spec = matrix.POSITION_BY_CODE.get(pos)
            holders.append({
                'code': pos,
                'title': pos_spec.title if pos_spec else pos,
                'url': (
                    reverse('institute:agent_detail', args=[pos]) if pos_spec else ''
                ),
            })
    elif card is not None:
        for raw_code in card.get('position_codes') or []:
            pos = str(raw_code)
            if pos in seen:
                continue
            seen.add(pos)
            pos_spec = matrix.POSITION_BY_CODE.get(pos)
            holders.append({
                'code': pos,
                'title': pos_spec.title if pos_spec else str(card.get('position') or pos),
                'url': (
                    reverse('institute:agent_detail', args=[pos]) if pos_spec else ''
                ),
            })
    else:
        for grant in grants:
            if grant.position_id in seen:
                continue
            seen.add(grant.position_id)
            holders.append({
                'code': grant.position.code,
                'title': grant.position.title,
                'url': '',
            })
    title = (
        (str(card.get('title') or '') if card else '')
        or (latest.title if latest is not None else '')
        or (spec.title if spec is not None else code)
    )
    discipline = (
        (str(card.get('discipline') or '') if card else '')
        or (spec.discipline if spec is not None else '')
    )
    discipline_title = (
        (str(card.get('discipline_title') or '') if card else '')
        or (
            matrix.DISCIPLINE_BY_CODE[discipline].title
            if discipline in matrix.DISCIPLINE_BY_CODE else ''
        )
    )
    stage_label = (
        (str(card.get('stage_label') or '') if card else '')
        or (matrix.STAGE_LABELS.get(spec.stage, spec.stage) if spec is not None else '')
    )
    function_title = (
        (str(card.get('function_title') or '') if card else '')
        or (
            matrix.FUNCTION_TITLES.get(spec.function, spec.function)
            if spec is not None else ''
        )
    )
    applicability_code = (
        (str(card.get('applicability') or '') if card else '')
        or (spec.applicability if spec is not None else '')
    )
    sections = _card_sections(card) if card else None
    db_content = None
    if latest is not None:
        db_content = {
            'description': latest.description,
            'steps': list(latest.steps.all()),
            'inputs': _as_text_list(latest.inputs),
            'outputs': _as_text_list(latest.outputs),
            'acceptance_criteria': _as_text_list(latest.acceptance_criteria),
            'citation_rules': _as_rule_list(latest.citation_rules),
            'abstention_rules': _as_rule_list(latest.abstention_rules),
            'changelog': latest.changelog,
        }
    context = {
        'code': code,
        'title': title,
        'has_card': card is not None,
        'sections': sections,
        'spec': spec,
        'discipline': discipline,
        'discipline_title': discipline_title,
        'stage_label': stage_label,
        'function_title': function_title,
        'applicability_mark': matrix.APPLICABILITY_MARKS.get(
            applicability_code, applicability_code or '—',
        ),
        'holders': holders,
        'versions': versions,
        'latest': latest,
        'grant_rows': grants,
        'db_content': db_content,
        'skill_list_url': reverse('institute:skill_list'),
        'grants_url': _grant_list_url(skill=code),
    }
    return render(request, 'institute/skill_detail.html', context)
