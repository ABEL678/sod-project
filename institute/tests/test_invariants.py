"""S-13: валидатор инвариантов И1–И8 — позитивные и негативные проверки."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from institute.domain import invariants
from institute.domain.citation import compute_fragment_hash
from institute.domain.findings import CANDIDATE_CONFIRMED, CANDIDATE_NOT_CONFIRMED
from institute.domain.invariants import (
    AgentAction,
    InvariantViolation,
    OutboundArtifact,
    ToolCall,
    Violation,
    ensure_agent_action_allowed,
    ensure_valid,
    tool_requires_human_validation,
    validate_agent_action,
    validate_configuration,
    validate_finding,
    validate_grant,
    validate_outbound,
    validate_position,
    validate_skill,
    validate_task_submission,
    validate_tool_call,
    validate_verification,
)
from institute.tests import builders


def codes(violations) -> set[str]:
    return {v.code for v in violations}


def by_invariant(violations, invariant: str) -> set[str]:
    return {v.code for v in violations if v.invariant == invariant}


class ViolationStructureTests(SimpleTestCase):
    def test_violation_is_structured(self):
        violation = Violation('x_code', 'I3', 'сообщение', 'quote')
        self.assertEqual(
            violation.as_dict(),
            {'code': 'x_code', 'invariant': 'I3', 'message': 'сообщение', 'field': 'quote'},
        )

    def test_ensure_valid_raises_with_codes(self):
        ensure_valid([])
        with self.assertRaises(InvariantViolation) as ctx:
            ensure_valid([Violation('a', 'I1', 'm1'), Violation('b', 'I2', 'm2')])
        exc = ctx.exception
        self.assertEqual(exc.codes, ('a', 'b'))
        self.assertIn('[I1] a: m1', str(exc))
        self.assertEqual(len(exc.as_list()), 2)

    def test_every_violation_has_code_and_message(self):
        samples = [
            validate_position(builders.make_position(primary_model='')),
            validate_skill(builders.make_skill(steps=())),
            validate_tool_call(ToolCall(tool='mcp-unknown.op'), builders.make_position()),
            validate_outbound(OutboundArtifact(kind='customer_report')),
        ]
        flat = [v for group in samples for v in group]
        self.assertTrue(flat)
        for violation in flat:
            self.assertTrue(violation.code)
            self.assertTrue(violation.message)
            self.assertTrue(violation.invariant)

    def test_valid_base_configuration_is_clean(self):
        self.assertEqual(validate_position(builders.make_position()), [])
        self.assertEqual(validate_skill(builders.make_skill()), [])
        self.assertEqual(
            validate_grant(builders.make_grant(), builders.make_skill(), builders.make_position()),
            [],
        )
        self.assertEqual(validate_verification(builders.make_verification()), [])
        self.assertEqual(validate_task_submission(builders.make_submission()), [])
        self.assertEqual(validate_finding(builders.make_draft()), [])
        self.assertEqual(validate_outbound(builders.make_outbound()), [])
        self.assertEqual(validate_agent_action('create_finding'), [])


class InvariantI1Tests(SimpleTestCase):
    """И1: агент не меняет статусы Issue/Document/вердикты."""

    def test_position_with_change_status_right_is_rejected(self):
        violations = validate_position(builders.make_position(change_status='change_status'))
        self.assertIn('agent_change_status_forbidden', by_invariant(violations, 'I1'))

    def test_agent_status_change_actions_are_rejected(self):
        for name in ('update_issue_status', 'close_issue', 'cancel_issue', 'write_issue'):
            with self.subTest(name=name):
                violations = validate_agent_action(name)
                self.assertIn('agent_change_status_forbidden', by_invariant(violations, 'I1'))

    def test_agent_document_writes_are_rejected(self):
        for name in ('write_document', 'create_document_version', 'set_document_status'):
            with self.subTest(name=name):
                violations = validate_agent_action(name)
                self.assertIn('agent_write_document_forbidden', by_invariant(violations, 'I1'))

    def test_agent_action_flags_are_rejected(self):
        self.assertIn(
            'agent_change_status_forbidden',
            codes(validate_agent_action(AgentAction(name='create_finding', changes_issue_status=True))),
        )
        self.assertIn(
            'agent_write_document_forbidden',
            codes(validate_agent_action(AgentAction(name='propose_artifact', creates_document_version=True))),
        )
        self.assertIn(
            'agent_change_verdict_forbidden',
            codes(validate_agent_action(AgentAction(name='propose_artifact', changes_verdict=True))),
        )

    def test_unknown_agent_action_is_denied_by_default(self):
        violations = validate_agent_action('drop_everything')
        self.assertIn('agent_action_not_allowed', by_invariant(violations, 'I1'))

    def test_allowed_action_passes_and_forbidden_raises(self):
        ensure_agent_action_allowed('create_finding')
        ensure_agent_action_allowed('propose_artifact')
        with self.assertRaises(InvariantViolation) as ctx:
            ensure_agent_action_allowed('update_issue_status')
        self.assertIn('agent_change_status_forbidden', ctx.exception.codes)


class InvariantI2Tests(SimpleTestCase):
    """И2: независимая проверка в чистом контексте по отдельной инструкции."""

    def test_missing_verifier_instruction_is_rejected(self):
        violations = validate_verification(builders.make_verification(verifier_instruction_ref=''))
        self.assertIn('verifier_missing', by_invariant(violations, 'I2'))

    def test_same_instruction_as_collector_is_rejected(self):
        violations = validate_verification(
            builders.make_verification(verifier_instruction_ref='TEST-SKILL-01@v1#s2'),
        )
        self.assertIn('verifier_instruction_not_separate', by_invariant(violations, 'I2'))

    def test_same_skill_and_step_as_collector_is_rejected(self):
        violations = validate_verification(
            builders.make_verification(
                verifier_skill='TEST-SKILL-01@v1', verifier_step='s2',
            ),
        )
        self.assertIn('verifier_instruction_not_separate', by_invariant(violations, 'I2'))

    def test_inherited_collector_draft_is_rejected(self):
        violations = validate_verification(
            builders.make_verification(context_inherits_collector_draft=True),
        )
        self.assertIn('verifier_context_dirty', by_invariant(violations, 'I2'))

    def test_missing_verifier_refs_are_rejected(self):
        violations = validate_verification(builders.make_verification(verifier_skill=''))
        self.assertIn('verifier_refs_incomplete', by_invariant(violations, 'I2'))

    def test_finding_without_separate_verification_is_rejected(self):
        cases = {
            'verifier_missing': dict(verifier_instruction_ref=''),
            'verifier_context_dirty': dict(verifier_context_inherits_draft=True),
            'verifier_instruction_not_separate': dict(
                verifier_instruction_ref='TEST-SKILL-01@v1#s2',
            ),
        }
        for code, overrides in cases.items():
            with self.subTest(code=code):
                draft = builders.make_draft(**overrides)
                violations = validate_finding(draft)
                self.assertIn(code, by_invariant(violations, 'I2'))

    def test_finding_with_same_verifier_pair_is_rejected(self):
        draft = builders.make_draft(
            verifier_skill='TEST-SKILL-01@v1', verifier_step='s2',
        )
        violations = validate_finding(draft)
        self.assertIn('verifier_instruction_not_separate', by_invariant(violations, 'I2'))


class InvariantI3Tests(SimpleTestCase):
    """И3: вывод невозможен без цитаты, реквизитов НТД, места и хэша."""

    def test_positive_candidate_without_full_citation_is_rejected(self):
        citation = builders.make_citation(quote='', fragment_hash='')
        draft = builders.make_draft(citation=citation)
        violations = validate_finding(draft, CANDIDATE_CONFIRMED)
        self.assertIn('citation_quote_missing', by_invariant(violations, 'I3'))
        # И по правилам согласования такой черновик — только «недостаточно данных».
        self.assertEqual(invariants.reconcile_candidate(draft), 'insufficient_data')

    def test_each_missing_citation_part_is_rejected(self):
        cases = {
            'citation_norm_document_missing': builders.make_citation(norm_document=''),
            'citation_norm_clause_missing': builders.make_citation(norm_clause=''),
            'citation_norm_revision_missing': builders.make_citation(norm_revision=''),
            'citation_location_missing': builders.make_citation(page_number=None, section=''),
            'citation_hash_missing': builders.make_citation(fragment_hash=''),
            'citation_hash_mismatch': builders.make_citation(fragment_hash='f' * 64),
        }
        for code, citation in cases.items():
            with self.subTest(code=code):
                violations = validate_finding(
                    builders.make_draft(citation=citation), CANDIDATE_CONFIRMED,
                )
                self.assertIn(code, by_invariant(violations, 'I3'))

    def test_noisy_ocr_conclusion_is_rejected(self):
        draft = builders.make_draft(
            citation=builders.make_citation(ocr_confidence=0.5),
        )
        violations = validate_finding(draft, CANDIDATE_CONFIRMED)
        self.assertIn('ocr_confidence_low', by_invariant(violations, 'I3'))

    def test_conflict_conclusion_is_rejected(self):
        draft = builders.make_draft(conflicts=('противоречие источников',))
        violations = validate_finding(draft, CANDIDATE_CONFIRMED)
        self.assertIn('evidence_conflict', by_invariant(violations, 'I3'))

    def test_not_confirmed_also_requires_citation(self):
        draft = builders.make_draft(
            collector_status=CANDIDATE_NOT_CONFIRMED,
            verifier_status=CANDIDATE_NOT_CONFIRMED,
            citation=builders.make_citation(
                quote='Другой фрагмент', fragment_hash=compute_fragment_hash('Другой фрагмент'),
                norm_document='',
            ),
        )
        violations = validate_finding(draft, CANDIDATE_NOT_CONFIRMED)
        self.assertIn('citation_norm_document_missing', by_invariant(violations, 'I3'))

    def test_conclusive_status_must_follow_reconciliation(self):
        draft = builders.make_draft()
        violations = validate_finding(draft, CANDIDATE_NOT_CONFIRMED)
        self.assertIn('candidate_reconciliation_mismatch', codes(violations))

    def test_invalid_candidate_status_is_rejected(self):
        violations = validate_finding(builders.make_draft(), 'approved')
        self.assertIn('candidate_status_invalid', codes(violations))

    def test_valid_conclusive_finding_passes(self):
        self.assertEqual(validate_finding(builders.make_draft()), [])
        draft = builders.make_draft(
            collector_status=CANDIDATE_NOT_CONFIRMED,
            verifier_status=CANDIDATE_NOT_CONFIRMED,
        )
        self.assertEqual(validate_finding(draft), [])


class InvariantI4Tests(SimpleTestCase):
    """И4: зафиксированы версия скилла, версия шага-промпта и модель."""

    def test_position_without_primary_model_is_rejected(self):
        violations = validate_position(builders.make_position(primary_model=''))
        self.assertIn('model_missing', by_invariant(violations, 'I4'))

    def test_llm_step_without_prompt_ref_is_rejected(self):
        skill = builders.make_skill(steps=(builders.make_step(prompt_ref=''),))
        self.assertIn('step_prompt_ref_missing', by_invariant(validate_skill(skill), 'I4'))

    def test_deterministic_step_without_action_is_rejected(self):
        step = builders.make_step(step_id='s1', kind='deterministic', action='')
        skill = builders.make_skill(steps=(step,))
        self.assertIn('step_action_missing', by_invariant(validate_skill(skill), 'I4'))

    def test_skill_without_steps_and_with_invalid_version_is_rejected(self):
        self.assertIn('skill_steps_missing', codes(validate_skill(builders.make_skill(steps=()))))
        self.assertIn('skill_version_missing', codes(validate_skill(builders.make_skill(version=0))))

    def test_task_model_must_be_a_position_route(self):
        submission = builders.make_submission(model='test-model-alien')
        violations = validate_task_submission(submission)
        self.assertIn('model_not_in_position_routes', by_invariant(violations, 'I4'))

    def test_finding_skill_refs_must_be_versioned(self):
        draft = builders.make_draft(
            collector_skill='TEST-SKILL-01',
            verifier_skill='TEST-SKILL-VERIFY',
            verifier_instruction_ref='TEST-VERIFY-INSTR@v1',
        )
        violations = validate_finding(draft)
        self.assertIn('skill_version_missing', by_invariant(violations, 'I4'))

    def test_finding_requires_collector_refs(self):
        draft = builders.make_draft(collector_model='', collector_position='')
        violations = validate_finding(draft)
        self.assertIn('execution_refs_incomplete', by_invariant(violations, 'I4'))

    def test_finding_requires_verifier_position_and_model(self):
        for overrides, code in (
            (dict(verifier_position=''), 'verifier_position_missing'),
            (dict(verifier_model=''), 'verifier_model_missing'),
        ):
            with self.subTest(code=code):
                draft = builders.make_draft(**overrides)
                # Автоматическое согласование не превращает проблемный черновик
                # в confirmed: только insufficient_data.
                self.assertEqual(
                    invariants.reconcile_candidate(draft), 'insufficient_data',
                )
                # Явный confirmed отклоняется, и отказ виден без явного статуса.
                for violations in (
                    validate_finding(draft, CANDIDATE_CONFIRMED),
                    validate_finding(draft),
                ):
                    self.assertIn(code, by_invariant(violations, 'I4'))

    def test_verifier_position_and_model_must_differ_from_collector(self):
        draft = builders.make_draft(
            verifier_position='TEST-POS-01', verifier_model='test-model-primary',
        )
        self.assertEqual(
            invariants.reconcile_candidate(draft), 'insufficient_data',
        )
        violations = validate_finding(draft)
        self.assertIn('verifier_not_independent', by_invariant(violations, 'I2'))

    def test_verifier_requirements_do_not_break_abstention(self):
        # Верификатор не запускался / разошёлся — сохраняется как abstention.
        abstentions = (
            builders.make_draft(verifier_status=''),
            builders.make_draft(
                collector_status=CANDIDATE_NOT_CONFIRMED,
                verifier_status=CANDIDATE_NOT_CONFIRMED,
                verifier_position='', verifier_model='',
            ),
            builders.make_draft(
                collector_status=CANDIDATE_CONFIRMED,
                verifier_status=CANDIDATE_NOT_CONFIRMED,
                verifier_position='', verifier_model='',
            ),
        )
        for draft in abstentions:
            with self.subTest(collector=draft.collector_status, verifier=draft.verifier_status):
                self.assertEqual(
                    invariants.reconcile_candidate(draft), 'insufficient_data',
                )
                self.assertEqual(validate_finding(draft), [])

    def test_approved_skill_without_eval_ref_is_rejected(self):
        skill = builders.make_skill(eval_ref='')
        self.assertIn('skill_eval_ref_missing', by_invariant(validate_skill(skill), 'I6'))


class InvariantI5Tests(SimpleTestCase):
    """И5: всё, что покидает институт, подписывает человек."""

    def test_outbound_without_human_signature_is_rejected(self):
        violations = validate_outbound(builders.make_outbound(signed_by=''))
        self.assertIn('human_signatory_missing', by_invariant(violations, 'I5'))

    def test_outbound_without_human_role_is_rejected(self):
        violations = validate_outbound(builders.make_outbound(signed_role=''))
        self.assertIn('human_role_missing', by_invariant(violations, 'I5'))

    def test_agent_only_outbound_is_rejected(self):
        artifact = OutboundArtifact(kind='issue_answer', signed_by='', signed_role='')
        self.assertEqual(
            by_invariant(validate_outbound(artifact), 'I5'),
            {'human_signatory_missing', 'human_role_missing'},
        )

    def test_signed_outbound_passes_for_all_kinds(self):
        for kind in ('documentation_release', 'issue_answer', 'customer_report'):
            with self.subTest(kind=kind):
                self.assertEqual(validate_outbound(builders.make_outbound(kind=kind)), [])

    def test_unknown_outbound_kind_is_rejected(self):
        violations = validate_outbound(builders.make_outbound(kind='tweet'))
        self.assertIn('outbound_kind_invalid', by_invariant(violations, 'I5'))


class InvariantI6Tests(SimpleTestCase):
    """И6: одна инструкция — много должностей; версия + аттестация."""

    def test_active_grant_without_attestation_is_rejected(self):
        for overrides in (
            dict(attested_at=None),
            dict(attested_by=''),
            dict(attestation_ref=''),
        ):
            with self.subTest(overrides=overrides):
                grant = builders.make_grant(**overrides)
                violations = validate_grant(
                    grant, builders.make_skill(), builders.make_position(),
                )
                self.assertIn('grant_unattested', by_invariant(violations, 'I6'))

    def test_pending_grant_without_attestation_is_allowed(self):
        grant = builders.make_grant(
            status='pending', attested_at=None, attested_by='', attestation_ref='',
        )
        self.assertEqual(
            validate_grant(grant, builders.make_skill(), builders.make_position()), [],
        )

    def test_grant_to_draft_or_retired_version_is_rejected(self):
        for status in ('draft', 'retired'):
            with self.subTest(status=status):
                skill = builders.make_skill(status=status, eval_ref='')
                grant = builders.make_grant(status='pending', attested_at=None)
                violations = validate_grant(grant, skill, builders.make_position())
                self.assertIn('grant_skill_not_approved', by_invariant(violations, 'I6'))

    def test_closed_grant_to_retired_version_is_history_and_allowed(self):
        skill = builders.make_skill(status='retired')
        for status in ('revoked', 'archived'):
            with self.subTest(status=status):
                grant = builders.make_grant(
                    status=status, attested_at=None, attested_by='',
                    attestation_ref='', eval_ref='',
                )
                self.assertEqual(
                    validate_grant(grant, skill, builders.make_position()), [],
                )

    def test_grant_attestation_must_reference_skill_eval(self):
        grant = builders.make_grant(eval_ref='eval://other-set/v9')
        violations = validate_grant(
            grant, builders.make_skill(), builders.make_position(),
        )
        self.assertIn('grant_attestation_eval_mismatch', by_invariant(violations, 'I6'))

    def test_duplicate_active_versions_for_one_position_are_rejected(self):
        other = builders.make_grant(skill_version=2)
        violations = validate_grant(
            builders.make_grant(), builders.make_skill(), builders.make_position(),
            existing_active=(other,),
        )
        self.assertIn('grant_duplicate_active', by_invariant(violations, 'I6'))

    def test_one_instruction_can_be_granted_to_many_positions(self):
        skill = builders.make_skill()
        skill_by_key = {(skill.code, skill.version): skill}
        positions = (builders.make_position(), builders.make_position(code='TEST-POS-02'))
        grants = (
            builders.make_grant(),
            builders.make_grant(position_code='TEST-POS-02'),
        )
        pos = {p.code: p for p in positions}
        self.assertEqual(
            validate_grant(grants[0], skill, pos['TEST-POS-01']),
            [],
        )
        self.assertEqual(
            validate_grant(grants[1], skill, pos['TEST-POS-02']),
            [],
        )
        self.assertIn((skill.code, skill.version), skill_by_key)

    def test_task_requires_active_grant_of_exact_version(self):
        no_grant = validate_task_submission(builders.make_submission(grant=None))
        self.assertIn('task_skill_not_granted', by_invariant(no_grant, 'I6'))
        pending = builders.make_grant(
            status='pending', attested_at=None, attested_by='', attestation_ref='',
        )
        violations = validate_task_submission(builders.make_submission(grant=pending))
        self.assertIn('task_grant_not_active', by_invariant(violations, 'I6'))
        skill_v2 = builders.make_skill(version=2)
        violations = validate_task_submission(
            builders.make_submission(skill=skill_v2, grant=builders.make_grant()),
        )
        self.assertIn('grant_skill_version_mismatch', by_invariant(violations, 'I6'))
        self.assertIn('task_grant_not_active', by_invariant(violations, 'I6'))

    def test_configuration_rejects_unattested_active_grant(self):
        grant = builders.make_grant(attested_at=None)
        violations = validate_configuration(
            positions=(builders.make_position(),),
            skills=(builders.make_skill(),),
            grants=(grant,),
        )
        self.assertIn('grant_unattested', by_invariant(violations, 'I6'))

    def test_valid_configuration_is_clean(self):
        violations = validate_configuration(
            positions=(builders.make_position(),),
            skills=(builders.make_skill(),),
            grants=(builders.make_grant(),),
        )
        self.assertEqual(violations, [])


class InvariantI7Tests(SimpleTestCase):
    """И7: инструменты выданы явно; по умолчанию deny/dry-run."""

    def test_not_granted_tool_is_denied_by_default(self):
        position = builders.make_position()
        violations = validate_tool_call(ToolCall(tool='mcp-cad-autocad.write'), position)
        self.assertIn('tool_not_granted', by_invariant(violations, 'I7'))

    def test_empty_position_tools_deny_everything(self):
        position = builders.make_position(tools=())
        violations = validate_tool_call(ToolCall(tool='mcp-sod.read'), position)
        self.assertIn('tool_not_granted', by_invariant(violations, 'I7'))

    def test_empty_tool_name_is_denied(self):
        violations = validate_tool_call(ToolCall(tool=''), builders.make_position())
        self.assertIn('tool_not_granted', by_invariant(violations, 'I7'))

    def test_dry_run_is_default_and_allowed_for_granted_cad_tool(self):
        position = builders.make_position()
        violations = validate_tool_call(ToolCall(tool='mcp-cad-autocad.read'), position)
        self.assertEqual(violations, [])

    def test_live_cad_call_requires_human_validator(self):
        position = builders.make_position()
        call = ToolCall(tool='mcp-cad-autocad.read', mode='live')
        violations = validate_tool_call(call, position)
        self.assertIn('tool_live_requires_human_validator', by_invariant(violations, 'I7'))
        call = ToolCall(
            tool='mcp-cad-autocad.read', mode='live', human_validator='Тестовый Валидатор (фикстура)',
        )
        self.assertEqual(validate_tool_call(call, position), [])

    def test_live_non_cad_granted_tool_needs_no_validator(self):
        call = ToolCall(tool='mcp-office.build', mode='live')
        self.assertEqual(validate_tool_call(call, builders.make_position()), [])

    def test_invalid_tool_mode_is_rejected(self):
        call = ToolCall(tool='mcp-norms.search', mode='force')
        violations = validate_tool_call(call, builders.make_position())
        self.assertIn('tool_mode_invalid', by_invariant(violations, 'I7'))

    def test_cad_bim_classification(self):
        for tool in ('mcp-cad-autocad.read', 'mcp-bim-revit.write', 'cad.move', 'BIM.export'):
            with self.subTest(tool=tool):
                self.assertTrue(tool_requires_human_validation(tool))
        for tool in ('mcp-norms.search', 'mcp-sod.read', 'mcp-office.build'):
            with self.subTest(tool=tool):
                self.assertFalse(tool_requires_human_validation(tool))

    def test_task_tools_must_be_granted_and_declared(self):
        ungranted = builders.make_submission(tools=('mcp-cad-autocad.write',))
        violations = validate_task_submission(ungranted)
        self.assertIn('tool_not_granted', by_invariant(violations, 'I7'))
        undeclared = builders.make_submission(tools=())
        violations = validate_task_submission(undeclared)
        self.assertIn('task_tool_not_declared', by_invariant(violations, 'I7'))


class InvariantI8Tests(SimpleTestCase):
    """И8: лимиты стоимости, времени и параллелизма; превышение — стоп."""

    def test_position_limits_are_required(self):
        expected = {
            'cost_limit_missing': dict(task_cost_limit=None),
            'time_limit_missing': dict(task_time_limit_seconds=None),
            'parallel_limit_missing': dict(parallel_tasks=None),
        }
        for code, overrides in expected.items():
            with self.subTest(code=code):
                violations = validate_position(builders.make_position(**overrides))
                self.assertIn(code, by_invariant(violations, 'I8'))

    def test_position_limits_must_be_positive(self):
        expected = {
            'cost_limit_invalid': dict(task_cost_limit=Decimal('0')),
            'time_limit_invalid': dict(task_time_limit_seconds=0),
            'parallel_limit_invalid': dict(parallel_tasks=0),
        }
        for code, overrides in expected.items():
            with self.subTest(code=code):
                violations = validate_position(builders.make_position(**overrides))
                self.assertIn(code, by_invariant(violations, 'I8'))

    def test_cost_limit_exceeded_is_rejected(self):
        submission = builders.make_submission(estimated_cost=Decimal('100.01'))
        violations = validate_task_submission(submission)
        self.assertIn('cost_limit_exceeded', by_invariant(violations, 'I8'))
        at_limit = builders.make_submission(estimated_cost=Decimal('100.00'))
        self.assertEqual(validate_task_submission(at_limit), [])

    def test_time_limit_exceeded_is_rejected(self):
        submission = builders.make_submission(estimated_duration_seconds=3601)
        violations = validate_task_submission(submission)
        self.assertIn('time_limit_exceeded', by_invariant(violations, 'I8'))
        at_limit = builders.make_submission(estimated_duration_seconds=3600)
        self.assertNotIn('time_limit_exceeded', codes(validate_task_submission(at_limit)))

    def test_parallel_limit_exceeded_is_rejected(self):
        submission = builders.make_submission(running_tasks=2)
        violations = validate_task_submission(submission)
        self.assertIn('parallel_limit_exceeded', by_invariant(violations, 'I8'))
        ok = builders.make_submission(running_tasks=1)
        self.assertEqual(validate_task_submission(ok), [])

    def test_invalid_cost_estimate_is_rejected(self):
        submission = builders.make_submission(estimated_cost='много')
        violations = validate_task_submission(submission)
        self.assertIn('cost_estimate_invalid', by_invariant(violations, 'I8'))

    def test_non_numeric_time_estimate_is_rejected(self):
        for value in ('99999', None, 'много', True, -1, float('nan')):
            with self.subTest(value=value):
                submission = builders.make_submission(
                    estimated_duration_seconds=value,
                )
                violations = validate_task_submission(submission)
                self.assertIn('time_estimate_invalid', by_invariant(violations, 'I8'))
        at_limit = builders.make_submission(estimated_duration_seconds=3600)
        self.assertEqual(validate_task_submission(at_limit), [])
