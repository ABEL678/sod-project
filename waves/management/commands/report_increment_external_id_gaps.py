"""``manage.py report_increment_external_id_gaps`` — комплекты без ``external_id``.

Отчёт по дополнению 2.6 контракта спайна (`К3-6`): §4 требует непустого
``external_id`` в строке ``increments[]``, а при его отсутствии снимок К3
**честно отказывает** `409` (`docs/SPINE_CONTRACTS_K1_K5.md`, §2.3, §4).
Команда отвечает на вопрос «есть ли такие комплекты сейчас» **до** того, как
отказ сработает на живом запросе ГИПа.

Ничего не пишет и не чинит — только читает и печатает (правило В11: сначала
отчёт, потом миграция/ограничение). ``0`` в итоговой строке — норма; иное
значение означает, что данные разошлись с инвариантом и отказ `409` реален.
"""

from django.core.management.base import BaseCommand

from storage.domain.models import Project
from waves.domain.increment_id_gaps import collect_gaps


class Command(BaseCommand):
    help = (
        'Отчёт о комплектах без external_id (в реестре spine_external_id и в '
        'поле Increment.external_id пусто) — предохранитель снимка К3, §4.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--project',
            dest='project_code',
            default=None,
            help='Код проекта: считать только по нему (по умолчанию — все).',
        )

    def handle(self, *args, **options):
        code = options.get('project_code')
        project = None
        if code:
            project = Project.objects.filter(code=code).first()
            if project is None:
                self.stdout.write(f'Проект {code!r} не найден — отчёт не снят.')
                return

        gaps = collect_gaps(project)
        scope = f'проект {code}' if code else 'все проекты'
        self.stdout.write('Комплекты без external_id (К3-6, §4)')
        self.stdout.write(f'Область: {scope}. Источник: реестр, затем поле.')
        for gap in gaps:
            self.stdout.write(
                f"  {gap['project_code']}: комплект pk={gap['increment_id']} "
                f"номер {gap['number']}"
            )
        self.stdout.write('')
        if not gaps:
            self.stdout.write(
                'Итого комплектов без external_id: 0 — инвариант §4 держится, '
                'снимок К3 отказывать не будет.'
            )
            return
        self.stdout.write(
            f'Итого комплектов без external_id: {len(gaps)} — снимок К3 по их '
            'этапам вернёт 409 state_conflict с перечнем (§2.3, §4). '
            'Исправление — бэкфилл/повторное присвоение идентификатора.'
        )
