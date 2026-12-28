"""Воспроизводимая пилотная активация института из явного манифеста (M-1).

Команда не содержит встроенных пилотных данных и не меняет defaults продукта:
она принимает явный JSON/YAML-манифест, совместимый с ``institute_seed``, и
добавляет конверт пилотной активации — обязательный манифест, режимы
``--dry-run``/``--apply``, обязательные ``--actor``/``--reason`` для apply,
проверку ``meta.schema_version``/``meta.decision_ref`` и протокол операции.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml
from django.core.management.base import BaseCommand, CommandError

from institute.domain.services.seed import SeedError, import_seed

_SUPPORTED_SCHEMA_VERSION = 1


def _load_manifest(path: str) -> tuple[dict, str]:
    manifest_path = Path(path)
    try:
        raw = manifest_path.read_bytes()
    except OSError as exc:
        raise CommandError(f'Не удалось прочитать манифест {path}: {exc}') from exc
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = yaml.safe_load(raw.decode('utf-8'))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise CommandError(f'Некорректный YAML/JSON в манифесте {path}: {exc}') from exc
    if not isinstance(data, dict):
        raise CommandError('Корень манифеста должен быть объектом.')
    meta = data.get('meta')
    if not isinstance(meta, dict):
        raise CommandError('Манифест должен содержать блок meta.')
    if meta.get('schema_version') != _SUPPORTED_SCHEMA_VERSION:
        raise CommandError(
            'meta.schema_version манифеста должен быть равен '
            f'{_SUPPORTED_SCHEMA_VERSION}.'
        )
    decision_ref = str(meta.get('decision_ref') or '').strip()
    if not decision_ref:
        raise CommandError('Манифест должен содержать непустой meta.decision_ref.')
    expected = meta.get('expected_counts')
    if expected is not None:
        if not isinstance(expected, dict):
            raise CommandError('meta.expected_counts должен быть объектом.')
        allowed_count_keys = {'positions', 'skills', 'grants'}
        unknown = set(expected) - allowed_count_keys
        if unknown:
            raise CommandError(
                'Неизвестные ключи meta.expected_counts: '
                f'{", ".join(sorted(unknown))}.'
            )
        for key in allowed_count_keys:
            if key in expected:
                value = expected[key]
                if isinstance(value, bool) or not isinstance(value, int):
                    raise CommandError(
                        f'meta.expected_counts.{key} должен быть целым.'
                    )
        actual = {
            'positions': len(data.get('positions') or ()),
            'skills': len(data.get('skills') or ()),
            'grants': len(data.get('grants') or ()),
        }
        for key, wanted in expected.items():
            if wanted != actual[key]:
                raise CommandError(
                    f'meta.expected_counts.{key}={wanted}, а в манифесте '
                    f'{actual[key]} записей.'
                )
    return data, digest


class Command(BaseCommand):
    help = (
        'Воспроизводимая пилотная активация навыков/выдач из явного манифеста. '
        'Требует --manifest и один из режимов --dry-run или --apply.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--manifest', help='Путь к JSON/YAML-манифесту пилотной активации.',
        )
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            '--dry-run', action='store_true',
            help='Проверить манифест и откатить изменения.',
        )
        mode.add_argument(
            '--apply', action='store_true',
            help='Применить манифест (требует --actor и --reason).',
        )
        parser.add_argument(
            '--actor', default='',
            help='Кто выполняет операцию (обязателен для --apply).',
        )
        parser.add_argument(
            '--reason', default='',
            help='Основание/причина операции (обязательна для --apply).',
        )
        parser.add_argument(
            '--protocol', default='',
            help='Путь к JSON-файлу протокола операции (необязательно).',
        )

    def handle(self, *args, **options):
        manifest = str(options.get('manifest') or '').strip()
        if not manifest:
            raise CommandError('Нужен явный --manifest: встроенных пилотных данных нет.')
        dry_run = bool(options.get('dry_run'))
        apply = bool(options.get('apply'))
        if dry_run == apply:
            raise CommandError('Укажите ровно один режим: --dry-run или --apply.')
        actor = str(options.get('actor') or '').strip()
        reason = str(options.get('reason') or '').strip()
        if apply and (not actor or not reason):
            raise CommandError('Для --apply обязательны --actor и --reason.')

        data, digest = _load_manifest(manifest)
        mode = 'dry-run' if dry_run else 'apply'
        try:
            result = import_seed(data, dry_run=dry_run)
        except SeedError as exc:
            raise CommandError(str(exc)) from exc

        protocol = {
            'mode': mode,
            'manifest': str(Path(manifest)),
            'manifest_sha256': digest,
            'decision_ref': data['meta']['decision_ref'],
            'actor': actor,
            'reason': reason,
            'result': {
                'positions_created': result.positions_created,
                'positions_skipped': result.positions_skipped,
                'skills_created': result.skills_created,
                'skills_skipped': result.skills_skipped,
                'grants_created': result.grants_created,
                'grants_skipped': result.grants_skipped,
            },
            'applied': apply,
        }
        prefix = '[dry-run] ' if dry_run else ''
        self.stdout.write(
            self.style.SUCCESS(
                f'{prefix}{result.summary()}; решение: '
                f'{protocol["decision_ref"]}; SHA-256: {digest}'
            )
        )
        self.stdout.write(
            'protocol: ' + json.dumps(protocol, ensure_ascii=False)
        )
        if options.get('protocol'):
            protocol_path = Path(options['protocol'])
            try:
                protocol_path.parent.mkdir(parents=True, exist_ok=True)
                protocol_path.write_text(
                    json.dumps(protocol, ensure_ascii=False, indent=2) + '\n',
                    encoding='utf-8',
                )
            except OSError as exc:
                raise CommandError(f'Не удалось записать протокол: {exc}') from exc
