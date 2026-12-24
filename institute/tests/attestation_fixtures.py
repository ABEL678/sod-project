"""S-35 synthetic test fixtures (NOT real S-43a/G-B13 data, no network/LLM)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from institute.domain.services import attestation
from institute.domain.services.eval_harness import run_eval
from institute.tests import db_helpers, eval_fixtures as fx, routing_fixtures

User = get_user_model()

CATALOG = routing_fixtures.ensure_catalog()
_DEFAULT_OWNER = object()


def make_user(username, company, role='admin', superuser=False):
    user = User.objects.create_user(username, password='test-only')
    profile = user.userprofile
    profile.company = company
    profile.role = role
    profile.save(update_fields=['company', 'role'])
    if superuser:
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=['is_superuser', 'is_staff'])
    return user


def wrong_predictions() -> dict:
    return {case_id: {'label': 'wrong'} for case_id in fx.ACCURACY_IDS}


def make_scripted_run(skill, model, *, passed=True, provider='gigachat', seed=0):
    """Synthetic scripted S-35a run (no real LLM/network)."""
    evaluator = fx.accuracy_evaluator(
        preds=None if passed else wrong_predictions(),
        model=model, provider=provider,
    )
    return run_eval(
        routing_fixtures.ROUTING_EVAL_REF, evaluator=evaluator, skill=skill,
        model=model, provider=provider, seed=seed, persist=True,
    )


def task_stub(company_id):
    return SimpleNamespace(
        document_id=1,
        document=SimpleNamespace(project=SimpleNamespace(
            company_id=company_id, data_security_level=None,
        )),
    )


@override_settings(
    INSTITUTE_EVAL_CATALOG_DIR=CATALOG,
    AI_LLM_ROUTING_REGISTRY=routing_fixtures.routing_registry(),
)
class S35Base(TestCase):
    """Компания A/B, роли A: admin/gip/developer/viewer; B: outsider admin."""

    def setUp(self):
        suffix = uuid.uuid4().hex[:8]
        from storage.domain.models import Company

        self.company = Company.objects.create(name=f'S35 Co A {suffix}')
        self.other_company = Company.objects.create(name=f'S35 Co B {suffix}')
        self.admin = make_user(f's35-admin-{suffix}', self.company, 'admin')
        self.gip = make_user(f's35-gip-{suffix}', self.company, 'gip')
        self.developer = make_user(f's35-dev-{suffix}', self.company, 'developer')
        self.viewer = make_user(f's35-viewer-{suffix}', self.company, 'viewer')
        self.outsider = make_user(f's35-out-{suffix}', self.other_company, 'admin')
        self.skill = db_helpers.make_approved_skill(
            code=f'S35-SKILL-{suffix}', owner='Тестовый Владелец Знаний (фикстура)',
        )
        self.code_seq = 0

    def next_code(self, prefix='S35-POS'):
        self.code_seq += 1
        return f'{prefix}-{self.code_seq}'

    def hire(self, *, actor=None, company=None, owner_user=_DEFAULT_OWNER, skill=None,
             position_code=None, primary='test-model-primary',
             fallback='test-model-fallback', **extra):
        owner = self.gip if owner_user is _DEFAULT_OWNER else owner_user
        data = dict(
            actor=actor or self.admin,
            company=company or self.company,
            owner_user=owner,
            skill=skill or self.skill,
            position_code=position_code or self.next_code(),
            title='Тестовая должность (синтетическая фикстура S-35)',
            department='TEST-DEPT-S35',
            primary_model=primary, fallback_model=fallback,
            tools=['mcp-sod.read'],
            task_cost_limit=Decimal('100.00'),
            task_time_limit_seconds=3600,
            parallel_tasks=1,
        )
        data.update(extra)
        return attestation.hire(**data)

    def activate(self, *, primary_pass=True, fallback_pass=True):
        """Hire + scripted PASS runs for position models -> active grant."""
        result = self.hire()
        position = result.position
        skill = result.grant.skill
        if primary_pass:
            make_scripted_run(skill, position.primary_model)
        if fallback_pass and position.fallback_model:
            make_scripted_run(skill, position.fallback_model)
        result.grant.refresh_from_db()
        result.position.refresh_from_db()
        return result


__all__ = [
    'CATALOG', 'S35Base', 'attestation', 'db_helpers', 'fx', 'make_scripted_run',
    'make_user', 'routing_fixtures', 'task_stub', 'wrong_predictions',
]
