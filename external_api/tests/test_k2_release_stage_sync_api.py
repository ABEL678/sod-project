"""Контрактные тесты приёма этапа выпуска — К2 (§5 контракта спайна, С4 + С12).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §1.3 (единый
перечень стадий), §2.2/§2.3 (единый конверт и перечень кодов), §5.1–5.5 (кто
создаёт этап, схема, шаги приёма, жизненный цикл, ответ на повтор), §5.2.1
(валидация ``section_scope``, пакет С12), §7.1–7.3 (версия факта, реестр,
поведение при повторе), §9 строки С4/С12.

Маршрут: ``POST /api/v1/projects/{code}/release-stage/sync/``, схема
``k2-stage-v1``, scope ``release-stage:sync``.

Матрица из постановки пакета (все пункты — отдельные тесты ниже):

* изоляция и доступ: нет токена → ``401``; нет scope → ``403``; чужой и
  несуществующий проект → ``404``;
* схема: тело не по §5.2 → ``422 payload_rejected``; стадия ``EP`` и legacy ``P``
  → ``422`` с ``details.reason="unknown_stage"``; **ноль записи** на отказе;
* область (С12): ``[]`` → ``422 empty_section_scope``; неизвестные коды →
  ``409 state_conflict`` с **полным** списком и ``accepted=0``; архивный раздел
  → ``200`` + ``details.warnings``; дубли — дедупликация в эхе; ``null`` — все
  разделы;
* вехи: поэлементный приём (новая/изменённая/пропавшая → ``cancelled``),
  отклонённая веха → ``partial`` с ``rejected[]`` при записи этапа; вехи
  живут **отдельной таблицей** (пакет С4-Б), поэтому их строки проверяются
  отдельным модулем ``test_k2_release_stage_milestones_api.py``;
* идемпотентность: тот же факт → ``duplicate`` без записи; новая версия
  (переименование, смена области) → ``ok`` и старая версия закрыта в реестре;
  откат → ``422 version_rollback``; та же версия с другим хешем → ``409
  idempotency_conflict``; ``Idempotency-Key`` → ``call_key``;
* реестр: строка ``object_type="release_stage"``, ``source="assistant"``,
  ``object_id`` = PK записи этапа;
* жизненный цикл: ``cancelled`` принимается и запись **не исчезает** (§5.4);
  ``DELETE``/``GET`` маршрута нет.
"""

import hashlib
import re

from django.contrib.auth import get_user_model
from django.test import TestCase

from external_api.models import ApiToken
from storage.domain.models import Company, Project, Section, UserProfile
from storage.domain.spine_models import (
    SpineExternalId,
    SpineReleaseStage,
    SpineReleaseStageMilestone,
)

User = get_user_model()

SYNC_URL = "/api/v1/projects/{code}/release-stage/sync/"

VERSION_RE = re.compile(r"^k2-stage-v1\.[0-9a-f]{12}$")

EXTERNAL_ID = "gip-stage-0123456789abcdef"
EXTERNAL_ID_2 = "gip-stage-fedcba9876543210"

APPROVED_AT = "2026-12-12T09:30:00Z"

# Маркер «токен не передан»: явный ``None`` означал бы «без заголовка», а
# умолчание — «взять токен по умолчанию».
_ANONYMOUS = object()


class ReleaseStageSyncTestBase(TestCase):
    """Две компании, проект с разделами: заготовка для всей матрицы."""

    def setUp(self):
        self.company = Company.objects.create(name="Компания К2")
        self.admin = User.objects.create_user("k2-admin", password="pass")
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": "admin", "company": self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code="K2-01",
            name="Проект К2",
            status="active",
            stage=Project.STAGE_PD,
            created_by=self.admin,
        )
        # Состав проекта (К0-a): два активных раздела и один архивный.
        self.section_ar = self._make_section("АР", order=1)
        self.section_kr = self._make_section("КР", order=2)
        self.section_archived = self._make_section(
            "ТХ",
            order=3,
            state=Section.STATE_ARCHIVED,
        )

        self.foreign_company = Company.objects.create(name="Чужая К2")
        self.foreign_admin = User.objects.create_user("k2-foreign", password="pass")
        UserProfile.objects.update_or_create(
            user=self.foreign_admin,
            defaults={"role": "admin", "company": self.foreign_company},
        )
        self.foreign_project = Project.objects.create(
            company=self.foreign_company,
            code="K2-FOREIGN",
            name="Чужой проект",
            status="active",
            stage=Project.STAGE_PD,
            created_by=self.foreign_admin,
        )

        self.token, self.raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.RELEASE_STAGE_SYNC,
            "k2-stage",
        )
        self.foreign_token, self.foreign_raw = self._make_token(
            self.foreign_company,
            self.foreign_admin,
            ApiToken.Scope.RELEASE_STAGE_SYNC,
            "k2-foreign-stage",
        )
        self.narrow_token, self.narrow_raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.PROJECTS_READ,
            "k2-read",
        )

    def _make_section(self, code, *, order, state=Section.STATE_ACTIVE):
        return Section.objects.create(
            project=self.project,
            code=code,
            full_code=f"{self.project.code}-{code}",
            name=f"Раздел {code}",
            order=order,
            state=state,
            origin=Section.ORIGIN_PRESET,
        )

    def _make_token(self, company, owner, scope, prefix):
        raw = f"{prefix}-{owner.pk}-secret"
        token = ApiToken.objects.create(
            company=company,
            name=f"К2 {scope}",
            token_prefix=raw[:8],
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=[scope],
            created_by=owner,
        )
        return token, raw

    def milestones(self, *items):
        """Полный набор вех (§5.2): ``(external_id, formulation, type, date)``."""
        if not items:
            items = (
                ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
            )
        return [
            {
                "external_id": item[0],
                "formulation": item[1],
                "milestone_type": item[2] if len(item) > 2 else None,
                "planned_date": item[3] if len(item) > 3 else None,
            }
            for item in items
        ]

    def payload(self, **overrides):
        """Тело этапа по §5.2 в минимально достаточном виде."""
        data = {
            "payload_version": "k2-stage-v1",
            "project_code": self.project.code,
            "external_id": EXTERNAL_ID,
            "name": "Этап ПД, выпуск 1",
            "stage": "PD",
            "status": "in_progress",
            "planned_start_date": "2027-01-10",
            "planned_end_date": "2027-03-31",
            "created_by_label": "Иванов Иван (ГИП)",
            "approved_at": APPROVED_AT,
            "milestones": self.milestones(),
            "notified_by_owner": True,
        }
        data.update(overrides)
        return data

    def post(self, data=None, *, raw=_ANONYMOUS, code=None, **extra):
        headers = {}
        token = self.raw if raw is _ANONYMOUS else raw
        if token is not None:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        headers.update(extra)
        return self.client.post(
            SYNC_URL.format(code=code or self.project.code),
            data if data is not None else self.payload(),
            content_type="application/json",
            **headers,
        )

    def registry(self, project=None):
        return SpineExternalId.objects.filter(
            project=project or self.project,
            object_type=SpineExternalId.ObjectType.RELEASE_STAGE,
        )

    def stages(self, project=None):
        return SpineReleaseStage.objects.filter(project=project or self.project)

    def stage(self):
        return self.stages().get(external_id=EXTERNAL_ID)

    def milestone_rows(self, project=None):
        """Строки вех этапа из **отдельной таблицы** (§5.3 шаг 3, пакет С4-Б)."""
        return SpineReleaseStageMilestone.objects.filter(
            stage__project=project or self.project,
        ).order_by("external_id")

    def milestone_facts(self):
        """Факты вех этапа: те же признаки, что в схеме §5.2, плюс ``state``.

        Снимка вех в записи этапа больше нет (миграция ``0063``), поэтому
        тесты читают состояние вех из таблицы, а не из JSON-поля.
        """
        return [
            {
                "external_id": row.external_id,
                "formulation": row.formulation,
                "milestone_type": row.milestone_type,
                "planned_date": (
                    row.planned_date.isoformat() if row.planned_date else None
                ),
                "state": row.state,
            }
            for row in self.milestone_rows()
        ]

    def assertNoWrite(self, project=None):
        """Ноль записи на отказе: этап, его вехи и строка реестра."""
        project = project or self.project
        self.assertEqual(self.stages(project).count(), 0)
        self.assertEqual(self.milestone_rows(project).count(), 0)
        self.assertEqual(self.registry(project).count(), 0)


class ReleaseStageAuthTests(ReleaseStageSyncTestBase):
    """Шаг 1 §5.3: аутентификация, scope и изоляция компании (§2, §5.1)."""

    def test_without_token_unauthorized(self):
        response = self.post(raw=None)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["code"], "unauthorized")
        self.assertNoWrite()

    def test_token_without_release_stage_scope_forbidden(self):
        response = self.post(raw=self.narrow_raw)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json()["code"], "forbidden")
        self.assertNoWrite()

    def test_foreign_project_not_found(self):
        """Чужой проект — честный ``404``, а не ``403`` (§5.3 шаг 1)."""
        response = self.post(
            self.payload(project_code=self.foreign_project.code),
            code=self.foreign_project.code,
        )

        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(response.json()["code"], "not_found")
        self.assertNoWrite()
        self.assertNoWrite(self.foreign_project)

    def test_foreign_company_cannot_push_into_sod_project(self):
        response = self.post(raw=self.foreign_raw)

        self.assertEqual(response.status_code, 404, response.content)
        self.assertNoWrite()

    def test_unknown_project_not_found(self):
        response = self.post(code="NO-SUCH-PROJECT")

        self.assertEqual(response.status_code, 404)
        self.assertNoWrite()

    def test_get_method_not_allowed(self):
        """Удаления и чтения этапа на маршруте нет — только приём (§5.4)."""
        response = self.client.get(
            SYNC_URL.format(code=self.project.code),
            HTTP_AUTHORIZATION=f"Bearer {self.raw}",
        )

        self.assertEqual(response.status_code, 405)
        self.assertNoWrite()


class ReleaseStageStageTests(ReleaseStageSyncTestBase):
    """Стадия этапа: только ``PP``/``PD``/``RD``, ``EP`` не принимается (§1.3)."""

    def test_ep_rejected_as_unknown_stage(self):
        response = self.post(self.payload(stage="EP"))

        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["code"], "payload_rejected")
        self.assertEqual(body["details"], {"reason": "unknown_stage"})
        self.assertNoWrite()

    def test_legacy_p_alias_not_accepted_on_write(self):
        """``P`` — алиас «только на чтении» (§1.3 правило 4), К2 — запись."""
        response = self.post(self.payload(stage="P"))

        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(response.json()["details"], {"reason": "unknown_stage"})
        self.assertNoWrite()

    def test_all_three_stages_accepted(self):
        for index, stage in enumerate(("PP", "PD", "RD")):
            with self.subTest(stage=stage):
                response = self.post(
                    self.payload(
                        stage=stage,
                        external_id=f"gip-stage-{index:016x}",
                    ),
                )
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.json()["status"], "ok")

        self.assertEqual(self.stages().count(), 3)
        self.assertEqual(
            sorted(self.stages().values_list("stage", flat=True)),
            ["PD", "PP", "RD"],
        )


class ReleaseStageSectionScopeTests(ReleaseStageSyncTestBase):
    """С12: валидация ``section_scope`` (§5.2.1)."""

    def test_empty_scope_rejected_as_empty_section_scope(self):
        response = self.post(self.payload(section_scope=[]))

        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["code"], "payload_rejected")
        self.assertEqual(body["details"], {"reason": "empty_section_scope"})
        self.assertNoWrite()

    def test_unknown_codes_give_state_conflict_with_full_list(self):
        response = self.post(
            self.payload(section_scope=["АР", "НЕТ1", "НЕТ2"]),
        )

        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], "state_conflict")
        self.assertEqual(
            body["details"]["unknown_section_codes"],
            ["НЕТ1", "НЕТ2"],
        )
        # §5.2.1: ответ с ошибкой отдаёт ``accepted=0`` — приём не начат.
        self.assertEqual(body["accepted"], 0)
        self.assertNoWrite()

    def test_unknown_code_from_foreign_project_is_conflict(self):
        """Код чужого проекта — тоже «нет в составе», а не «свой» (§5.2.1)."""
        Section.objects.create(
            project=self.foreign_project,
            code="СС",
            full_code="K2-FOREIGN-СС",
            name="Раздел чужого проекта",
            order=1,
        )

        response = self.post(self.payload(section_scope=["СС"]))

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            response.json()["details"]["unknown_section_codes"],
            ["СС"],
        )
        self.assertNoWrite()

    def test_absent_scope_means_whole_project(self):
        response = self.post(self.payload())

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(response.json()["details"]["section_scope"])
        self.assertIsNone(self.stage().section_scope)

    def test_null_scope_means_whole_project(self):
        response = self.post(self.payload(section_scope=None))

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(response.json()["details"]["section_scope"])
        self.assertIsNone(self.stage().section_scope)

    def test_known_codes_are_stored_and_echoed(self):
        response = self.post(self.payload(section_scope=["АР", "КР"]))

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["details"]["section_scope"],
            ["АР", "КР"],
        )
        self.assertEqual(self.stage().section_scope, ["АР", "КР"])

    def test_duplicates_are_deduplicated_silently(self):
        response = self.post(
            self.payload(section_scope=["АР", "КР", "АР", "КР"]),
        )

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["details"]["section_scope"], ["АР", "КР"])
        self.assertEqual(body["details"]["warnings"], [])
        self.assertEqual(self.stage().section_scope, ["АР", "КР"])

    def test_archived_section_is_warning_not_refusal(self):
        response = self.post(self.payload(section_scope=["АР", "ТХ"]))

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(
            body["details"]["warnings"],
            ["archived_section_in_scope"],
        )
        self.assertEqual(body["details"]["archived_section_codes"], ["ТХ"])
        self.assertEqual(self.stage().section_scope, ["АР", "ТХ"])

    def test_unknown_code_refuses_even_when_other_codes_are_valid(self):
        """Молчаливое выбрасывание неизвестного кода запрещено (§5.2.1)."""
        response = self.post(self.payload(section_scope=["АР", "ХХХ"]))

        self.assertEqual(response.status_code, 409)
        self.assertNoWrite()


class ReleaseStageApplyTests(ReleaseStageSyncTestBase):
    """Шаги 2, 3, 6 §5.3: запись этапа, вехи, регистрация в реестре."""

    def test_stage_is_written_into_thin_record(self):
        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["accepted"], 2)
        self.assertEqual(body["duplicates"], 0)
        self.assertEqual(body["rejected"], [])
        self.assertRegex(body["payload_version"], VERSION_RE)

        stage = self.stage()
        self.assertEqual(stage.name, "Этап ПД, выпуск 1")
        self.assertEqual(stage.stage, "PD")
        self.assertEqual(stage.status, "in_progress")
        self.assertEqual(stage.planned_start_date.isoformat(), "2027-01-10")
        self.assertEqual(stage.created_by_label, "Иванов Иван (ГИП)")
        self.assertTrue(stage.notified_by_owner)
        self.assertEqual(stage.payload_version, body["payload_version"])
        self.assertEqual(len(self.milestone_facts()), 2)
        self.assertEqual(
            [item["state"] for item in self.milestone_facts()],
            ["active", "active"],
        )

    def test_registry_row_is_release_stage_of_this_stage(self):
        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        row = self.registry().get()
        stage = self.stage()
        self.assertEqual(row.source, "assistant")
        self.assertEqual(row.external_id, EXTERNAL_ID)
        self.assertEqual(row.object_id, str(stage.pk))
        self.assertEqual(row.payload_version, response.json()["payload_version"])
        self.assertTrue(row.is_active)

    def test_idempotency_key_is_stored_as_call_key(self):
        response = self.post(HTTP_IDEMPOTENCY_KEY="call-777")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.registry().get().call_key, "call-777")

    def test_key_longer_than_contract_limit_is_422(self):
        response = self.post(HTTP_IDEMPOTENCY_KEY="k" * 101)

        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(response.json()["code"], "payload_rejected")
        self.assertNoWrite()

    def test_key_of_exactly_100_is_accepted(self):
        response = self.post(HTTP_IDEMPOTENCY_KEY="k" * 100)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.registry().get().call_key, "k" * 100)

    def test_new_milestone_is_added(self):
        self.post()
        payload = self.payload(
            milestones=self.milestones(
                ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
                ("gip-ms-3", "Приёмка этапа", "acceptance", "2027-04-01"),
            ),
        )
        response = self.post(payload)

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["duplicates"], 2)
        self.assertEqual(len(self.milestone_facts()), 3)

    def test_changed_milestone_is_updated(self):
        self.post()
        response = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД (уточнено)", "approval", "2027-02-05"),
                    ("gip-ms-2", "Передача в экспертизу", "handover", "2027-03-01"),
                ),
            ),
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["accepted"], 1)
        updated = {
            item["external_id"]: item
            for item in self.milestone_facts()
        }["gip-ms-1"]
        self.assertEqual(updated["formulation"], "Согласование ПД (уточнено)")
        self.assertEqual(updated["planned_date"], "2027-02-05")

    def test_absent_milestone_is_cancelled_not_deleted(self):
        """§5.3 шаг 3: пропавшая веха → ``cancelled``, строка остаётся."""
        self.post()
        response = self.post(
            self.payload(
                milestones=self.milestones(
                    ("gip-ms-1", "Согласование ПД", "approval", "2027-02-01"),
                ),
            ),
        )

        self.assertEqual(response.status_code, 200, response.content)
        states = {
            item["external_id"]: item["state"]
            for item in self.milestone_facts()
        }
        self.assertEqual(states["gip-ms-1"], "active")
        self.assertEqual(states["gip-ms-2"], "cancelled")
        # Удаления нет: отменённая веха — по-прежнему строка таблицы (§5.4).
        self.assertEqual(self.milestone_rows().count(), 2)

    def test_rejected_milestone_gives_partial_and_stage_is_written(self):
        """§5.3: ``partial`` возможен только при отклонённых вехах."""
        payload = self.payload(
            milestones=[
                {
                    "external_id": "gip-ms-1",
                    "formulation": "Согласование ПД",
                    "milestone_type": "approval",
                    "planned_date": "2027-02-01",
                },
                {
                    "external_id": "gip-ms-bad",
                    "milestone_type": "approval",
                    "planned_date": "2027-02-01",
                },
            ],
        )
        response = self.post(payload)

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(len(body["rejected"]), 1)
        self.assertEqual(body["rejected"][0]["external_id"], "gip-ms-bad")
        # Запись этапа при ``partial`` выполняется полностью (§5.3).
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.registry().count(), 1)
        self.assertEqual(len(self.milestone_facts()), 1)

    def test_partial_does_not_break_registry_version(self):
        payload = self.payload(
            milestones=[{"external_id": "gip-ms-bad"}],
        )
        response = self.post(payload)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "partial")
        self.assertRegex(
            self.registry().get().payload_version,
            VERSION_RE,
        )


class ReleaseStageIdempotencyTests(ReleaseStageSyncTestBase):
    """§5.5, §7.3: повтор, новая версия, откат и конфликт версии."""

    def test_same_fact_is_duplicate_without_write(self):
        first = self.post()
        self.assertEqual(first.status_code, 200, first.content)

        second = self.post()

        self.assertEqual(second.status_code, 200, second.content)
        body = second.json()
        self.assertEqual(body["status"], "duplicate")
        self.assertEqual(body["accepted"], 0)
        self.assertEqual(body["payload_version"], first.json()["payload_version"])
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.registry().count(), 1)
        self.assertEqual(self.registry().filter(is_active=True).count(), 1)

    def test_rename_is_new_version_of_same_stage(self):
        """§5.4: переименование — новая версия, а не новый этап."""
        first = self.post()
        response = self.post(self.payload(name="Этап ПД, выпуск 1 (уточн.)"))

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertNotEqual(body["payload_version"], first.json()["payload_version"])
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.stage().name, "Этап ПД, выпуск 1 (уточн.)")
        self.assertEqual(self.registry().count(), 2)
        self.assertEqual(self.registry().filter(is_active=True).count(), 1)

    def test_scope_change_is_new_version_not_new_stage(self):
        """§7.1: смена области — реквизит этапа, а не его личность."""
        self.post()
        response = self.post(self.payload(section_scope=["АР"]))

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.stage().section_scope, ["АР"])
        self.assertEqual(self.registry().filter(is_active=True).count(), 1)

    def test_scope_rollback_is_version_rollback(self):
        """§7.1: возврат области к прежнему значению — откат, а не повтор."""
        self.post(self.payload(section_scope=["АР"]))
        self.post(self.payload(section_scope=["АР", "КР"]))
        response = self.post(self.payload(section_scope=["АР"]))

        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["code"], "version_rollback")
        # Запись не откатилась и не задвоилась: активная версия — прежняя.
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.stage().section_scope, ["АР", "КР"])
        self.assertEqual(self.registry().filter(is_active=True).count(), 1)

    def test_same_version_other_hash_is_idempotency_conflict(self):
        """§7.3: та же версия факта с другим хешем — ``409``, записи нет.

        Версия факта выводится из его хеша, поэтому штатным путём этот код
        недостижим: пару «та же версия, другой хеш» даёт только расхождение
        данных в реестре (метка ``payload_hash`` разошлась с версией). Ровно
        это и проверяем — конверт обязан быть ``idempotency_conflict``, а
        запись этапа не должна измениться (транзакция откатывается).
        """
        first = self.post()
        version = first.json()["payload_version"]
        row = self.registry().get()
        row.payload_hash = "0" * 64
        row.save(update_fields=["payload_hash"])

        # Тот же самый конверт: версия совпадает со строкой реестра, хеш — нет.
        response = self.post()

        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(body["code"], "idempotency_conflict")
        self.assertEqual(body["details"], {"external_id": EXTERNAL_ID})
        self.assertEqual(self.stage().name, "Этап ПД, выпуск 1")
        self.assertEqual(self.stage().payload_version, version)
        self.assertEqual(self.registry().filter(is_active=True).count(), 1)

    def test_same_external_id_in_two_projects_does_not_conflict(self):
        first = self.post()
        self.assertEqual(first.status_code, 200, first.content)

        payload = self.payload(
            project_code=self.foreign_project.code,
            name="Этап чужого проекта",
        )
        response = self.post(
            payload,
            raw=self.foreign_raw,
            code=self.foreign_project.code,
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.stages(self.foreign_project).count(), 1)


class ReleaseStageLifecycleTests(ReleaseStageSyncTestBase):
    """§5.4: этап не исчезает бесследно — ``closed``/``cancelled`` остаются."""

    def test_closed_stage_stays_written(self):
        self.post()
        response = self.post(self.payload(status="closed"))

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.stage().status, "closed")
        self.assertEqual(self.stages().count(), 1)

    def test_cancelled_stage_stays_written(self):
        self.post()
        response = self.post(self.payload(status="cancelled"))

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(self.stage().status, "cancelled")
        # Инвариант §5.4: этап в СОД не может исчезнуть — записи нет удаления.
        self.assertEqual(self.stages().count(), 1)
        self.assertEqual(self.registry().count(), 2)

    def test_actual_dates_and_goal_candidate_are_stored(self):
        response = self.post(
            self.payload(
                actual_start_date="2027-01-12",
                goal_candidate={
                    "formulation": "Выпустить ПД в производство работ",
                    "approved_at": APPROVED_AT,
                },
            ),
        )

        self.assertEqual(response.status_code, 200, response.content)
        stage = self.stage()
        self.assertEqual(stage.actual_start_date.isoformat(), "2027-01-12")
        self.assertEqual(
            stage.goal_candidate["formulation"],
            "Выпустить ПД в производство работ",
        )
        self.assertEqual(
            stage.goal_candidate["approved_at"],
            "2026-12-12T09:30:00Z",
        )


class ReleaseStageAtomicityTests(ReleaseStageSyncTestBase):
    """Атомарность §5.3: любой отказ — ноль записи, запись не портится."""

    def test_failed_scope_does_not_touch_existing_stage(self):
        self.post(self.payload(name="Прежнее название", section_scope=["АР"]))
        before = self.stage().payload_version

        response = self.post(
            self.payload(name="Новое название", section_scope=["АР", "НЕТ"]),
        )

        self.assertEqual(response.status_code, 409, response.content)
        stage = self.stage()
        self.assertEqual(stage.name, "Прежнее название")
        self.assertEqual(stage.section_scope, ["АР"])
        self.assertEqual(stage.payload_version, before)
        self.assertEqual(self.registry().count(), 1)

    def test_registry_refusal_rolls_back_stage_write(self):
        """Отказ реестра откатывает и запись этапа (§5.3, атомарность).

        Возврат к прежде отправленному факту — откат версии (§7.1), и запись
        этапа при этом не должна «уехать» на откатную версию: транзакция
        откатывает её целиком.
        """
        self.post(self.payload(name="Этап ПД, выпуск 1"))
        second = self.post(self.payload(name="Этап ПД, выпуск 1 (уточн.)"))
        self.assertEqual(second.status_code, 200, second.content)
        version = second.json()["payload_version"]

        # Возврат к прежнему названию = прежний факт = откат (§7.1).
        response = self.post(self.payload(name="Этап ПД, выпуск 1"))

        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(response.json()["code"], "version_rollback")
        stage = self.stage()
        self.assertEqual(stage.name, "Этап ПД, выпуск 1 (уточн.)")
        self.assertEqual(stage.payload_version, version)
        self.assertEqual(self.registry().filter(is_active=True).count(), 1)

    def test_ep_refusal_leaves_no_trace(self):
        self.post(self.payload(stage="EP"))

        self.assertNoWrite()
