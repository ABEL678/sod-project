"""P-5: контрольный набор 200 писем — генерация и прогон accuracy.

Проверяется:
- generate_mail_control_set создаёт 200 писем через сервисы реестра,
  с золотой разметкой по 7 категориям, идемпотентно, с --reset;
- письма набора не входят в очередь «Подтвердить» и метрики дашборда;
- run_mail_control_set печатает accuracy по категориям и confusion;
- без настроенного локального провайдера и без --fake — CommandError
  (внешняя модель для сортировки не используется).
"""

from __future__ import annotations

from collections import Counter
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from mail.domain.control_set import (
    CONTROL_ACCOUNT_HOST,
    CONTROL_SET_CATEGORY_ORDER,
    generate_control_set,
    run_control_set,
)
from mail.adapters.fake_classify import FakeMailClassifyProvider
from mail.domain.models import EmailAccount, IncomingEmail
from mail.domain.services import (
    mail_dashboard_metrics,
    pending_confirmation_count,
)
from mail.tests.base import MailTestBase


class ControlSetGenerationTests(MailTestBase):
    def test_generate_200_set_and_idempotent(self):
        out = StringIO()
        call_command(
            'generate_mail_control_set',
            '--company-id', str(self.company.pk),
            '--count', '200',
            stdout=out,
        )
        emails = IncomingEmail.objects.filter(
            company=self.company, is_control_set=True,
        )
        self.assertEqual(emails.count(), 200)
        self.assertEqual(
            set(emails.values_list('control_gold_category', flat=True)),
            set(CONTROL_SET_CATEGORY_ORDER),
        )
        counts = Counter(
            emails.values_list('control_gold_category', flat=True),
        )
        self.assertEqual(sum(counts.values()), 200)
        # 200 = 7×28 + 4: четыре категории по 29, три по 28.
        self.assertEqual(sorted(counts.values()), [28, 28, 28, 29, 29, 29, 29])
        # Рег. № «П-YY-N» выдал сервис реестра (не IMAP).
        self.assertTrue(all(email.registered_no for email in emails))
        account = EmailAccount.objects.get(
            company=self.company, host=CONTROL_ACCOUNT_HOST,
        )
        self.assertFalse(account.active)
        self.assertIn('создано 200', out.getvalue())

        # Повторный вызов — без дублей (message_id детерминированы).
        out2 = StringIO()
        call_command(
            'generate_mail_control_set',
            '--company-id', str(self.company.pk),
            stdout=out2,
        )
        self.assertEqual(
            IncomingEmail.objects.filter(
                company=self.company, is_control_set=True,
            ).count(),
            200,
        )
        self.assertIn('создано 0', out2.getvalue())
        self.assertIn('уже было 200', out2.getvalue())

    def test_generate_reset_recreates_set(self):
        generate_control_set(self.company, 7)
        out = StringIO()
        call_command(
            'generate_mail_control_set',
            '--company-id', str(self.company.pk),
            '--count', '7',
            '--reset',
            stdout=out,
        )
        self.assertIn('удалено 7', out.getvalue())
        self.assertEqual(
            IncomingEmail.objects.filter(
                company=self.company, is_control_set=True,
            ).count(),
            7,
        )

    def test_generate_requires_company_when_several(self):
        with self.assertRaises(CommandError):
            call_command('generate_mail_control_set', stdout=StringIO())

    def test_control_emails_not_in_queue_or_metrics(self):
        generate_control_set(self.company, 7)
        run_control_set(self.company, FakeMailClassifyProvider())
        self.assertEqual(pending_confirmation_count(self.company), 0)
        metrics = mail_dashboard_metrics(self.company, 7)
        self.assertEqual(metrics['volume'], 0)
        self.assertEqual(metrics['manual_total'], 0)
        self.assertEqual(metrics['overdue_count'], 0)
        # Подсказки сохранены в suggested_category, категория/статус — нет.
        for email in IncomingEmail.objects.filter(
            company=self.company, is_control_set=True,
        ):
            self.assertIsNotNone(email.suggested_category)
            self.assertIsNone(email.category)
            self.assertEqual(email.status, IncomingEmail.Status.NEW)


class ControlSetRunTests(MailTestBase):
    def setUp(self):
        super().setUp()
        generate_control_set(self.company, 21)

    def test_run_prints_accuracy_and_confusion(self):
        out = StringIO()
        call_command(
            'run_mail_control_set',
            '--company-id', str(self.company.pk),
            '--fake',
            stdout=out,
        )
        text = out.getvalue()
        self.assertIn('Точность (accuracy)', text)
        self.assertIn('планка ≥ 85%', text)
        self.assertIn('По категориям:', text)
        self.assertIn('Ошибки (confusion):', text)
        for code in CONTROL_SET_CATEGORY_ORDER:
            self.assertIn(f'{code}: ', text)
        self.assertIn('Провайдер: fake', text)
        # Fake-провайдер согласован с шаблонами набора: 21/21.
        self.assertIn('100.0%', text)
        self.assertIn('достигнута', text)

    def test_run_accuracy_by_category(self):
        report = run_control_set(
            self.company, FakeMailClassifyProvider(),
        )
        self.assertEqual(report['total'], 21)
        self.assertGreaterEqual(report['accuracy'], 0.85)
        for code in CONTROL_SET_CATEGORY_ORDER:
            bucket = report['per_category'][code]
            self.assertEqual(bucket['total'], 3, code)
            self.assertEqual(bucket['correct'], 3, code)
        self.assertEqual(report['confusion'], {})

    def test_full_200_set_accuracy_meets_target(self):
        """Критерий P5: accuracy ≥ 85 % на контрольном наборе 200 писем.

        Прогон fake-провайдером — проверка конвейера «набор → подсказка →
        accuracy», а не оценка качества модели: настоящий прогон
        выполняет владелец на локальном провайдере.
        """
        generate_control_set(self.company, 200)
        report = run_control_set(self.company, FakeMailClassifyProvider())
        self.assertEqual(report['total'], 200)
        self.assertEqual(
            IncomingEmail.objects.filter(
                company=self.company, is_control_set=True,
            ).count(),
            200,
        )
        # Fake согласован с шаблонами набора: все 200 — верно.
        self.assertEqual(report['accuracy'], 1.0)
        self.assertGreaterEqual(report['accuracy'], report['target'])
        for code in CONTROL_SET_CATEGORY_ORDER:
            bucket = report['per_category'][code]
            self.assertEqual(bucket['correct'], bucket['total'], code)

    def test_run_limit(self):
        out = StringIO()
        call_command(
            'run_mail_control_set',
            '--company-id', str(self.company.pk),
            '--limit', '7',
            '--fake',
            stdout=out,
        )
        self.assertIn('писем 7', out.getvalue())

    def test_run_without_local_provider_raises(self):
        with override_settings(MAIL_CLASSIFY_LLM_BASE_URL=''):
            with self.assertRaises(CommandError) as context:
                call_command(
                    'run_mail_control_set',
                    '--company-id', str(self.company.pk),
                    stdout=StringIO(),
                )
        self.assertIn('--fake', str(context.exception))

    def test_run_empty_set_raises(self):
        IncomingEmail.objects.filter(
            company=self.company, is_control_set=True,
        ).delete()
        with self.assertRaises(CommandError):
            call_command(
                'run_mail_control_set',
                '--company-id', str(self.company.pk),
                '--fake',
                stdout=StringIO(),
            )
