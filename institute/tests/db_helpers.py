"""Фабрики тестовых объектов реестра института (через сервисы, не в обход).

Все коды/владельцы/оценки — фикстуры тестов; реальные данные пилотных
скиллов ждут D-08/S-43a.
"""

from __future__ import annotations

from decimal import Decimal

from institute.domain.models import Skill, SkillGrant, SkillStep
from institute.domain.services import registry

EVAL_REF = 'eval://test-fixture/v1'


def position_kwargs(**overrides) -> dict:
    data = dict(
        code='TEST-POS-01',
        title='Тестовая должность (фикстура)',
        department='TEST-DEPT',
        primary_model='test-model-primary',
        fallback_model='test-model-fallback',
        propose_artifacts=['review_findings'],
        tools=[
            'mcp-sod.read', 'mcp-norms.search', 'mcp-office.build',
            'mcp-cad-autocad.read',
        ],
        task_cost_limit=Decimal('100.00'),
        task_time_limit_seconds=3600,
        parallel_tasks=2,
    )
    data.update(overrides)
    return data


def make_position(**overrides):
    return registry.create_position(**position_kwargs(**overrides))


def skill_step_payload() -> list[dict]:
    return [
        {'step_id': 's1', 'kind': 'deterministic', 'action': 'parse_section_index'},
        {
            'step_id': 's2',
            'kind': 'llm',
            'prompt_ref': 'TEST-SKILL-01/s2-v1',
            'tools': ['mcp-norms.search'],
            'requires_citations': True,
        },
    ]


def make_skill(**overrides):
    data = dict(
        code='TEST-SKILL-01',
        title='Тестовый скилл (фикстура)',
        owner='Тестовый Владелец (фикстура)',
        steps=skill_step_payload(),
        description='Тестовое описание (фикстура).',
        changelog='v1: тестовая фикстура.',
    )
    data.update(overrides)
    return registry.create_skill_version(**data)


def make_approved_skill(**overrides):
    eval_ref = overrides.pop('eval_ref', EVAL_REF)
    skill = make_skill(**overrides)
    return registry.approve_skill(skill, eval_ref=eval_ref)


def make_grant(position, skill, **overrides):
    data = dict(granted_by='Тестовый Руководитель (фикстура)', status='pending')
    data.update(overrides)
    return registry.issue_grant(position=position, skill=skill, **data)


def make_active_grant(position, skill, **overrides):
    grant = make_grant(position, skill)
    data = dict(
        attested_by='Тестовый Аттестатор (фикстура)',
        attestation_ref='attestation://test-fixture/v1',
        eval_ref=EVAL_REF,
    )
    data.update(overrides)
    return registry.attest_grant(grant, **data)


def skill_snapshot(skill_id: int) -> dict:
    """Снимок БД-полей версии скилла и её шагов (для проверки неизменности)."""
    skill = Skill.objects.get(pk=skill_id)
    steps = list(
        SkillStep.objects.filter(skill_id=skill_id)
        .order_by('order', 'step_id')
        .values('step_id', 'order', 'kind', 'action', 'prompt_ref', 'tools',
                'requires_citations', 'description')
    )
    return {
        'code': skill.code,
        'version': skill.version,
        'title': skill.title,
        'status': skill.status,
        'owner': skill.owner,
        'description': skill.description,
        'changelog': skill.changelog,
        'eval_ref': skill.eval_ref,
        'inputs': skill.inputs,
        'outputs': skill.outputs,
        'acceptance_criteria': skill.acceptance_criteria,
        'citation_rules': skill.citation_rules,
        'abstention_rules': skill.abstention_rules,
        'steps': steps,
    }


def grant_snapshot(grant_id: int) -> dict:
    grant = SkillGrant.objects.get(pk=grant_id)
    return {
        'position_id': grant.position_id,
        'skill_id': grant.skill_id,
        'status': grant.status,
        'granted_by': grant.granted_by,
        'attested_at': grant.attested_at,
        'attested_by': grant.attested_by,
        'attestation_ref': grant.attestation_ref,
        'eval_ref': grant.eval_ref,
    }
