"""Фабрики тестовых объектов реестра института (через сервисы, не в обход).

Все коды/владельцы/оценки — фикстуры тестов; реальные данные пилотных
скиллов ждут D-08/S-43a.
"""

from __future__ import annotations

from decimal import Decimal

from institute.domain import agent_skills as matrix
from institute.domain.models import Skill, SkillGrant, SkillStep
from institute.domain.services import registry

#: S-33: валидный ключ каталога S-35a (набор-фикстура eval-routing-fixture.v1).
EVAL_REF = 'eval-routing-fixture.v1'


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
    if 'steps' not in overrides and overrides.get('code') in matrix.SKILL_BY_CODE:
        steps = skill_step_payload()
        for step in steps:
            if step.get('kind') == 'llm':
                step['tools'] = ['search_project_documents']
        overrides['steps'] = steps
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
    grant = registry.attest_grant(grant, **data)
    # S-33: выдача действующая → фикстура S-35a (EvalRun PASS) на модели
    # должности, иначе маршрутизатор законно заблокирует вызов (fail-closed).
    from institute.tests import routing_fixtures

    routing_fixtures.attest_position_models(position, skill)
    return grant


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


def make_document_fixture():
    """Минимальная пара «документ + версия» и автор (для ReviewTask/Finding)."""
    import uuid

    from django.contrib.auth import get_user_model

    from storage.domain.models import (
        Company,
        Document,
        DocumentVersion,
        Project,
        Section,
    )

    suffix = uuid.uuid4().hex[:10]
    user_model = get_user_model()
    company = Company.objects.create(name=f'Тестовая компания (фикстура) {suffix}')
    user = user_model.objects.create_user(
        f'institute-fixture-author-{suffix}', password='test-only',
    )
    project = Project.objects.create(
        company=company, code=f'P-W1-{suffix}', name='Тестовый проект (фикстура)',
        status='active', created_by=user,
    )
    section = Section.objects.create(
        project=project, code='W1SEC', name='Тестовый раздел (фикстура)', order=1,
    )
    document = Document.objects.create(
        project=project, section=section, code=f'W1-DOC-{suffix}',
        name='Тестовый документ (фикстура)', doc_type='report', created_by=user,
    )
    version = DocumentVersion.objects.create(
        document=document, version_number=1,
        file='documents/institute-test/fixture.pdf', file_size=1,
        file_hash='', comment='', uploaded_by=user,
    )
    return document, version, user


def make_issue(document, version, author, **overrides):
    from issues.models import Issue

    data = dict(
        document=document, version=version, author=author,
        description='Тестовое замечание (фикстура).',
    )
    data.update(overrides)
    return Issue.objects.create(**data)
