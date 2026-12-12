"""Воспроизведение ответа по ``Idempotency-Key`` — §7.3 контракта (M-3).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §7.2 (``call_key``
— диагностика реестра) и §7.3: «СОД обязан читать заголовок, сохранять его и при
повторе того же ключа с тем же ``payload_hash`` отвечать тем же результатом в
течение 24 ч».

До правки заголовок только писался в ``spine_external_id.call_key``, а повтор
``partial``-приёма возвращал ``duplicate`` с пустым ``rejected[]``: перечень
отклонённых вех — единственное, по чему ГИП чинит заявку, — из ответа исчезал.
Здесь проверяется, что:

* повтор того же тела с тем же ключом отдаёт **дословно** прежний ответ,
  включая ``partial`` с ``rejected[]``;
* воспроизведение ничего не пишет: ни этап, ни вехи, ни реестр (``updated_at``
  не двигается);
* ключ с другим фактом воспроизведения не даёт — запрос обрабатывается заново;
* окно 24 ч истекает и воспроизведения больше нет;
* без заголовка журнал ответов не растёт (совместимость 4A–4D).

Модуль отдельный — правило репозитория «файл ≤ 800 строк»: базовое окружение
— ``test_k2_release_stage_sync_api.py``.
"""

from datetime import timedelta

from django.utils import timezone

from external_api.tests.test_k2_release_stage_sync_api import (
    ReleaseStageSyncTestBase,
)
from storage.domain.spine_models import SpineReleaseStageCall

CALL_KEY = "call:" + "a" * 40


class ReleaseStageIdempotencyReplayTests(ReleaseStageSyncTestBase):
    """§7.3: тот же ключ + тот же факт → тот же сохранённый результат."""

    def partial_payload(self):
        """Конверт с отклонённой вехой: ``partial`` + ``rejected[]`` (§5.3)."""
        return self.payload(
            milestones=[
                {
                    "external_id": "gip-ms-1",
                    "formulation": "Согласование ПД",
                    "milestone_type": "approval",
                    "planned_date": "2027-02-01",
                },
                {
                    "external_id": "gip-ms-bad",
                    "formulation": "Передача в экспертизу",
                    "planned_date": "01.03.2027",
                },
            ],
        )

    def calls(self):
        return SpineReleaseStageCall.objects.filter(project=self.project)

    def test_partial_repeat_by_same_key_replays_rejected(self):
        """Повтор ``partial`` тем же ключом возвращает прежний ``rejected[]``."""
        first = self.post(self.partial_payload(), HTTP_IDEMPOTENCY_KEY=CALL_KEY)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()["status"], "partial")
        self.assertEqual(
            [item["external_id"] for item in first.json()["rejected"]],
            ["gip-ms-bad"],
        )
        self.assertEqual(self.calls().count(), 1)

        second = self.post(self.partial_payload(), HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json(), first.json())
        # Ровно одна строка журнала: повтор переиспользует ключ, а не плодит.
        self.assertEqual(self.calls().count(), 1)

    def test_replay_writes_nothing(self):
        """Воспроизведение не пишет ни этап, ни вехи, ни реестр (§7.3)."""
        self.post(self.partial_payload(), HTTP_IDEMPOTENCY_KEY=CALL_KEY)
        stage = self.stage()
        stage_written = stage.updated_at
        milestone_rows = list(
            self.milestone_rows().values_list("external_id", "updated_at"),
        )
        registry_rows = self.registry().count()
        calls = self.calls().count()

        self.post(self.partial_payload(), HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        self.assertEqual(self.stage().updated_at, stage_written)
        self.assertEqual(
            list(self.milestone_rows().values_list("external_id", "updated_at")),
            milestone_rows,
        )
        self.assertEqual(self.registry().count(), registry_rows)
        self.assertEqual(self.calls().count(), calls)

    def test_same_key_with_other_fact_is_processed_again(self):
        """Тот же ключ с другим телом — не повтор, а новая отправка (§7.3)."""
        first = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)
        self.assertEqual(first.json()["status"], "ok")

        second = self.post(
            self.payload(name="Этап ПД, выпуск 1 (уточн.)"),
            HTTP_IDEMPOTENCY_KEY=CALL_KEY,
        )

        self.assertEqual(second.status_code, 200, second.content)
        body = second.json()
        self.assertEqual(body["status"], "ok")
        self.assertNotEqual(body["payload_version"], first.json()["payload_version"])
        # Журнал помнит последний ответ по этому ключу.
        self.assertEqual(self.calls().count(), 1)
        self.assertEqual(
            self.calls().get().payload_hash,
            self.registry().get(is_active=True).payload_hash,
        )

    def test_replay_after_window_of_24_hours_is_gone(self):
        """Окно §7.3 истекло — ответ обрабатывается заново, а не воспроизводится."""
        first = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)
        self.assertEqual(first.json()["status"], "ok")
        call = self.calls().get()
        call.updated_at = timezone.now() - timedelta(hours=25)
        SpineReleaseStageCall.objects.filter(pk=call.pk).update(
            updated_at=call.updated_at,
        )

        second = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        self.assertEqual(second.status_code, 200, second.content)
        # Факт тот же, но воспроизведения нет — штатный повтор §7.3.
        self.assertEqual(second.json()["status"], "duplicate")
        self.assertEqual(second.json()["accepted"], 0)

    def test_replay_within_window_keeps_saved_answer(self):
        """В пределах 24 ч воспроизведение работает (контроль к тесту окна)."""
        first = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)
        call = self.calls().get()
        call.updated_at = timezone.now() - timedelta(hours=23)
        SpineReleaseStageCall.objects.filter(pk=call.pk).update(
            updated_at=call.updated_at,
        )

        second = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json(), first.json())

    def test_replay_answers_even_after_fact_drift(self):
        """Повтор отправки отвечает прежним результатом, а не ``version_rollback``.

        Сетевой сбой — ровно тот случай, ради которого §7.3 требует окна 24 ч:
        пока ответ терялся, этап мог уехать на новую версию (переименование), и
        повтор первой отправки без журнала выглядел бы откатом версии
        (``422``). С журналом приходит тот же ответ, что и в первый раз.
        """
        first = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)
        self.assertEqual(first.json()["status"], "ok")
        drifted = self.post(self.payload(name="Этап ПД, выпуск 1 (уточн.)"))
        self.assertEqual(drifted.json()["status"], "ok")

        second = self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json(), first.json())

    def test_no_header_keeps_journal_empty(self):
        """Отсутствие заголовка не отвергается и журнал не наполняет (§7.3)."""
        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.calls().count(), 0)
        self.assertEqual(self.registry().get().call_key, "")

    def test_saved_body_carries_full_answer(self):
        """Сохранённое тело — ровно ответ §5.3 шага 6, а не его часть."""
        response = self.post(self.partial_payload(), HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        body = response.json()
        saved = self.calls().get().response
        self.assertEqual(saved["status"], body["status"])
        self.assertEqual(saved["accepted"], body["accepted"])
        self.assertEqual(saved["duplicates"], body["duplicates"])
        self.assertEqual(saved["rejected"], body["rejected"])
        self.assertEqual(saved["payload_version"], body["payload_version"])
        self.assertEqual(
            saved["archived_section_codes"],
            body["details"]["archived_section_codes"],
        )
        self.assertEqual(saved["section_scope"], body["details"]["section_scope"])

    def test_foreign_project_key_does_not_leak(self):
        """Журнал изолирован по проекту (§7.2, изоляция)."""
        self.post(HTTP_IDEMPOTENCY_KEY=CALL_KEY)

        response = self.post(
            self.payload(
                project_code=self.foreign_project.code,
                name="Этап чужого проекта",
            ),
            raw=self.foreign_raw,
            code=self.foreign_project.code,
            HTTP_IDEMPOTENCY_KEY=CALL_KEY,
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            SpineReleaseStageCall.objects.filter(
                project=self.foreign_project,
            ).count(),
            1,
        )
        self.assertEqual(self.calls().count(), 1)

    def test_refusal_by_schema_saves_nothing(self):
        """Отказ — ноль записи, включая журнал ответов (§5.3, атомарность)."""
        response = self.post(
            self.payload(stage="EP"),
            HTTP_IDEMPOTENCY_KEY=CALL_KEY,
        )

        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(self.calls().count(), 0)
