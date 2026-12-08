"""Разовая массовая зачистка старых писем разметкой «спам» (М-4-ХОЗ-1).

Команда для гигиены реестра: скрывает из работы старую корреспонденцию,
которая так и осталась необработанной. Это НЕ замена массовому действию
UI: там лимит 200 id на POST, здесь лимита нет — перебор идёт батчами
по 500 id по возрастанию pk, поэтому память не растёт на больших
выборках.

Правила отбора (решение задания):

- письма старше ``--before`` (по дате получения — локальная дата);
- только рабочие статусы ``new``/``classified``; ``in_task``,
  ``registered`` и ``archived`` не трогаются никогда;
- не трогаются письма с подтверждённой привязкой
  (``binding_confirmed_at``), с проектом/объектом и с подсказкой
  объекта — это уже «в работе», а не мусор;
- только письма, принадлежащие владельцу ящика (``mailbox`` задан), и
  только в пределах видимости этого владельца: скоуп — как у массовых
  операций, через ``services.visible_emails(owner)``; если у владельца
  ящика нет права «спам» (``services.can_mark_spam``), его письма
  пропускаются — команда не выдаёт прав, которых нет в веб-интерфейсе.

Режим по умолчанию — dry-run: только счётчики
«будет помечено спамом: N, пропущено: M (причины)». Реальное
выполнение — только с ``--yes`` (``--dry-run`` при этом побеждает:
явный dry-run всегда безопасен).

Идемпотентность: повторный запуск по той же дате не меняет состояние —
помеченные письма попадают в «уже в спаме», а ``UPDATE`` в этом прогоне
не выполняется вовсе.

В выводе — только итоговые счётчики, без тел/тем писем.

Примеры::

    python manage.py mail_cleanup_old --before 2026-01-01
    python manage.py mail_cleanup_old --before 2026-01-01 --mailbox 12
    python manage.py mail_cleanup_old --before 2026-01-01 --mailbox 12 --yes
"""

from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from mail.domain.models import IncomingEmail, Mailbox
from mail.domain.services import can_mark_spam, visible_emails

# Батч перебора: id по возрастанию pk. 500 — компромисс между числом
# запросов на выборку видимости и памятью (задание: батчи по 500 id).
BATCH_SIZE = 500

# Причины пропуска по статусу: короткие строки, в выводе — только они
# и количества (никаких тел писем).
SKIP_STATUS_REASONS = {
    IncomingEmail.Status.IN_TASK: 'в работе',
    IncomingEmail.Status.REGISTERED: 'зарегистрировано как документ',
    IncomingEmail.Status.ARCHIVED: 'закрыто',
    IncomingEmail.Status.SPAM: 'уже в спаме',
}


class _SkipCounter:
    """Причины пропуска: {причина: количество} + итог."""

    def __init__(self) -> None:
        self.reasons: dict[str, int] = {}

    def skip(self, reason: str, count: int = 1) -> None:
        if count > 0:
            self.reasons[reason] = self.reasons.get(reason, 0) + count

    @property
    def total(self) -> int:
        return sum(self.reasons.values())


class Command(BaseCommand):
    help = (
        'Разовая зачистка старых писем разметкой «спам»: статусы '
        'new/classified, старше --before, без привязки к объекту, '
        'в пределах прав владельца ящика. По умолчанию dry-run.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--before',
            required=True,
            help='Дата получения (YYYY-MM-DD): письма СТАРШЕ неё.',
        )
        parser.add_argument(
            '--mailbox',
            type=int,
            default=None,
            help='Ограничить одним рабочим ящиком (id Mailbox).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Только посчитать; ничего не менять (режим по умолчанию).',
        )
        parser.add_argument(
            '--yes',
            action='store_true',
            help='Выполнить реальное помечение одним UPDATE.',
        )

    # ------------------------------------------------------------------
    # Разбор аргументов
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_before(raw: str) -> date:
        try:
            return date.fromisoformat(str(raw).strip())
        except (TypeError, ValueError):
            raise CommandError(
                f'--before: ожидается дата YYYY-MM-DD, получено «{raw}».',
            ) from None

    @staticmethod
    def _resolve_mailbox(mailbox_id: int | None) -> Mailbox | None:
        if mailbox_id is None:
            return None
        try:
            return Mailbox.objects.select_related('user').get(pk=mailbox_id)
        except Mailbox.DoesNotExist:
            raise CommandError(f'--mailbox: ящик {mailbox_id} не найден.') from None

    # ------------------------------------------------------------------
    # Выборка и классификация
    # ------------------------------------------------------------------

    def _candidate_queryset(self, before: date, mailbox: Mailbox | None):
        """Все письма владельцев ящиков старше ``before``.

        Это «знаменатель» отчёта: команда показывает не только то, что
        пометит, но и сколько пропущено и почему. Ужесточение до
        new/classified идёт в классификации, чтобы причины были честными.
        """
        queryset = IncomingEmail.objects.filter(
            mailbox__isnull=False,
            received_at__date__lt=before,
        )
        if mailbox is not None:
            queryset = queryset.filter(mailbox=mailbox)
        return queryset

    @staticmethod
    def _visible_ids(owner, batch_ids: list[int]) -> set[int]:
        """Id батча, видимые владельцу ящика (скоуп массовых операций)."""
        return set(
            visible_emails(owner)
            .filter(pk__in=batch_ids)
            .values_list('pk', flat=True),
        )

    def _classify(self, rows, users, visible_by_owner, counter) -> list[int]:
        """Отбирает id к пометке; причины пропуска копит в ``counter``."""
        target: list[int] = []
        for row in rows:
            status = row['status']
            if status in SKIP_STATUS_REASONS:
                counter.skip(SKIP_STATUS_REASONS[status])
                continue
            if status not in (
                IncomingEmail.Status.NEW,
                IncomingEmail.Status.CLASSIFIED,
            ):
                counter.skip('не новый/отсортированный')
                continue
            if row['binding_confirmed_at'] is not None:
                counter.skip('привязка подтверждена')
                continue
            if row['project_id'] is not None:
                counter.skip('есть проект/объект')
                continue
            if row['suggested_object_id'] is not None:
                counter.skip('есть подсказка объекта')
                continue
            owner_id = row['mailbox__user_id']
            owner = users.get(owner_id)
            if owner is None or not can_mark_spam(owner):
                counter.skip('нет права «спам» у владельца ящика')
                continue
            if row['pk'] not in visible_by_owner.get(owner_id, set()):
                counter.skip('вне области видимости владельца')
                continue
            target.append(row['pk'])
        return target

    # ------------------------------------------------------------------
    # Основной проход
    # ------------------------------------------------------------------

    def handle(self, *args, **options):
        before = self._parse_before(options['before'])
        mailbox = self._resolve_mailbox(options.get('mailbox'))
        # По умолчанию — dry-run; реальное выполнение только с --yes.
        # Явный --dry-run всегда побеждает --yes.
        dry_run = bool(options.get('dry_run')) or not bool(options.get('yes'))

        counter = _SkipCounter()
        target: list[int] = []
        users: dict = {}
        visible_by_owner: dict[int, set[int]] = {}
        user_model = get_user_model()

        queryset = self._candidate_queryset(before, mailbox)
        last_pk = 0
        while True:
            rows = list(
                queryset
                .filter(pk__gt=last_pk)
                .order_by('pk')
                .values(
                    'pk',
                    'status',
                    'project_id',
                    'suggested_object_id',
                    'binding_confirmed_at',
                    'mailbox__user_id',
                )[:BATCH_SIZE],
            )
            if not rows:
                break
            last_pk = rows[-1]['pk']

            batch_ids = [row['pk'] for row in rows]
            owner_ids = {
                row['mailbox__user_id']
                for row in rows
                if row['mailbox__user_id'] is not None
            }
            for owner_id in owner_ids:
                if owner_id not in users:
                    users[owner_id] = user_model.objects.filter(pk=owner_id).first()
            for owner_id in owner_ids:
                owner = users.get(owner_id)
                visible_by_owner[owner_id] = (
                    set() if owner is None
                    else self._visible_ids(owner, batch_ids)
                )

            target.extend(
                self._classify(rows, users, visible_by_owner, counter),
            )

        processed = 0
        if not dry_run and target:
            # Один UPDATE в одной транзакции. Фильтр по статусам
            # оставлен для устойчивости к параллельной правке: письмо,
            # успевшее уйти в работу, не перезапишется.
            with transaction.atomic():
                processed = (
                    IncomingEmail.objects
                    .filter(
                        pk__in=target,
                        status__in=(
                            IncomingEmail.Status.NEW,
                            IncomingEmail.Status.CLASSIFIED,
                        ),
                    )
                    .update(
                        status=IncomingEmail.Status.SPAM,
                        updated_at=timezone.now(),
                    )
                )

        if dry_run:
            head = f'будет помечено спамом: {len(target)}'
        else:
            head = f'помечено спамом: {processed}'
        line = f'{head}, пропущено: {counter.total}'
        reasons = '; '.join(
            f'{reason}: {count}'
            for reason, count in counter.reasons.items()
            if count
        )
        if reasons:
            line += f' ({reasons})'
        self.stdout.write(line)
