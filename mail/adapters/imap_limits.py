"""Общие настройки IMAP-цикла поллера Mailbox (P-2-fix-2, F-8).

Одна реализация для адаптера (``imap_mailbox``) и лока
(``mailbox_lock``): бюджет времени цикла и сетевой таймаут читаются
из settings одинаково, чтобы TTL лока не разъезжался с фактическим
бюджетом при правке одной из копий (аудит dd92ffc, F-3/F-8).
"""

from __future__ import annotations

from django.conf import settings

# Минимум бюджета — защита от нулевого/отрицательного значения.
MIN_CYCLE_BUDGET = 30.0
DEFAULT_CYCLE_BUDGET = 240.0
DEFAULT_IMAP_TIMEOUT = 60

# Запас на разбор/сохранение писем после выборки (с). Бюджет ограничивает
# только сетевую выборку; обработка уже скачанных писем идёт после неё.
# Константа (не настройка) — аудит dd92ffc, F-5.
MAILBOX_CYCLE_PROCESSING_MARGIN = 600


def imap_timeout() -> int:
    """Таймаут сети IMAP (с), MAIL_IMAP_TIMEOUT; минимум 1 с."""
    try:
        return max(
            int(getattr(settings, 'MAIL_IMAP_TIMEOUT', DEFAULT_IMAP_TIMEOUT)
                or DEFAULT_IMAP_TIMEOUT),
            1,
        )
    except (TypeError, ValueError):
        return DEFAULT_IMAP_TIMEOUT


def cycle_budget() -> float:
    """Бюджет времени цикла поллера (с), MAILBOX_CYCLE_TIME_BUDGET.

    При исчерпании бюджет останавливает выборку новых писем; остаток
    добирается следующим циклом (watermark — по последнему выбранному
    письму, без потерь). Минимум 30 с.
    """
    try:
        return max(
            float(getattr(settings, 'MAILBOX_CYCLE_TIME_BUDGET',
                        DEFAULT_CYCLE_BUDGET) or DEFAULT_CYCLE_BUDGET),
            MIN_CYCLE_BUDGET,
        )
    except (TypeError, ValueError):
        return DEFAULT_CYCLE_BUDGET


def cycle_timeout_bound() -> float:
    """Верхняя оценка сетевой части цикла (с) для TTL лока.

    До первой проверки дедлайна выполняются connect/login/select/search
    (до 4 таймаутов), после выборки — logout; при дедлайне текущий FETCH
    успевает завершиться. Строгая оценка: ``max(4×T, B + 2×T)``, где
    B — бюджет, T — MAIL_IMAP_TIMEOUT (аудит dd92ffc, F-3).
    """
    timeout = imap_timeout()
    budget = cycle_budget()
    return max(4.0 * timeout, budget + 2.0 * timeout)


def mailbox_lock_ttl(poll_interval: int) -> int:
    """TTL лока поллера: выше worst-case сетевой части цикла + запас.

    ``cycle_timeout_bound() + MAILBOX_CYCLE_PROCESSING_MARGIN``; TTL не
    меньше прежнего правила ``poll_interval × 2`` и минимум 60 с. Запас
    на разбор/сохранение уже скачанных писем — константа 600 с (не
    настройка; аудит dd92ffc, F-5).
    """
    return max(
        int(poll_interval or 0) * 2,
        int(cycle_timeout_bound() + MAILBOX_CYCLE_PROCESSING_MARGIN),
        60,
    )
