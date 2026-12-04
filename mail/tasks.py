"""Celery-задачи почтового контура (P-2, Спека P2).

``fetch_mail_all`` — сбор по всем активным ящикам: расписание —
CELERY_BEAT_SCHEDULE['mail-fetch-all'] (тик раз в минуту), фактический
интервал каждого ящика — EmailAccount.poll_interval (по умолчанию 300 с),
проверяется в сервисе (mail.domain.services._fetch_due); параллельные
запуски одного ящика отсекаются локом (порт FetchLock, боевой адаптер —
Redis, TTL = poll_interval × 2). Именованное имя задачи
('mail.tasks.fetch_mail_all') — стабильное для beat_schedule и ручного
запуска (паттерн storage.tasks).

Тонкие обёртки: вся логика (идемпотентность, watermark, счётчики
останова, алерты) — в mail/domain/services.py («гексагон лайт»).
В тестах Celery — eager-режим без брокера (CELERY_TASK_ALWAYS_EAGER=True
по умолчанию в settings; правило 7 задания P-2/P-3).
"""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='mail.tasks.fetch_mail_all')
def fetch_mail_all() -> int:
    """Сбор почты всех активных ящиков (Celery Beat, тик раз в минуту).

    Возвращает число ящиков с успешным/состоявшимся циклом: отчёт
    целиком уходит в лог (без секретов) — лимит, пропуски, остановы.
    Исключения наружу не поднимаются: один «мертвый» ящик не должен
    останавливать сбор остальных.
    """
    from mail.domain.services import fetch_mail_all as fetch_all

    try:
        reports = fetch_all()
    except Exception as error:  # noqa: BLE001 —Beat-задача не должна умирать
        logger.error('fetch_mail_all: сбор не выполнен: %s: %s', type(error).__name__, error)
        return 0
    for report in reports:
        if report.get('failed'):
            logger.error(
                'fetch_mail_all: %s — останов: %s',
                report.get('account'), report.get('error'),
            )
        elif report.get('skipped'):
            logger.info(
                'fetch_mail_all: %s — пропуск (%s)',
                report.get('account'), report.get('reason'),
            )
        else:
            logger.info(
                'fetch_mail_all: %s — fetched=%s created=%s skipped=%s',
                report.get('account'), report.get('fetched'),
                report.get('created'), report.get('skipped'),
            )
    return sum(1 for report in reports if not report.get('failed') and not report.get('skipped'))


@shared_task(name='mail.tasks.classify_queued_emails')
def classify_queued_emails() -> dict:
    """Разбор очереди LLM-сортировки (P-5, Спека P5).

    Beat тикает раз в минуту; за тик классифицируется не больше
    ``MAIL_CLASSIFY_QUEUE_BATCH`` писем. Конвейер сбора только ставит
    письма в очередь (``classification_queued_at``) — LLM в момент
    сбора не вызывается. Если локальная модель не настроена/недоступна,
    письма остаются в очереди (она копится, письма в new — критерий P5).
    Исключения наружу не поднимаются: Beat-задача не должна умирать.
    """
    from mail.domain.classify import process_classification_queue

    try:
        counts = process_classification_queue()
    except Exception as error:  # noqa: BLE001 — Beat-задача не должна умирать
        logger.error(
            'classify_queued_emails: разбор очереди не выполнен: %s: %s',
            type(error).__name__, error,
        )
        return {
            'processed': 0, 'hinted': 0, 'skipped': 0,
            'errors': 0, 'remaining': 0,
        }
    if counts['processed']:
        logger.info(
            'classify_queued_emails: обработано=%s подсказок=%s '
            'ошибок=%s в очереди=%s',
            counts['processed'], counts['hinted'],
            counts['errors'], counts['remaining'],
        )
    return counts

