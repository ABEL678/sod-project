"""Вехи этапа выпуска — отдельной таблицей (пакет С4-Б, §5.3 шаг 3).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.2 (схема
``milestones[]`` — четыре признака: ``external_id``, ``formulation``,
``milestone_type``, ``planned_date``), §5.3 шаги 2–3 и 6 (upsert записи этапа,
поштучный приём вех, ответ ``{status, accepted, duplicates, rejected[],
payload_version}``), §5.4 (ничего не исчезает бесследно), §7.1–7.3 (версия на
факт, повтор).

Решение владельца от 15.12.2026: «отдельная таблица вех». Здесь проверяется
то, чего снимок JSON в записи этапа дать не мог:

* веха — строка ``spine_release_stage_milestone`` со связью на запись этапа, а
  снимка в записи этапа больше нет (один источник правды);
* повтор с теми же ``external_id`` даёт ``duplicates`` и **ни одной** записи;
* отменённая веха остаётся строкой и реактивируется возвратом в полный набор;
* отклонённая веха не создаёт строки (``partial`` + запись этапа, §5.3);
* атомарный отказ по области даёт ноль строк вех (§5.3).

Модуль отдельный — правило репозитория «файл ≤ 800 строк»: базовое окружение
и остальная матрица — ``test_k2_release_stage_sync_api.py``.
"""

from django.db.models.fields.reverse_related import ManyToOneRel

from external_api.tests.test_k2_release_stage_sync_api import (
    EXTERNAL_ID_2,
    ReleaseStageSyncTestBase,
)
from storage.domain.spine_models import (
    SpineReleaseStage,
    SpineReleaseStageMilestone,
)


class ReleaseStageMilestoneTableTests(ReleaseStageSyncTestBase):
    """Вехи живут строками таблицы; снимка в записи этапа нет."""

    def test_milestones_live_in_own_table_and_snapshot_is_gone(self):
        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        stage = self.stage()
        rows = list(self.milestone_rows())
        self.assertEqual(len(rows), 2)
        self.assertEqual({row.stage_id for row in rows}, {stage.pk})
        self.assertEqual(
            [row.external_id for row in rows],
            ["gip-ms-1", "gip-ms-2"],
        )
        # Один источник правды: снимка вех в записи этапа больше нет —
        # ``milestones`` как имя осталось только обратной связью новой
        # таблицы, а не JSON-колонкой записи этапа.
        self.assertNotIn(
            "milestones",
            [field.name for field in SpineReleaseStage._meta.concrete_fields],
        )
        relation = SpineReleaseStage._meta.get_field("milestones")
        self.assertIsInstance(relation, ManyToOneRel)
        self.assertIs(relation.related_model, SpineReleaseStageMilestone)
        self.assertEqual(
            [row.formulation for row in rows],
            ["Согласование ПД", "Передача в экспертизу"],
        )

    def test_row_carries_fact_hash_and_version_of_stage(self):
        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        stage = self.stage()
        for row in self.milestone_rows():
            self.assertRegex(row.payload_hash, r"^[0-9a-f]{64}$")
            self.assertEqual(row.payload_version, stage.payload_version)
            self.assertIsNotNone(row.created_at)
            self.assertIsNotNone(row.updated_at)

    def test_repeat_with_same_external_ids_gives_duplicates(self):
        """Повтор того же набора: ``accepted=0``, ``duplicates`` — по вехам."""
        first = self.post()
        self.assertEqual(first.json()["accepted"], 2)
        before = list(self.milestone_rows().values_list("updated_at", "state"))

        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "duplicate")
        self.assertEqual(body["accepted"], 0)
        self.assertEqual(body["duplicates"], 2)
        self.assertEqual(body["payload_version"], first.json()["payload_version"])
        # Повтор не пишет ни строки: ни новых, ни перезаписи времени.
        self.assertEqual(self.milestone_rows().count(), 2)
        self.assertEqual(
            list(self.milestone_rows().values_list("updated_at", "state")),
            before,
        )

    def test_repeated_external_id_inside_one_set_is_duplicate(self):
        """Адрес строки — ``external_id``: второй экземпляр того же — повтор."""
        payload = self.payload(
            milestones=self.milestones(
                ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
            ),
        )
        response = self.post(payload)

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["accepted"], 2)
        self.assertEqual(body["duplicates"], 1)
        self.assertEqual(self.milestone_rows().count(), 2)

    def test_cancelled_milestone_is_row_and_reactivates(self):
        """Отмена — состояние строки, а не удаление; возврат — снова ``active``."""
        self.post()
        cancelled = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ),
            ),
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        self.assertEqual(
            self.milestone_rows().get(external_id="gip-ms-2").state,
            "cancelled",
        )

        response = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                    ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
                    ("gip-ms-3", "Приёмка этапа", "acceptance", "2027-04-01"),
                ),
            ),
        )

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        # Вернувшаяся веха записывается заново (accepted), новая — тоже.
        self.assertEqual(body["accepted"], 2)
        self.assertEqual(
            self.milestone_rows().get(external_id="gip-ms-2").state,
            "active",
        )
        self.assertEqual(self.milestone_rows().count(), 3)

    def test_rejected_milestone_creates_no_row(self):
        payload = self.payload(
            milestones=[
                {
                    "external_id": "gip-ms-1",
                    "formulation": "Согласование ПД",
                    "milestone_type": "approval",
                    "planned_date": "2027-02-01",
                },
                {"external_id": "gip-ms-bad", "planned_date": "не-дата"},
            ],
        )
        response = self.post(payload)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "partial")
        self.assertEqual(
            [row.external_id for row in self.milestone_rows()],
            ["gip-ms-1"],
        )

    def test_rejected_milestone_does_not_cancel_accepted_one(self):
        """M-1 аудита С4+С12: отказ по вехе не гасит уже принятую.

        Основание для ``cancelled`` — **отсутствие** ``external_id`` в полном
        наборе (§5.3 шаг 3). Элемент, который присутствует, но не прошёл
        разбор, уходит в ``rejected[]``, и уже принятый факт этапа от него не
        меняется: ни состояния вехи, ни версии этапа, ни строки реестра.
        """
        first = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ),
            ),
        )
        self.assertEqual(first.status_code, 200, first.content)
        version = self.stage().payload_version
        updated_at = self.stage().updated_at
        registry_rows = self.registry().count()

        # Тот же ``external_id``, но с испорченной датой: элемент отклонён.
        response = self.post(
            self.payload(
                milestones=[
                    {
                        "external_id": "gip-ms-1",
                        "formulation": "Согласование ПД",
                        "milestone_type": "approval",
                        "planned_date": "01.02.2027",
                    },
                ],
            ),
        )

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(
            [item["external_id"] for item in body["rejected"]],
            ["gip-ms-1"],
        )
        # Веха осталась активной: её прислали, значит отменять нечего.
        self.assertEqual(
            self.milestone_rows().get(external_id="gip-ms-1").state,
            "active",
        )
        # Факт этапа не изменился: ни новой версии, ни записи, ни строки
        # реестра — повтор не выглядит принятым заново.
        self.assertEqual(self.stage().payload_version, version)
        self.assertEqual(self.stage().updated_at, updated_at)
        self.assertEqual(self.registry().count(), registry_rows)
        self.assertEqual(body["payload_version"], version)

    def test_duplicate_counts_active_milestones_only(self):
        """MINOR-3 аудита С4+С12: счётчик повтора считает активные вехи.

        Отменённая веха остаётся строкой, но принятым элементом конверта не
        является, поэтому «повторов» в ответе ровно столько, сколько активных
        вех набора, а не сколько всего строк.
        """
        self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                    ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
                    ("gip-ms-3", "Приёмка этапа", "acceptance", "2027-04-01"),
                ),
            ),
        )
        cancelled = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                    ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
                ),
            ),
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        self.assertEqual(
            self.milestone_rows().get(external_id="gip-ms-3").state,
            "cancelled",
        )

        response = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                    ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
                ),
            ),
        )

        body = response.json()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(body["status"], "duplicate")
        self.assertEqual(body["accepted"], 0)
        # Две активные вехи из трёх строк — вот счётчик повтора.
        self.assertEqual(body["duplicates"], 2)

    def test_scope_refusal_leaves_no_milestone_rows(self):
        """Атомарность §5.3: отказ по области — ноль записи, включая вехи."""
        response = self.post(
            self.payload(milestones=self.milestones(), section_scope=["НЕТ"]),
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(self.milestone_rows().count(), 0)
        self.assertNoWrite()

    def test_milestones_of_two_stages_do_not_mix(self):
        self.post()
        second = self.post(
            self.payload(
                external_id=EXTERNAL_ID_2,
                name="Этап ПД, выпуск 2",
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ),
            ),
        )

        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(self.milestone_rows().count(), 3)
        self.assertEqual(
            self.milestone_rows()
            .filter(stage__external_id=EXTERNAL_ID_2)
            .count(),
            1,
        )
