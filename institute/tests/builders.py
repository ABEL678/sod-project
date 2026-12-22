"""Тестовые фабрики чистых доменных снимков (без БД).

Все имена/владельцы/оценки здесь — фикстуры тестов, а не реальные данные
реестра (D-08/S-43a: пилотные скиллы ждут реальных владельцев и eval_ref).
"""

from __future__ import annotations

from decimal import Decimal

from institute.domain.citation import Citation, compute_fragment_hash
from institute.domain.findings import FindingDraft
from institute.domain.invariants import (
    AgentAction,
    GrantConfig,
    OutboundArtifact,
    PositionConfig,
    SkillConfig,
    SkillStepConfig,
    TaskSubmission,
    ToolCall,
    VerificationConfig,
)

QUOTE = 'Помещение оборудовано системой приточной вентиляции согласно проекту.'
NORM_DOCUMENT = 'СП 60.13330.2020'
NORM_CLAUSE = '7.1.2'
NORM_REVISION = 'ред. 2020'
EVAL_REF = 'eval://test-fixture/v1'


def make_citation(**overrides) -> Citation:
    data = dict(
        quote=QUOTE,
        norm_document=NORM_DOCUMENT,
        norm_clause=NORM_CLAUSE,
        norm_revision=NORM_REVISION,
        page_number=12,
        section='',
        fragment_hash=compute_fragment_hash(QUOTE),
        ocr_confidence=0.97,
    )
    data.update(overrides)
    return Citation(**data)


def make_draft(**overrides) -> FindingDraft:
    data = dict(
        collector_status='confirmed',
        verifier_status='confirmed',
        citation=make_citation(),
        conflicts=(),
        collector_position='TEST-POS-01',
        collector_model='test-model-primary',
        collector_skill='TEST-SKILL-01@v1',
        collector_step='s2',
        verifier_position='TEST-POS-VERIFY',
        verifier_model='test-model-verify',
        verifier_skill='TEST-SKILL-VERIFY@v1',
        verifier_step='v1',
        verifier_instruction_ref='TEST-VERIFY-INSTR@v1',
        verifier_context_inherits_draft=False,
    )
    data.update(overrides)
    return FindingDraft(**data)


def make_position(**overrides) -> PositionConfig:
    data = dict(
        code='TEST-POS-01',
        status='active',
        primary_model='test-model-primary',
        fallback_model='test-model-fallback',
        change_status='none',
        propose_artifacts=('review_findings',),
        tools=('mcp-sod.read', 'mcp-norms.search', 'mcp-office.build', 'mcp-cad-autocad.read'),
        task_cost_limit=Decimal('100.00'),
        task_time_limit_seconds=3600,
        parallel_tasks=2,
    )
    data.update(overrides)
    return PositionConfig(**data)


def make_step(**overrides) -> SkillStepConfig:
    data = dict(
        step_id='s2',
        kind='llm',
        action='',
        prompt_ref='TEST-SKILL-01/s2-v1',
        tools=('mcp-norms.search',),
        requires_citations=True,
    )
    data.update(overrides)
    return SkillStepConfig(**data)


def make_skill(**overrides) -> SkillConfig:
    data = dict(
        code='TEST-SKILL-01',
        version=1,
        status='approved',
        owner='Тестовый Владелец (фикстура)',
        eval_ref=EVAL_REF,
        steps=(
            SkillStepConfig(
                step_id='s1', kind='deterministic', action='parse_section_index',
            ),
            make_step(),
        ),
    )
    data.update(overrides)
    return SkillConfig(**data)


def make_grant(**overrides) -> GrantConfig:
    data = dict(
        position_code='TEST-POS-01',
        skill_code='TEST-SKILL-01',
        skill_version=1,
        status='active',
        granted_by='Тестовый Руководитель (фикстура)',
        attested_at='2026-12-01T00:00:00+00:00',
        attested_by='Тестовый Аттестатор (фикстура)',
        attestation_ref='attestation://test-fixture/v1',
        eval_ref=EVAL_REF,
    )
    data.update(overrides)
    return GrantConfig(**data)


def make_submission(**overrides) -> TaskSubmission:
    data = dict(
        position=make_position(),
        skill=make_skill(),
        grant=make_grant(),
        model='test-model-primary',
        tools=('mcp-norms.search',),
        estimated_cost=Decimal('10.00'),
        estimated_duration_seconds=600,
        running_tasks=0,
    )
    data.update(overrides)
    return TaskSubmission(**data)


def make_verification(**overrides) -> VerificationConfig:
    data = dict(
        collector_skill='TEST-SKILL-01@v1',
        collector_step='s2',
        verifier_skill='TEST-SKILL-VERIFY@v1',
        verifier_step='v1',
        verifier_instruction_ref='TEST-VERIFY-INSTR@v1',
        context_inherits_collector_draft=False,
    )
    data.update(overrides)
    return VerificationConfig(**data)


def make_action(**overrides) -> AgentAction:
    data = dict(name='create_finding')
    data.update(overrides)
    return AgentAction(**data)


def make_tool_call(**overrides) -> ToolCall:
    data = dict(tool='mcp-norms.search', mode='dry_run', human_validator='')
    data.update(overrides)
    return ToolCall(**data)


def make_outbound(**overrides) -> OutboundArtifact:
    data = dict(
        kind='customer_report',
        signed_by='Тестовый ГИП (фикстура)',
        signed_role='ГИП',
    )
    data.update(overrides)
    return OutboundArtifact(**data)
