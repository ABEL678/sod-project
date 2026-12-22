"""Сервисный слой института: публичный API доменных сервисов (S-11…S-13)."""

from institute.domain.services.registry import (
    approve_skill,
    archive_grant,
    attest_grant,
    create_position,
    create_skill_version,
    instruction_matrix,
    issue_grant,
    new_skill_version,
    pending_grants,
    retire_skill,
    revoke_grant,
    update_position,
    update_skill_draft,
    validate_institute,
)

__all__ = [
    'approve_skill',
    'archive_grant',
    'attest_grant',
    'create_position',
    'create_skill_version',
    'instruction_matrix',
    'issue_grant',
    'new_skill_version',
    'pending_grants',
    'retire_skill',
    'revoke_grant',
    'update_position',
    'update_skill_draft',
    'validate_institute',
]
