"""``generate_mail_control_set`` — контрольный набор 200 писем (P-5).

Критерий P5: accuracy на контрольном наборе из 200 размеченных писем
≥ 85 %. Команда создаёт набор через сервисы реестра
(``create_incoming_email``), не через IMAP: письма получают
``is_control_set=True`` и ``control_gold_category`` (золотая разметка),
в метрики дашборда и очередь «Подтвердить» не входят.

Примеры:
    manage.py generate_mail_control_set --company-id 1
    manage.py generate_mail_control_set --company-id 1 --count 200 --reset
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from mail.domain.control_set import (
    CONTROL_SET_DEFAULT_COUNT,
    generate_control_set,
    resolve_control_company,
)


class Command(BaseCommand):
    help = (
        'Создаёт контрольный набор синтетических писем с золотой '
        'разметкой категорий (P-5, по умолчанию 200 писем).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--company-id',
            type=int,
            default=None,
            help='Компания набора (по умолчанию — единственная в БД).',
        )
        parser.add_argument(
            '--count',
            type=int,
            default=CONTROL_SET_DEFAULT_COUNT,
            help=f'Число писем (по умолчанию {CONTROL_SET_DEFAULT_COUNT}).',
        )
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Удалить прежний контрольный набор компании и создать заново.',
        )

    def handle(self, *args, **options):
        try:
            company = resolve_control_company(options['company_id'])
            report = generate_control_set(
                company,
                options['count'],
                reset=options['reset'],
            )
        except ValueError as error:
            raise CommandError(str(error)) from error

        self.stdout.write(
            f'Контрольный набор компании «{company.name}»: '
            f'писем {report["total"]} (создано {report["created"]}, '
            f'уже было {report["existing"]}, удалено {report["deleted"]}).'
        )
        self.stdout.write(
            f'Ящик набора: {report["account"].name} '
            f'({report["account"].login}@{report["account"].host}), '
            'неактивен — сбор его не опрашивает.'
        )
        distribution = ', '.join(
            f'{code}: {count}'
            for code, count in sorted(report['per_category'].items())
        )
        self.stdout.write(f'Золотое распределение: {distribution}.')
        self.stdout.write(
            'Дальше: manage.py run_mail_control_set --company-id '
            f'{company.pk} --fake (локальная проверка) '
            'или без --fake — по настроенному локальному провайдеру.'
        )
