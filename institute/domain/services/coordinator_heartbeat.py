"""Heartbeat аренды исполняемого прогона скилла (S-31a, MAJOR-1).

Фоновый daemon-поток периодически продлевает аренду ``ReviewTask`` (если
передан захват S-14), ``SkillRun`` и его ``running``-шагов, пока синхронный
handler/LLM-шаг ещё не вернул управление. Продление условное: по статусу,
владельцу и номеру попытки. Терминальный/отменённый прогон или задача,
равно как и чужая попытка, не продлеваются — поток выставляет ``lost`` и
завершается. ``stop()`` вызывается из ``finally`` исполнителя.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)
from institute.domain.models import ReviewTask, ReviewTaskStatus

logger = logging.getLogger(__name__)


class LeaseHeartbeat:
    """Периодическое продление аренды одной попытки исполнения."""

    def __init__(
        self, *, run_id: int, run_worker: str, run_attempt: int,
        lease_seconds: float, interval_seconds: float,
        task_claim: tuple[int, str, int] | None = None,
    ):
        self.run_id = run_id
        self.run_worker = run_worker
        self.run_attempt = run_attempt
        self.lease_seconds = max(float(lease_seconds), 0.1)
        self.interval_seconds = max(float(interval_seconds), 0.01)
        self.task_claim = task_claim
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def lost(self) -> bool:
        return self._lost.is_set()

    @property
    def alive(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def start(self) -> 'LeaseHeartbeat':
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name=f'skill-run-heartbeat-{self.run_id}', daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(self.interval_seconds + 5.0, 5.0))
            if thread.is_alive():  # БД-вызов завис: поток daemon, не блокируем воркер.
                logger.warning('SkillRun #%s: heartbeat-поток не завершился вовремя.', self.run_id)

    def _run(self) -> None:
        try:
            close_old_connections()
            while not self._stop.wait(self.interval_seconds):
                try:
                    ok = self.beat()
                except Exception:  # noqa: BLE001 — временный сбой БД не должен ронять исполнение
                    logger.exception('SkillRun #%s: ошибка heartbeat аренды.', self.run_id)
                    continue
                if not ok:
                    self._lost.set()
                    return
        finally:
            try:
                connection.close()
            except Exception:  # noqa: BLE001 — закрытие соединения потока
                pass

    def beat(self, now=None) -> bool:
        """Одним атомарным апдейтом продлить аренду, если владение ещё наше."""
        now = now or timezone.now()
        expires = now + timedelta(seconds=self.lease_seconds)
        with transaction.atomic():
            if self.task_claim is not None:
                task_id, task_worker, task_attempt = self.task_claim
                task_updated = ReviewTask.objects.filter(
                    pk=task_id,
                    status=ReviewTaskStatus.RUNNING,
                    worker_id=task_worker,
                    attempts=task_attempt,
                ).update(lease_expires_at=expires, updated_at=now)
                if not task_updated:
                    transaction.set_rollback(True)
                    return False
            run_updated = SkillRun.objects.filter(
                pk=self.run_id,
                status=SkillRunStatus.RUNNING,
                worker_id=self.run_worker,
                attempts=self.run_attempt,
            ).update(lease_expires_at=expires, updated_at=now)
            if not run_updated:
                transaction.set_rollback(True)
                return False
            SkillRunStep.objects.filter(
                run_id=self.run_id,
                status=SkillRunStepStatus.RUNNING,
                worker_id=self.run_worker,
            ).update(lease_expires_at=expires, updated_at=now)
            return True

    def confirm_alive(self) -> bool:
        """Синхронная проверка владения прямо перед записью результата шага."""
        if self._lost.is_set():
            return False
        ok = self.beat()
        if not ok:
            self._lost.set()
        return ok


def heartbeat_interval_seconds(lease_seconds: float) -> float:
    """Интервал heartbeat: настройка (если > 0) либо треть аренды."""
    from django.conf import settings

    raw = getattr(settings, 'INSTITUTE_COORDINATOR_HEARTBEAT_INTERVAL_SECONDS', 0) or 0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0:
        return max(value, 0.01)
    return max(float(lease_seconds) / 3.0, 0.05)
