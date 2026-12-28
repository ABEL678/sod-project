"""M-1: воспроизводимая пилотная активация из явного манифеста."""

from __future__ import annotations

import json
import tempfile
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

FIXTURE = Path(__file__).parent / 'fixtures' / 'seed_test.yaml'


def _manifest() -> dict:
    source = yaml.safe_load(FIXTURE.read_text(encoding='utf-8'))
    source['meta'] = {
        'schema_version': 1,
        'decision_ref': 'тест: решение владельца (манифест-фикстура)',
        'expected_counts': {
            'positions': len(source.get('positions') or ()),
            'skills': len(source.get('skills') or ()),
            'grants': len(source.get('grants') or ()),
        },
    }
    return source


def _write_manifest(directory: Path, data: dict) -> Path:
    path = directory / 'pilot.yaml'
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
    return path


class PilotActivationCommandTests(TestCase):
    def test_manifest_is_required(self):
        with self.assertRaises(CommandError):
            call_command('institute_pilot_activation', '--dry-run')

    def test_mode_is_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), _manifest())
            with self.assertRaises(CommandError):
                call_command('institute_pilot_activation', '--manifest', str(path))

    def test_meta_decision_ref_is_required(self):
        data = _manifest()
        data['meta'].pop('decision_ref')
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), data)
            with self.assertRaises(CommandError):
                call_command(
                    'institute_pilot_activation', '--manifest', str(path), '--dry-run',
                )

    def test_expected_counts_mismatch_is_rejected(self):
        data = _manifest()
        data['meta']['expected_counts']['skills'] = 999
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), data)
            with self.assertRaises(CommandError):
                call_command(
                    'institute_pilot_activation', '--manifest', str(path), '--dry-run',
                )
        self.assertEqual(Skill.objects.count(), 0)

    def test_expected_counts_unknown_key_is_rejected(self):
        data = _manifest()
        data['meta']['expected_counts']['unknown'] = 1
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), data)
            with self.assertRaises(CommandError):
                call_command(
                    'institute_pilot_activation', '--manifest', str(path), '--dry-run',
                )
        self.assertEqual(Skill.objects.count(), 0)

    def test_expected_counts_bool_is_rejected(self):
        data = _manifest()
        data['meta']['expected_counts']['skills'] = True
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), data)
            with self.assertRaises(CommandError):
                call_command(
                    'institute_pilot_activation', '--manifest', str(path), '--dry-run',
                )
        self.assertEqual(Skill.objects.count(), 0)

    def test_dry_run_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), _manifest())
            call_command(
                'institute_pilot_activation', '--manifest', str(path), '--dry-run',
            )
        self.assertEqual(Position.objects.count(), 0)
        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(SkillGrant.objects.count(), 0)

    def test_apply_requires_actor_and_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), _manifest())
            with self.assertRaises(CommandError):
                call_command(
                    'institute_pilot_activation', '--manifest', str(path), '--apply',
                )
        self.assertEqual(Position.objects.count(), 0)

    def test_apply_is_idempotent_and_writes_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_manifest(Path(tmp), _manifest())
            protocol = Path(tmp) / 'protocol.json'
            call_command(
                'institute_pilot_activation', '--manifest', str(path), '--apply',
                actor='Тестовый администратор', reason='Проверка механизма',
                protocol=str(protocol),
            )
            self.assertEqual(Position.objects.count(), 1)
            skill = Skill.objects.get(code='TEST-SKILL-01', version=1)
            self.assertEqual(skill.status, SkillStatus.APPROVED)
            grant = SkillGrant.objects.get(skill=skill)
            self.assertEqual(grant.status, GrantStatus.ACTIVE)
            payload = json.loads(protocol.read_text(encoding='utf-8'))
            self.assertEqual(payload['mode'], 'apply')
            self.assertEqual(payload['actor'], 'Тестовый администратор')
            self.assertEqual(payload['reason'], 'Проверка механизма')
            self.assertEqual(len(payload['manifest_sha256']), 64)
            self.assertEqual(payload['result']['skills_created'], 1)

            call_command(
                'institute_pilot_activation', '--manifest', str(path), '--apply',
                actor='Тестовый администратор', reason='Повтор',
            )
            self.assertEqual(Position.objects.count(), 1)
            self.assertEqual(Skill.objects.count(), 1)
            self.assertEqual(SkillGrant.objects.count(), 1)
