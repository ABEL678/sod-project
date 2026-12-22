"""Снимки ORM-моделей института в чистые доменные конфигурации."""

from __future__ import annotations

from institute.domain.invariants import (
    GrantConfig,
    PositionConfig,
    SkillConfig,
    SkillStepConfig,
)
from institute.domain.models import Position, Skill, SkillGrant, SkillStep


def position_config(position: Position) -> PositionConfig:
    return PositionConfig(
        code=position.code or '',
        status=str(position.status or ''),
        primary_model=position.primary_model or '',
        fallback_model=position.fallback_model or '',
        change_status=str(position.change_status or ''),
        propose_artifacts=tuple(position.propose_artifacts or ()),
        tools=tuple(position.tools or ()),
        task_cost_limit=position.task_cost_limit,
        task_time_limit_seconds=position.task_time_limit_seconds,
        parallel_tasks=position.parallel_tasks,
    )


def skill_step_config(step: SkillStep) -> SkillStepConfig:
    return SkillStepConfig(
        step_id=step.step_id or '',
        kind=str(step.kind or ''),
        action=step.action or '',
        prompt_ref=step.prompt_ref or '',
        tools=tuple(step.tools or ()),
        requires_citations=bool(step.requires_citations),
    )


def skill_config(skill: Skill) -> SkillConfig:
    if skill.pk:
        steps = list(skill.steps.all().order_by('order', 'step_id'))
    else:
        steps = []
    version = skill.version if skill.version is not None else 0
    return SkillConfig(
        code=skill.code or '',
        version=version,
        status=str(skill.status or ''),
        owner=skill.owner or '',
        eval_ref=skill.eval_ref or '',
        steps=tuple(skill_step_config(step) for step in steps),
    )


def grant_config(grant: SkillGrant) -> GrantConfig:
    skill = grant.skill
    position = grant.position
    return GrantConfig(
        position_code=position.code,
        skill_code=skill.code,
        skill_version=skill.version,
        status=str(grant.status or ''),
        granted_by=grant.granted_by or '',
        attested_at=grant.attested_at,
        attested_by=grant.attested_by or '',
        attestation_ref=grant.attestation_ref or '',
        eval_ref=grant.eval_ref or '',
    )
