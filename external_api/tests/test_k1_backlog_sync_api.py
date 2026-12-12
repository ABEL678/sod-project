"""Контрактные тесты приёма состава работ — К1 вниз (§1.1, §3.5, §13).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.6: §1.1 (состав
работ и оценки нормо-часов — правда ГИП, ``BacklogItem``, приёмник СОД, ключ
обмена ``external_id`` ГИП), §3.5/§13 (``section_code`` валидируется по
актуальному составу К0-a; ошибка по коду — отклонение **одного** элемента, а не
конверта; «приём поэлементный, ``accepted/duplicates/rejected``; реестр
заполняется»), §7.1–7.3 (версия факта, реестр, повтор), §2.3 (конверт, П3 —
пустой успешный ответ запрещён).

Маршрут: ``POST /api/v1/projects/{code}/backlog/sync/``, схема
``k1-backlog-v1``, scope ``backlog:sync``.

Матрица (каждый пункт — отдельный тест ниже):

* доступ и изоляция: нет токена → ``401``; нет scope → ``403``; чужой и
  несуществующий проект → ``404`` и ноль записи;
* happy path: два элемента приняты, строки хранилища и реестра записаны,
  ``accepted=2``, ответ непустой (П3);
* поэлементные отклонения: один плохой элемент (нет ``formulation``, приоритет
  вне 1–5, испорченная оценка) → ``partial``, остальные приняты;
* ``section_code`` вне К0-a → элемент в ``rejected[]`` с
  ``details.reason="unknown_section_code"``, пакет не отброшен (§3.5);
  архивный раздел → элемент принят + ``details.warnings``;
* идемпотентность: тот же факт → ``duplicate`` без новых строк; изменение
  факта → ``ok``, старая версия закрыта в реестре (§7.3);
* реестр: строка ``object_type="backlog_item"``, ``source="assistant"``,
  ``object_id`` = PK строки хранилища, ``call_key`` = ``Idempotency-Key``;
* пустой ``items`` → ``422 payload_rejected`` с ``details.reason="empty_items"``
  (П3), ноль записи;
* пределы длин сверены с отправителем: ``formulation`` 1000 символов —
  принимается (B2), 1001 — отказ элемента; критерий DoD — свой предел с
  позицией в причине (I4);
* дубль ``external_id`` **внутри** пакета: первое вхождение принимается,
  следующее — ``rejected[]`` с ``idempotency_conflict`` (I5), повтор пакета
  стабилен.
"""

import hashlib
import re

from django.contrib.auth import get_user_model
from django.test import TestCase

from external_api.models import ApiToken
from storage.domain.models import Company, Project, Section, UserProfile
from storage.domain.spine_models import SpineBacklogItem, SpineExternalId

User = get_user_model()

SYNC_URL = "/api/v1/projects/{code}/backlog/sync/"

# Версия ответа — по §7.1: имя схемы и 12 hex-символов хеша факта набора.
VERSION_RE = re.compile(r"^k1-backlog-v1\.[0-9a-f]{12}$")

EXTERNAL_ID_1 = "gip-backlog-0123456789abcdef"
EXTERNAL_ID_2 = "gip-backlog-fedcba9876543210"
STAGE_EXTERNAL_ID = "gip-stage-0123456789abcdef"

# Маркер «токен не передан»: явный ``None`` означал бы «без заголовка».
_ANONYMOUS = object()


class BacklogSyncTestBase(TestCase):
    """Две компании, проект с активным и архивным разделами (§3.5)."""

    def setUp(self):
        self.company = Company.objects.create(name="Компания К1")
        self.admin = User.objects.create_user("k1-admin", password="pass")
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": "admin", "company": self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code="K1-01",
            name="Проект К1",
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

        self.foreign_company = Company.objects.create(name="Чужая К1")
        self.foreign_admin = User.objects.create_user("k1-foreign", password="pass")
        UserProfile.objects.update_or_create(
            user=self.foreign_admin,
            defaults={"role": "admin", "company": self.foreign_company},
        )
        self.foreign_project = Project.objects.create(
            company=self.foreign_company,
            code="K1-FOREIGN",
            name="Чужой проект",
            status="active",
            stage=Project.STAGE_PD,
            created_by=self.foreign_admin,
        )

        self.token, self.raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.BACKLOG_SYNC,
            "k1-backlog",
        )
        self.foreign_token, self.foreign_raw = self._make_token(
            self.foreign_company,
            self.foreign_admin,
            ApiToken.Scope.BACKLOG_SYNC,
            "k1-foreign-backlog",
        )
        self.narrow_token, self.narrow_raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.PROJECTS_READ,
            "k1-read",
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
            name=f"К1 {scope}",
            token_prefix=raw[:8],
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=[scope],
            created_by=owner,
        )
        return token, raw

    def item(self, external_id=EXTERNAL_ID_1, **overrides):
        """Элемент состава работ — поля конверта ГИП (§1.1)."""
        data = {
            "external_id": external_id,
            "formulation": "Разработать архитектурные решения",
            "estimate_norm_hours": "12.50",
            "priority": 2,
            "order_index": 1,
            "section_code": "АР",
            "state": "ready",
        }
        data.update(overrides)
        return data

    def payload(self, *items, **overrides):
        """Тело К1: конверт ГИП целиком (§1.1)."""
        data = {
            "payload_version": "k1-backlog-v1",
            "project_code": self.project.code,
            "release_stage_external_id": STAGE_EXTERNAL_ID,
            "items": list(items) if items else [
                self.item(),
                self.item(
                    EXTERNAL_ID_2,
                    formulation="Разработать конструктивные решения",
                    section_code="КР",
                    order_index=2,
                ),
            ],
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

    def rows(self, project=None):
        return SpineBacklogItem.objects.filter(
            project=project or self.project,
        ).order_by("order_index", "id")

    def row(self, external_id=EXTERNAL_ID_1, project=None):
        return self.rows(project).get(external_id=external_id)

    def registry(self, project=None):
        return SpineExternalId.objects.filter(
            project=project or self.project,
            object_type=SpineExternalId.ObjectType.BACKLOG_ITEM,
        )

    def assertNoWrite(self, project=None):
        """Ноль записи на отказе: строки хранилища и реестр."""
        project = project or self.project
        self.assertEqual(self.rows(project).count(), 0)
        self.assertEqual(self.registry(project).count(), 0)


class BacklogAuthTests(BacklogSyncTestBase):
    """Доступ и изоляция: §2 (конверт), §7.2 (изоляция проекта)."""

    def test_without_token_unauthorized(self):
        response = self.post(raw=None)

        self.assertEqual(response.status_code, 401)
        self.assertNoWrite()

    def test_without_scope_forbidden(self):
        response = self.post(raw=self.narrow_raw)

        self.assertEqual(response.status_code, 403)
        self.assertNoWrite()

    def test_foreign_project_not_found(self):
        response = self.post(
            self.payload(
                **{"project_code": self.foreign_project.code},
            ),
            raw=self.foreign_raw,
            code=self.project.code,
        )

        self.assertEqual(response.status_code, 404)
        self.assertNoWrite()
        self.assertNoWrite(self.foreign_project)

    def test_unknown_project_not_found(self):
        response = self.post(code="NO-SUCH-PROJECT")

        self.assertEqual(response.status_code, 404)
        self.assertNoWrite()


class BacklogHappyPathTests(BacklogSyncTestBase):
    """Штатный приём: строки хранилища, реестр и непустой ответ (§13)."""

    def test_accepts_backlog_items(self):
        response = self.post()

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["accepted"], 2)
        self.assertEqual(body["duplicates"], 0)
        self.assertEqual(body["rejected"], [])
        self.assertRegex(body["payload_version"], VERSION_RE)
        self.assertEqual(body["details"]["release_stage_external_id"], STAGE_EXTERNAL_ID)

        row = self.row()
        self.assertEqual(row.section_code, "АР")
        self.assertEqual(row.formulation, "Разработать архитектурные решения")
        self.assertEqual(str(row.estimate_norm_hours), "12.50")
        self.assertEqual(row.priority, 2)
        self.assertEqual(row.order_index, 1)
        self.assertEqual(row.state, "ready")
        self.assertEqual(row.release_stage_external_id, STAGE_EXTERNAL_ID)
        self.assertRegex(row.payload_version, VERSION_RE)
        self.assertEqual(len(row.payload_hash), 64)

    def test_implementation_plan_is_stored_as_sent(self):
        plan = {
            "plan_start_date": "2027-02-01",
            "plan_end_date": "2027-02-20",
            "man_hours": "8.00",
            "dod_criteria": ["раздел выпущен"],
        }
        response = self.post(self.payload(self.item(implementation_plan=plan)))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.row().implementation_plan["man_hours"], "8.00")
        self.assertEqual(
            self.row().implementation_plan["dod_criteria"], ["раздел выпущен"],
        )

    def test_empty_items_rejected_by_p3(self):
        response = self.post(self.payload(items=[]))

        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertEqual(body["code"], "payload_rejected")
        self.assertEqual(body["details"]["reason"], "empty_items")
        self.assertNoWrite()

    def test_wrong_schema_rejected(self):
        response = self.post(self.payload(payload_version="k1-backlog-v2"))

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "payload_rejected")
        self.assertNoWrite()

    def test_project_code_mismatch_rejected(self):
        response = self.post(self.payload(project_code=self.foreign_project.code))

        self.assertEqual(response.status_code, 422)
        self.assertNoWrite()


class BacklogElementRejectionTests(BacklogSyncTestBase):
    """Поэлементные отклонения: один плохой элемент не отбрасывает пакет (§3.5)."""

    def test_bad_element_does_not_drop_the_packet(self):
        broken = self.item(EXTERNAL_ID_2, formulation="", section_code="КР")

        response = self.post(self.payload(self.item(), broken))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(len(body["rejected"]), 1)
        self.assertEqual(body["rejected"][0]["index"], 1)
        self.assertEqual(body["rejected"][0]["external_id"], EXTERNAL_ID_2)
        self.assertEqual(body["rejected"][0]["reason"], "payload_rejected")
        # Принятый элемент записан, отклонённый — нет.
        self.assertEqual(self.rows().count(), 1)
        self.assertEqual(self.row().external_id, EXTERNAL_ID_1)
        self.assertFalse(self.rows().filter(external_id=EXTERNAL_ID_2).exists())
        # Реестр заполнен только по принятому элементу (§7.2).
        self.assertEqual(self.registry().count(), 1)

    def test_priority_out_of_range_rejected_by_element(self):
        response = self.post(
            self.payload(self.item(), self.item(EXTERNAL_ID_2, priority=9)),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"][0]["reason"], "payload_rejected")
        self.assertIn("priority", body["rejected"][0]["detail"])

    def test_bad_estimate_rejected_by_element(self):
        response = self.post(
            self.payload(self.item(), self.item(EXTERNAL_ID_2, estimate_norm_hours="много")),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["accepted"], 1)
        self.assertEqual(response.json()["rejected"][0]["reason"], "payload_rejected")

    def test_all_elements_rejected_is_not_empty_success(self):
        response = self.post(self.payload(self.item(formulation="")))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["accepted"], 0)
        self.assertEqual(len(body["rejected"]), 1)
        self.assertNotEqual(body["status"], "ok")
        self.assertNoWrite()


class BacklogSectionCodeTests(BacklogSyncTestBase):
    """``section_code`` по актуальному составу К0-a (§3.5)."""

    def test_unknown_section_code_rejects_element_only(self):
        response = self.post(
            self.payload(
                self.item(),
                self.item(EXTERNAL_ID_2, section_code="НЕТ", order_index=2),
            ),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"][0]["reason"], "unknown_section_code")
        self.assertEqual(body["rejected"][0]["external_id"], EXTERNAL_ID_2)
        # Пакет не отброшен: принятый элемент на месте (§3.5).
        self.assertTrue(self.rows().filter(external_id=EXTERNAL_ID_1).exists())
        self.assertFalse(self.rows().filter(external_id=EXTERNAL_ID_2).exists())

    def test_archived_section_is_accepted_with_warning(self):
        response = self.post(self.payload(self.item(section_code="ТХ")))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"], [])
        self.assertIn("archived_section_code", body["details"]["warnings"])
        self.assertEqual(body["details"]["archived_section_codes"], ["ТХ"])

    def test_section_of_foreign_project_is_unknown(self):
        Section.objects.create(
            project=self.foreign_project,
            code="ОВ",
            full_code="K1-FOREIGN-ОВ",
            name="Раздел ОВ",
            order=1,
            state=Section.STATE_ACTIVE,
            origin=Section.ORIGIN_PRESET,
        )

        response = self.post(self.payload(self.item(section_code="ОВ")))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["rejected"][0]["reason"], "unknown_section_code")
        self.assertNoWrite()


class BacklogIdempotencyTests(BacklogSyncTestBase):
    """Повтор и версии факта (§7.1–7.3)."""

    def test_repeat_is_duplicate_without_new_rows(self):
        first = self.post()
        second = self.post()

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        body = second.json()
        self.assertEqual(body["status"], "duplicate")
        self.assertEqual(body["accepted"], 0)
        self.assertEqual(body["duplicates"], 2)
        self.assertRegex(body["payload_version"], VERSION_RE)
        self.assertEqual(self.rows().count(), 2)
        self.assertEqual(self.registry().count(), 2)

    def test_new_fact_creates_new_version_and_closes_previous(self):
        self.post()
        original = self.row()
        first_version = original.payload_version

        response = self.post(self.payload(
            self.item(estimate_norm_hours="20.00"),
            self.item(
                EXTERNAL_ID_2,
                formulation="Разработать конструктивные решения",
                section_code="КР",
                order_index=2,
            ),
        ))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["accepted"], 1)
        # Второй элемент не изменился — это повтор, а не новая версия (§7.3).
        self.assertEqual(body["duplicates"], 1)

        row = self.row()
        self.assertEqual(str(row.estimate_norm_hours), "20.00")
        self.assertNotEqual(row.payload_version, first_version)

        entries = self.registry().filter(external_id=EXTERNAL_ID_1).order_by("id")
        self.assertEqual(entries.count(), 2)
        self.assertFalse(entries[0].is_active)
        self.assertTrue(entries[1].is_active)
        self.assertEqual(entries[1].payload_version, row.payload_version)

    def test_registry_row_points_to_stored_item(self):
        self.post()

        entry = self.registry().get(external_id=EXTERNAL_ID_1)
        self.assertEqual(entry.source, "assistant")
        self.assertEqual(entry.object_type, "backlog_item")
        self.assertEqual(entry.object_id, str(self.row().pk))
        self.assertEqual(entry.payload_version, self.row().payload_version)
        self.assertEqual(entry.payload_hash, self.row().payload_hash)
        self.assertTrue(entry.is_active)

    def test_idempotency_key_is_stored_in_registry(self):
        response = self.post(**{"HTTP_IDEMPOTENCY_KEY": "call:test-k1-1"})

        self.assertEqual(response.status_code, 200)
        entry = self.registry().get(external_id=EXTERNAL_ID_1)
        self.assertEqual(entry.call_key, "call:test-k1-1")

    def test_object_mismatch_rejects_element_only(self):
        # ``external_id`` уже связан с чужим объектом: перевешивание личности
        # запрещено (§7.1), но пакет из-за одного элемента не отбрасывается
        # (§3.5) — второй элемент принимается.
        other = SpineBacklogItem.objects.create(
            project=self.project,
            external_id="gip-backlog-other",
            section_code="АР",
            formulation="Другой элемент",
            estimate_norm_hours="1.00",
            priority=1,
            order_index=0,
            state="draft",
        )
        SpineExternalId.objects.create(
            project=self.project,
            source="assistant",
            external_id=EXTERNAL_ID_1,
            object_type=SpineExternalId.ObjectType.BACKLOG_ITEM,
            object_id=str(other.pk),
            payload_version="k1-backlog-v1.000000000000",
            payload_hash="0" * 64,
            is_active=True,
        )

        response = self.post(
            self.payload(
                self.item(),
                self.item(EXTERNAL_ID_2, section_code="КР", order_index=2),
            ),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"][0]["reason"], "object_mismatch")
        self.assertTrue(self.rows().filter(external_id=EXTERNAL_ID_2).exists())
        # Строка чужого объекта не переписана.
        other.refresh_from_db()
        self.assertEqual(other.formulation, "Другой элемент")

    def test_rollback_to_previous_fact_is_rejected_by_element(self):
        self.post(self.payload(self.item(estimate_norm_hours="10.00")))
        self.post(self.payload(self.item(estimate_norm_hours="20.00")))
        response = self.post(self.payload(self.item(estimate_norm_hours="10.00")))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["rejected"][0]["reason"], "version_rollback")
        self.assertEqual(str(self.row().estimate_norm_hours), "20.00")


class BacklogLimitsTests(BacklogSyncTestBase):
    """Пределы длин, согласованные с отправителем (правки по аудиту B2 и I4).

    ГИП — источник истины по составу работ (§1.1): ``formulation`` у него
    ``String(1000)``/``max_length=1000``, поэтому 1000 символов — **легальные**
    данные, и приёмник обязан их принять. Критерий DoD у отправителя не ограничен
    вовсе; у приёмника своя граница, названная в причине отказа вместе с позицией.
    """

    def test_formulation_of_1000_chars_is_accepted(self):
        # B2: предел 500 отклонял бы легальную формулировку ГИП навсегда.
        response = self.post(self.payload(self.item(formulation="я" * 1000)))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"], [])
        self.assertEqual(len(self.row().formulation), 1000)

    def test_formulation_over_1000_rejected_by_element(self):
        response = self.post(
            self.payload(
                self.item(),
                self.item(
                    EXTERNAL_ID_2,
                    formulation="я" * 1001,
                    section_code="КР",
                    order_index=2,
                ),
            ),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"][0]["external_id"], EXTERNAL_ID_2)
        self.assertEqual(body["rejected"][0]["reason"], "payload_rejected")
        self.assertIn("1000", body["rejected"][0]["detail"])

    def test_dod_criterion_of_1000_chars_is_accepted(self):
        response = self.post(self.payload(self.item(
            implementation_plan={
                "plan_start_date": "2027-01-11",
                "plan_end_date": "2027-02-11",
                "man_hours": "8.00",
                "dod_criteria": ["я" * 1000],
            },
        )))

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"], [])
        self.assertEqual(len(self.row().implementation_plan["dod_criteria"][0]), 1000)

    def test_long_dod_criterion_rejected_by_element_with_position(self):
        # I4: у критерия DoD **свой** предел, и причина называет позицию в списке.
        response = self.post(
            self.payload(
                self.item(),
                self.item(
                    EXTERNAL_ID_2,
                    section_code="КР",
                    order_index=2,
                    implementation_plan={"dod_criteria": ["короткий", "я" * 1001]},
                ),
            ),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["rejected"][0]["reason"], "payload_rejected")
        self.assertIn("dod_criteria[1]", body["rejected"][0]["detail"])


class BacklogIntraPacketDuplicateTests(BacklogSyncTestBase):
    """Дубль ``external_id`` внутри одного пакета (правка по аудиту I5).

    §1.2 запрещает переиспользовать идентификатор. Правило приёмника —
    предсказуемое и не зависящее от порядка записи: побеждает **первое**
    вхождение, каждое следующее отклоняется с ``idempotency_conflict`` и
    позицией в конверте. Идемпотентность не ломается: повтор пакета даёт тот же
    перечень отклонённых, а факт остаётся один.
    """

    def _duplicate_packet(self):
        return self.payload(
            self.item(formulation="Первая формулировка"),
            self.item(formulation="Вторая формулировка"),
        )

    def test_second_occurrence_is_rejected_not_overwritten(self):
        response = self.post(self._duplicate_packet())

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["duplicates"], 0)
        self.assertEqual(len(body["rejected"]), 1)
        rejected = body["rejected"][0]
        self.assertEqual(rejected["index"], 1)
        self.assertEqual(rejected["external_id"], EXTERNAL_ID_1)
        self.assertEqual(rejected["reason"], "idempotency_conflict")
        self.assertIn("index 0", rejected["detail"])
        # Один факт: строка не перезаписана вторым элементом, версия одна.
        self.assertEqual(self.rows().filter(external_id=EXTERNAL_ID_1).count(), 1)
        self.assertEqual(self.row().formulation, "Первая формулировка")
        self.assertEqual(self.registry().filter(external_id=EXTERNAL_ID_1).count(), 1)

    def test_repeat_of_duplicate_packet_is_stable(self):
        self.post(self._duplicate_packet())

        response = self.post(self._duplicate_packet())

        self.assertEqual(response.status_code, 200)
        body = response.json()
        # Первый элемент — повтор того же факта (§7.3), второй — снова дубль
        # внутри пакета: тот же ``rejected[]``, роста строк и версий нет.
        self.assertEqual(body["status"], "partial")
        self.assertEqual(body["accepted"], 0)
        self.assertEqual(body["duplicates"], 1)
        self.assertEqual(body["rejected"][0]["reason"], "idempotency_conflict")
        self.assertEqual(self.rows().count(), 1)
        self.assertEqual(self.registry().count(), 1)
