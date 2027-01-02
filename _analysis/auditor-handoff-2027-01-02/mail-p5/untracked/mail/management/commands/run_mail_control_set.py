"""``run_mail_control_set`` — прогон контрольного набора и accuracy (P-5).

Классифицирует набор тем же путём, что боевой конвейер
(``classify_email``: подсказка в ``suggested_category`` + журнал LLM),
и печатает accuracy по категориям и confusion-списки.

Провайдер: локальный (``MAIL_CLASSIFY_LLM_*``) — по умолчанию; для
локальной проверки без сети — ``--fake`` (детерминированный
fake-провайдер, настоящую модель не заменяет и качество не оценивает).

Примеры:
    manage.py run_mail_control_set --company-id 1 --fake
    manage.py run_mail_control_set --company-id 1
    manage.py run_mail_control_set --company-id 1 --limit 20 --fake
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from mail.domain.control_set import (
    resolve_control_company,
    run_control_set,
)


class Command(BaseCommand):
    help = (
        'Классифицирует контрольный набор писем и печатает accuracy '
        'по категориям и confusion-списки (P-5).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--company-id',
            type=int,
            default=None,
            help='Компания набора (по умолчанию — единственная в БД).',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=0,
            help='Ограничить число писем прогона (0 — весь набор).',
        )
        parser.add_argument(
            '--fake',
            action='store_true',
            help=(
                'Использовать fake-провайдер (офлайн, детерминированный) '
                'вместо локальной модели.'
            ),
        )

    def handle(self, *args, **options):
        try:
            company = resolve_control_company(options['company_id'])
        except ValueError as error:
            raise CommandError(str(error)) from error

        if options['fake']:
            from mail.adapters.fake_classify import FakeMailClassifyProvider

            provider = FakeMailClassifyProvider()
        else:
            from mail.adapters.classify_llm import get_mail_classify_provider

            provider = get_mail_classify_provider()
            if provider is None:
                raise CommandError(
                    'Локальная модель не настроена '
                    '(MAIL_CLASSIFY_LLM_BASE_URL пуст). Для локальной '
                    'проверки запустите с --fake; настоящий прогон — '
                    'по настроенному локальному провайдеру.'
                )

        report = run_control_set(
            company,
            provider,
            limit=options['limit'] or None,
        )
        total = report['total']
        if not total:
            raise CommandError(
                'Контрольный набор пуст: сначала выполните '
                'generate_mail_control_set.'
            )

        provider_name = getattr(provider, 'name', 'unknown')
        provider_model = getattr(provider, 'model', '') or '—'
        accuracy = report['accuracy']
        target = report['target']
        met = accuracy is not None and accuracy >= target
        self.stdout.write(
            f'Контрольный набор компании «{company.name}»: писем {total}.'
        )
        self.stdout.write(
            f'Провайдер: {provider_name} ({provider_model}).'
        )
        self.stdout.write(
            f'Точность (accuracy): {accuracy * 100:.1f}% '
            f'({report["correct"]}/{total}); '
            f'планка ≥ {target * 100:.0f}% — '
            f'{"достигнута" if met else "НЕ достигнута"}.'
        )
        self.stdout.write('По категориям:')
        for code in sorted(report['per_category']):
            bucket = report['per_category'][code]
            share = (
                bucket['correct'] / bucket['total'] * 100
                if bucket['total'] else 0.0
            )
            self.stdout.write(
                f'  {code}: {bucket["correct"]}/{bucket["total"]} '
                f'({share:.1f}%)'
            )
        self.stdout.write('Ошибки (confusion):')
        if not report['confusion']:
            self.stdout.write('  нет — все письма классифицированы верно.')
        else:
            for gold in sorted(report['confusion']):
                pairs = ', '.join(
                    f'{predicted}: {count}'
                    for predicted, count in sorted(
                        report['confusion'][gold].items(),
                    )
                )
                self.stdout.write(f'  {gold} → {pairs}')
        self.stdout.write(
            'Примечание: подсказки сохранены в suggested_category писем; '
            'категория и статус письма моделью не менялись (правило 9, В12).'
        )
