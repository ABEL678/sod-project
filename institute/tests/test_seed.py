"""S-11: импорт реестров из JSON/YAML — механизм наполнения, тестовые данные."""

from __future__ import annotations

import copy
from pathlib import Path

import yaml
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from institute.domain.models import (
    GrantStatus,
    Position,
    Skill,
    SkillGrant,
    SkillStatus,
)
from institute.domain.services import registry
from institute.domain.services.seed import SeedError, import_seed, import_seed_file

FIXTURE = Path(__file__).parent / 'fixtures' / 'seed_test.yaml'


def load_fixture() -> dict:
    with open(FIXTURE, encoding='utf-8') as handle:
        return yaml.safe_load(handle)


class SeedImportTests(TestCase):
    def test_no_builtin_pilot_data_after_migrations(self):
        # Реальные владельцы/эксперты/eval_ref (D-08/S-43a) не выдумываются:
        # миграции и приложение не наполняют реестр пилотными записями.
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_import_creates_positions_skills_grants(self):
        result = import_seed_file(FIXTURE)
        self.assertEqual(result.positions_created, 1)
        self.assertEqual(result.skills_created, 1)
        self.assertEqual(result.grants_created, 1)

        position = Position.objects.get(code='TEST-POS-01')
        self.assertEqual(position.primary_model, 'test-model-primary')
        self.assertEqual(position.task_time_limit_seconds, 3600)
        self.assertEqual(position.change_status, 'none')

        skill = Skill.objects.get(code='TEST-SKILL-01', version=1)
        self.assertEqual(skill.status, SkillStatus.APPROVED)
        self.assertEqual(skill.owner, 'Тестовый Владелец (фикстура)')
        self.assertEqual(skill.eval_ref, 'eval://test-fixture/v1')
        self.assertEqual(skill.citation_rules, {'mode': 'verbatim'})
        self.assertEqual(skill.steps.count(), 2)
        self.assertEqual(skill.steps.get(step_id='s2').prompt_ref, 'TEST-SKILL-01/s2-v1')

        grant = SkillGrant.objects.get(position=position, skill=skill)
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertEqual(grant.attested_by, 'Тестовый Аттестатор (фикстура)')
        self.assertEqual(grant.attested_at.date().isoformat(), '2026-12-01')
        self.assertEqual(grant.eval_ref, skill.eval_ref)
        self.assertEqual(registry.validate_institute(), [])

    def test_second_import_is_idempotent(self):
        import_seed_file(FIXTURE)
        result = import_seed_file(FIXTURE)
        self.assertEqual(result.positions_created, 0)
        self.assertEqual(result.skills_created, 0)
        self.assertEqual(result.grants_created, 0)
        self.assertEqual(result.positions_skipped, 1)
        self.assertEqual(result.skills_skipped, 1)
        self.assertEqual(result.grants_skipped, 1)
        self.assertEqual(Position.objects.count(), 1)
        self.assertEqual(Skill.objects.count(), 1)
        self.assertEqual(SkillGrant.objects.count(), 1)

    def test_active_grant_without_attestation_date_is_rejected(self):
        # Дата аттестации — факт протокола: seed не подставляет «сегодня».
        data = load_fixture()
        data['grants'][0].pop('attested_at')
        with self.assertRaises(SeedError) as ctx:
            import_seed(data)
        self.assertIn('attested_at', str(ctx.exception))
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_pending_grant_needs_no_attestation_date(self):
        data = load_fixture()
        data['grants'][0]['status'] = 'pending'
        for key in ('attested_at', 'attested_by', 'attestation_ref'):
            data['grants'][0].pop(key, None)
        result = import_seed(data)
        self.assertEqual(result.grants_created, 1)
        grant = SkillGrant.objects.get()
        self.assertEqual(grant.status, GrantStatus.PENDING)
        self.assertIsNone(grant.attested_at)

    def test_dry_run_rolls_back_everything(self):
        result = import_seed_file(FIXTURE, dry_run=True)
        self.assertEqual(result.positions_created, 1)
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_conflict_on_changed_position_is_error(self):
        import_seed_file(FIXTURE)
        data = load_fixture()
        data['positions'][0]['title'] = 'Другое название'
        with self.assertRaises(SeedError):
            import_seed(data)
        self.assertEqual(Position.objects.get(code='TEST-POS-01').title, 'Тестовая должность (фикстура)')

    def test_conflict_on_changed_approved_skill_is_error(self):
        import_seed_file(FIXTURE)
        data = load_fixture()
        data['skills'][0]['changelog'] = 'попытка правки утверждённой версии'
        with self.assertRaises(SeedError):
            import_seed(data)
        skill = Skill.objects.get(code='TEST-SKILL-01', version=1)
        self.assertEqual(skill.changelog, 'v1: тестовая фикстура')
        self.assertEqual(skill.status, SkillStatus.APPROVED)

    def test_approved_skill_without_eval_ref_rejected_atomically(self):
        data = load_fixture()
        data['skills'][0]['eval_ref'] = ''
        with self.assertRaises(SeedError):
            import_seed(data)
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_skill_without_owner_is_rejected(self):
        data = load_fixture()
        data['skills'][0]['owner'] = ''
        with self.assertRaises(SeedError) as ctx:
            import_seed(data)
        self.assertIn('owner', str(ctx.exception))

    def test_grant_on_draft_skill_is_rejected_atomically(self):
        data = load_fixture()
        data['skills'][0]['status'] = 'draft'
        data['skills'][0]['eval_ref'] = ''
        with self.assertRaises(SeedError):
            import_seed(data)
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_draft_skill_without_eval_ref_is_allowed(self):
        data = load_fixture()
        data['skills'][0]['status'] = 'draft'
        data['skills'][0]['eval_ref'] = ''
        data['grants'] = []
        result = import_seed(data)
        self.assertEqual(result.skills_created, 1)
        skill = Skill.objects.get(code='TEST-SKILL-01', version=1)
        self.assertEqual(skill.status, SkillStatus.DRAFT)
        self.assertEqual(skill.eval_ref, '')

    def test_retired_status_is_not_accepted_by_seed(self):
        data = load_fixture()
        data['skills'][0]['status'] = 'retired'
        with self.assertRaises(SeedError):
            import_seed(data)

    def test_unknown_top_level_section_is_rejected(self):
        with self.assertRaises(SeedError):
            import_seed({'positions': [], 'unknown': []})

    def test_json_document_is_accepted(self):
        data = load_fixture()
        data.pop('meta', None)
        result = import_seed(data)
        self.assertEqual(result.positions_created, 1)


class SeedCommandTests(TestCase):
    def test_command_imports_fixture(self):
        from io import StringIO

        out = StringIO()
        call_command('institute_seed', str(FIXTURE), stdout=out)
        text = out.getvalue()
        self.assertIn('должности: создано 1', text)
        self.assertIn('скиллы: создано 1', text)
        self.assertIn('выдачи: создано 1', text)

        out2 = StringIO()
        call_command('institute_seed', str(FIXTURE), stdout=out2)
        self.assertIn('создано 0', out2.getvalue())

    def test_command_dry_run_changes_nothing(self):
        from io import StringIO

        out = StringIO()
        call_command('institute_seed', str(FIXTURE), '--dry-run', stdout=out)
        self.assertIn('[dry-run]', out.getvalue())
        self.assertEqual(Skill.objects.count(), 0)

    def test_command_reports_seed_errors_as_command_error(self):
        data = copy.deepcopy(load_fixture())
        data['skills'][0]['eval_ref'] = ''
        import tempfile

        with tempfile.NamedTemporaryFile(
            'w', suffix='.yaml', encoding='utf-8', delete=False,
        ) as handle:
            yaml.safe_dump(data, handle, allow_unicode=True)
            temp_path = handle.name
        try:
            with self.assertRaises(CommandError):
                call_command('institute_seed', temp_path)
        finally:
            Path(temp_path).unlink(missing_ok=True)
        self.assertEqual(Skill.objects.count(), 0)

    def test_command_reports_missing_file(self):
        with self.assertRaises(CommandError):
            call_command('institute_seed', 'нет-такого-файла.yaml')
