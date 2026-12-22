"""Management-команда импорта конфигурации института из JSON/YAML (S-11).

Пример: ``manage.py institute_seed путь/к/seed.yaml [--dry-run]``.
Реальные данные владельцев/экспертов/eval_ref (D-08/S-43a) не выдумываются —
команда не имеет встроенного файла; для наполнения нужен явный файл.
"""

from django.core.management.base import BaseCommand, CommandError

from institute.domain.services.seed import SeedError, import_seed_file


class Command(BaseCommand):
    help = 'Импорт реестров института (должности, скиллы, выдачи) из JSON/YAML.'

    def add_arguments(self, parser):
        parser.add_argument('path', help='Путь к seed-файлу (JSON или YAML).')
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Проверить и откатить изменения (ничего не сохранять).',
        )

    def handle(self, *args, **options):
        try:
            result = import_seed_file(options['path'], dry_run=options['dry_run'])
        except SeedError as exc:
            raise CommandError(str(exc)) from exc
        prefix = '[dry-run] ' if options['dry_run'] else ''
        self.stdout.write(self.style.SUCCESS(f'{prefix}{result.summary()}'))
