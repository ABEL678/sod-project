"""Генерация и проверка конфигурации реестра института v2 (волна 1).

Примеры::

    manage.py institute_registry_v2 generate
    manage.py institute_registry_v2 validate
    manage.py institute_registry_v2 summary

``generate`` детерминированно пишет ``institute/data/agent_registry_v2.yaml``
(путь переопределяется ``--output``), проверяет матрицу и сам документ
инвариантами И1–И8 (``validate_position`` / ``validate_skill``) и только после
успешной проверки сохраняет файл. ``validate`` проверяет существующий файл и
его совпадение с генератором (дрейф → ошибка). В БД команда не пишет: импорт
в реестр — отдельным шагом через ``institute_seed`` после ревью владельца.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from institute.domain import agent_registry, agent_skills

DEFAULT_RELATIVE_PATH = Path('institute') / 'data' / 'agent_registry_v2.yaml'


def _default_path() -> Path:
    return Path(settings.BASE_DIR) / DEFAULT_RELATIVE_PATH


class Command(BaseCommand):
    help = (
        'Генерация/проверка конфигурации реестра института v2 '
        '(должности + навыки матрицы, выдачи не создаются).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            'action', choices=['generate', 'validate', 'summary'],
            help='generate — записать YAML; validate — проверить файл; '
                 'summary — сводка по файлу.',
        )
        parser.add_argument(
            '--output', default=None,
            help='Путь к YAML (по умолчанию institute/data/agent_registry_v2.yaml).',
        )
        parser.add_argument(
            '--include-all-positions', action='store_true',
            help='Включить в файл все 28 должностей v2 (по умолчанию — только '
                 'новые, объединённые и переименованная).',
        )

    # ------------------------------------------------------------------
    def handle(self, *args, **options):
        action = options['action']
        path = Path(options['output']) if options['output'] else _default_path()
        if action == 'generate':
            self._generate(path, include_all=options['include_all_positions'])
        elif action == 'validate':
            self._validate(path, include_all=options['include_all_positions'])
        else:
            self._summary(path, include_all=options['include_all_positions'])

    def _matrix_problems(self) -> list[str]:
        return agent_skills.validate_matrix()

    def _generate(self, path: Path, *, include_all: bool) -> None:
        problems = self._matrix_problems()
        if problems:
            raise CommandError(
                'Матрица v2 нарушена: ' + '; '.join(problems[:10])
            )
        doc = agent_registry.build_registry_document(
            include_all_positions=include_all,
        )
        validation = agent_registry.validate_registry_document(doc)
        if not validation.ok:
            raise CommandError(
                'Сгенерированный документ невалиден: '
                + '; '.join(validation.errors[:10])
            )
        text = yaml.safe_dump(
            doc, allow_unicode=True, sort_keys=False,
            default_flow_style=False, width=1000,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(f'Записано: {path}'))
        self.stdout.write(validation.summary())
        for warning in validation.warnings:
            self.stdout.write(self.style.WARNING(warning))

    def _load(self, path: Path):
        if not path.exists():
            raise CommandError(f'Файл не найден: {path}')
        try:
            text = path.read_text(encoding='utf-8')
            return yaml.safe_load(text)
        except OSError as exc:
            raise CommandError(f'Не удалось прочитать {path}: {exc}') from exc
        except yaml.YAMLError as exc:
            raise CommandError(f'Некорректный YAML в {path}: {exc}') from exc

    def _drift(self, doc, *, include_all: bool) -> str | None:
        canonical = agent_registry.build_registry_document(
            include_all_positions=include_all,
        )
        if doc != canonical:
            return (
                'Файл расходится с генератором — перегенерируйте: '
                'manage.py institute_registry_v2 generate'
            )
        return None

    def _validate(self, path: Path, *, include_all: bool) -> None:
        problems = self._matrix_problems()
        if problems:
            raise CommandError(
                'Матрица v2 нарушена: ' + '; '.join(problems[:10])
            )
        doc = self._load(path)
        validation = agent_registry.validate_registry_document(doc)
        errors = list(validation.errors)
        drift = self._drift(doc, include_all=include_all)
        if drift:
            errors.append(drift)
        if errors:
            raise CommandError(
                f'Документ невалиден ({len(errors)} ошибок): '
                + '; '.join(errors[:10])
            )
        self.stdout.write(self.style.SUCCESS(
            f'{path}: {validation.summary()}'
        ))
        for warning in validation.warnings:
            self.stdout.write(self.style.WARNING(warning))

    def _summary(self, path: Path, *, include_all: bool) -> None:
        doc = self._load(path)
        validation = agent_registry.validate_registry_document(doc)
        by_stage = {stage: 0 for stage in agent_skills.STAGES}
        by_function = {function: 0 for function in agent_skills.FUNCTIONS}
        for spec in agent_skills.SKILLS:
            by_stage[spec.stage] += 1
            by_function[spec.function] += 1
        positions = agent_registry.seed_positions()
        origins = {
            agent_skills.POSITION_NEW: 0,
            agent_skills.POSITION_MERGED: 0,
            agent_skills.POSITION_RENAMED: 0,
        }
        for position in positions:
            origins[position.origin] = origins.get(position.origin, 0) + 1
        self.stdout.write(validation.summary())
        self.stdout.write(
            f'Должности v2 всего: {len(agent_skills.POSITIONS)}; в файле: '
            f'{validation.positions} (новых {origins[agent_skills.POSITION_NEW]}, '
            f'объединённых {origins[agent_skills.POSITION_MERGED]}, '
            f'переименованных {origins[agent_skills.POSITION_RENAMED]})'
        )
        self.stdout.write(f'Дисциплины: {len(agent_skills.DISCIPLINES)}; навыки: {len(agent_skills.SKILLS)}')
        self.stdout.write(f'Навыки по стадиям: {by_stage}')
        self.stdout.write(f'Навыки по функциям: {by_function}')
        if not validation.ok:
            self.stdout.write(self.style.ERROR(
                'Ошибки: ' + '; '.join(validation.errors[:10])
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                f'Совпадение с генератором: '
                f'{"да" if self._drift(doc, include_all=include_all) is None else "нет"}'
            ))
        for warning in validation.warnings:
            self.stdout.write(self.style.WARNING(warning))

