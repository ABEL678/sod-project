"""Служебная команда диспетчера ReviewTask (S-14): восстановление и запуск.

Не человеческая панель находок (S-17): это операторская команда для
зависших задач, повторной отправки queued-задач и синхронного запуска одной
задачи. Вся логика — в ``institute.domain.services.dispatcher``.
"""

from django.core.management.base import BaseCommand, CommandError

from institute.domain.services import dispatcher
from institute.domain.services.dispatcher import DispatchError


class Command(BaseCommand):
    help = (
        'Диспетчер задач сверки (S-14): --recover (зависшие running-задачи), '
        '--dispatch-queued (повторно отправить queued в Celery), '
        '--run-task ID (одна попытка синхронно в этом процессе).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--recover', action='store_true',
            help='Восстановить running-задачи с истёкшей арендой.',
        )
        parser.add_argument(
            '--dispatch-queued', action='store_true',
            help='Повторно отправить queued-задачи в Celery.',
        )
        parser.add_argument(
            '--run-task', type=int, default=None, metavar='ID',
            help='Выполнить одну попытку queued-задачи синхронно в этом процессе.',
        )
        parser.add_argument(
            '--limit', type=int, default=100,
            help='Предел задач за вызов для --recover/--dispatch-queued (по умолчанию 100).',
        )
        parser.add_argument(
            '--no-enqueue', action='store_true',
            help='При --recover не отправлять возвращённые в очередь задачи в Celery.',
        )

    def handle(self, *args, **options):
        did_work = False
        limit = options['limit']
        if limit is None or limit < 1:
            raise CommandError('--limit должен быть целым числом >= 1.')
        if options['recover']:
            report = dispatcher.recover_stale_tasks(
                limit=limit, enqueue=not options['no_enqueue'],
            )
            self.stdout.write(
                f'recover: requeued={len(report.requeued)} failed={len(report.failed)} '
                f'(ids: {list(report.requeued)} / {list(report.failed)})'
            )
            did_work = True
        if options['dispatch_queued']:
            ids = dispatcher.dispatch_queued_tasks(limit=limit)
            self.stdout.write(f'dispatch-queued: {len(ids)} (ids: {list(ids)})')
            did_work = True
        if options['run_task'] is not None:
            try:
                task = dispatcher.process_review_task(options['run_task'])
            except DispatchError as exc:
                raise CommandError(str(exc)) from exc
            if task is None:
                self.stdout.write(
                    f'run-task #{options["run_task"]}: не захвачена (нет задачи или не queued).'
                )
            else:
                # Eager-режим: вложенный повтор в on_commit мог изменить статус
                # после возврата process_review_task — печатаем фактическое состояние.
                task.refresh_from_db()
                self.stdout.write(
                    f'run-task #{task.pk}: status={task.status} attempts={task.attempts} '
                    f'manual_review_required={task.manual_review_required} '
                    f'failure_reason={task.failure_reason or "-"}'
                )
            did_work = True
        if not did_work:
            raise CommandError(
                'Укажите одно из действий: --recover, --dispatch-queued или --run-task ID.'
            )
