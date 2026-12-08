"""Идемпотентный пересбор LLM-подсказок по письмам без подсказки (P-7в-fix).

Команда для восстановления очереди после сбоя модели/воркера: выбирает
письма, у которых нет ``suggested_category`` и нет отметки очереди
``classification_queued_at``, ставит их в очередь P-5 (и, если брокер
доступен, отправляет Celery-задачу). Повторный запуск ничего не
дублирует: уже стоящие в очереди письма пропускаются.

Использование::

    python manage.py requeue_mail_classification
    python manage.py requeue_mail_classification --limit 100 --dry-run
    python manage.py requeue_mail_classification --no-dispatch
    python manage.py requeue_mail_classification --company 1

Закрытые статусы (spam/archived) и контрольный набор P-5 не трогаются:
это не рабочая переписка/работа по ним завершена. Команда только
ставит письма в очередь — LLM синхронно не вызывается.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db.models import Q

from mail.domain.classify import schedule_email_classify
from mail.domain.models import IncomingEmail


class Command(BaseCommand):
    help = (
        'Ставит в очередь LLM-сортировки письма без подсказки '
        '(идемпотентно; повторный запуск не дублирует очередь).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=500,
            help='Сколько писем обработать за запуск (по умолчанию 500).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Только показать, сколько писем будет поставлено в очередь.',
        )
        parser.add_argument(
            '--no-dispatch',
            action='store_true',
            help=(
                'Не отправлять Celery-задачу: только отметка в БД '
                '(письма разберёт Beat).'
            ),
        )
        parser.add_argument(
            '--company',
            type=int,
            default=None,
            help='Ограничить компанией (id).',
        )

    def _base_queryset(self, company_id: int | None):
        """Письма без подсказки, не закрытые и не контрольный набор."""
        queryset = (
            IncomingEmail.objects
            .filter(
                Q(suggested_category__isnull=True)
                | Q(suggested_category=''),
                is_control_set=False,
            )
            .exclude(status__in=(
                IncomingEmail.Status.SPAM,
                IncomingEmail.Status.ARCHIVED,
            ))
        )
        if company_id is not None:
            queryset = queryset.filter(company_id=company_id)
        return queryset

    def _queryset(self, company_id: int | None):
        return (
            self._base_queryset(company_id)
            .filter(classification_queued_at__isnull=True)
            .order_by('received_at', 'pk')
        )

    def handle(self, *args, **options):
        limit = max(int(options.get('limit') or 0), 0)
        dry_run = bool(options.get('dry_run'))
        dispatch = not bool(options.get('no_dispatch'))
        company_id = options.get('company')

        queryset = self._queryset(company_id)
        total = queryset.count()
        ids = list(queryset.values_list('pk', flat=True)[:limit])

        if dry_run:
            self.stdout.write(
                f'Без подсказки и вне очереди: {total}; '
                f'будет поставлено (лимит {limit}): {len(ids)}.'
            )
            return

        queued = 0
        for email_id in ids:
            if schedule_email_classify(email_id, enqueue=dispatch):
                queued += 1

        already_queued = (
            self._base_queryset(company_id)
            .filter(classification_queued_at__isnull=False)
            .count()
        )
        # Повторная очередь: письма, которые уже стоят в очереди, но
        # подсказки всё ещё нет (сбой модели/воркера). Команда их не
        # дублирует — они разберутся штатным Beat/задачей.
        self.stdout.write(
            f'Поставлено в очередь: {queued} из {len(ids)} '
            f'(всего кандидатов: {total}, уже в очереди: '
            f'{already_queued}, отправка Celery: '
            f'{"да" if dispatch else "нет"}).'
        )
