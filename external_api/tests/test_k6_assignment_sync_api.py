"""Контрактные тесты задания сверху — К6 (§3.7 контракта спайна, пакет С14).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §1.4 (задание —
исключение, не поток), §2.2/§2.3 (единый конверт и перечень кодов), §3.7
(атрибуты, шаги 1–6, пометка «задано ГИП», повтор), §7.1–7.3 (идемпотентность
и реестр), §9 строка С14.

Маршрут: ``POST /api/v1/projects/{code}/assignments/sync/``, схема
``k6-assignment-v1``, scope ``project:assign``.

Что проверяется (матрица из постановки пакета):

* изоляция: нет токена → ``401``; нет scope задания → ``403``; чужой и
  несуществующий проект → ``404``;
* схема: тело не по §3.7 → ``422 payload_rejected``; нет ``reason`` →
  ``422`` с ``details.reason="reason_required"``; **ноль записи** на отказе;
* применимость: значение уже задано и отличается → ``409 state_conflict``
  с ``details.reason="value_already_set"``; уже такое же → ``200 duplicate``
  без записи;
* применение: тип объекта сохраняется с ``object_type_source="gip"``, раздел
  создаётся с ``origin="assigned"``, ``assigned_by_label``, ``assigned_at``;
* реестр: строка ``object_type="assignment"`` с ``object_id`` = PK проекта и
  ``call_key`` из ``Idempotency-Key``;
* идемпотентность: тот же ``external_id`` + тот же факт → ``duplicate`` без
  новой строки; тот же ``external_id`` с другим фактом → ``409
  idempotency_conflict``;
* изоляция проектов: один ``external_id`` в двух проектах не конфликтует;
* пометка видна в К0-a и снимается ручной правкой (последняя часть — в
  ``storage/tests/test_assignment_marks.py``).
"""

import hashlib
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from external_api.models import ApiToken
from storage.domain.models import Company, Project, Section, UserProfile
from storage.domain.spine_models import SpineExternalId

User = get_user_model()

SYNC_URL = "/api/v1/projects/{code}/assignments/sync/"
K0_URL = "/api/v1/projects/{code}/sections/"

VERSION_RE = re.compile(r"^k6-assignment-v1\.[0-9a-f]{12}$")

EXTERNAL_ID = "gip-assign-0123456789abcdef"
EXTERNAL_ID_2 = "gip-assign-fedcba9876543210"
ASSIGNED_AT = "2026-12-12T09:30:00Z"

# Маркер «токен не передан»: явный ``None`` означал бы «без заголовка», а
# умолчание — «взять токен по умолчанию».
_ANONYMOUS = object()


class AssignmentSyncTestBase(TestCase):
    """Две компании и проект без типа объекта: заготовка для всех негативов."""

    def setUp(self):
        self.company = Company.objects.create(name="Компания К6")
        self.admin = User.objects.create_user("k6-admin", password="pass")
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": "admin", "company": self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code="K6-01",
            name="Проект К6",
            status="active",
            stage=Project.STAGE_PD,
            object_type=None,
            created_by=self.admin,
        )

        self.foreign_company = Company.objects.create(name="Чужая К6")
        self.foreign_admin = User.objects.create_user("k6-foreign", password="pass")
        UserProfile.objects.update_or_create(
            user=self.foreign_admin,
            defaults={"role": "admin", "company": self.foreign_company},
        )
        self.foreign_project = Project.objects.create(
            company=self.foreign_company,
            code="K6-FOREIGN",
            name="Чужой проект",
            status="active",
            stage=Project.STAGE_PD,
            object_type=None,
            created_by=self.foreign_admin,
        )

        self.token, self.raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.PROJECT_ASSIGN,
            "k6-assign",
        )
        self.foreign_token, self.foreign_raw = self._make_token(
            self.foreign_company,
            self.foreign_admin,
            ApiToken.Scope.PROJECT_ASSIGN,
            "k6-foreign-assign",
        )
        self.narrow_token, self.narrow_raw = self._make_token(
            self.company,
            self.admin,
            ApiToken.Scope.PROJECTS_READ,
            "k6-read",
        )

    def _make_token(self, company, owner, scope, prefix):
        raw = f"{prefix}-{owner.pk}-secret"
        token = ApiToken.objects.create(
            company=company,
            name=f"К6 {scope}",
            token_prefix=raw[:8],
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=[scope],
            created_by=owner,
        )
        return token, raw

    def payload(self, **overrides):
        """Тело задания по §3.7: тип объекта, если не сказано иное."""
        data = {
            "external_id": EXTERNAL_ID,
            "project_code": self.project.code,
            "kind": "object_type",
            "value": "public",
            "reason": "в СОД тип объекта не задан, требуется по заданию на проектирование",
            "initiator_label": 'Иванов Иван (ГИП)',
            "assigned_at": ASSIGNED_AT,
            "payload_version": "k6-assignment-v1",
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

    def assignments(self, project=None):
        return SpineExternalId.objects.filter(
            project=project or self.project,
            object_type=SpineExternalId.ObjectType.ASSIGNMENT,
        )

    def assertNoWrite(self, project=None):
        """Ноль записи на отказе: ни значения, ни раздела, ни строки реестра."""
        project = project or self.project
        project.refresh_from_db()
        self.assertIsNone(project.object_type)
        self.assertEqual(Section.objects.filter(project=project).count(), 0)
        self.assertEqual(self.assignments(project).count(), 0)


class AssignmentAuthTests(AssignmentSyncTestBase):
    """Шаг 1: аутентификация и scope (§2, §2.1, §3.7)."""

    def test_without_token_unauthorized(self):
        response = self.post(raw=None)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["code"], "unauthorized")
        self.assertNoWrite()

    def test_token_without_assignment_scope_forbidden(self):
        response = self.post(raw=self.narrow_raw)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "forbidden")
        self.assertNoWrite()

    def test_foreign_project_not_found(self):
        """Чужой проект — честное ``404``, а не ``403``: изоляция компании."""
        response = self.post(
            self.payload(project_code=self.foreign_project.code),
            raw=self.foreign_raw,
            code=self.project.code,
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")
        self.assertNoWrite()

    def test_foreign_company_cannot_assign_into_sod_project(self):
        response = self.post(
            self.payload(),
            raw=self.foreign_raw,
            code=self.project.code,
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")
        self.assertNoWrite()

    def test_unknown_project_not_found(self):
        response = self.post(code="K6-NOPE")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")
        self.assertNoWrite()


class AssignmentSchemaTests(AssignmentSyncTestBase):
    """Шаг 1: тело не проходит схему §3.7 → ``422 payload_rejected``."""

    def _assert_schema_error(self, data=None, **kwargs):
        response = self.post(data, **kwargs)
        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], "payload_rejected")
        self.assertTrue(body["error"])
        self.assertNoWrite()
        return body

    def test_missing_required_field(self):
        data = self.payload()
        data.pop("kind")
        self._assert_schema_error(data)

    def test_unknown_kind(self):
        self._assert_schema_error(self.payload(kind="stage"))

    def test_object_type_outside_choices(self):
        self._assert_schema_error(self.payload(value="school"))

    def test_object_type_too_long(self):
        self._assert_schema_error(self.payload(value="residential-long"))

    def test_section_code_with_forbidden_chars(self):
        """Код раздела — только ``^[A-Za-zА-Яа-я0-9_\\-]+$`` (§3.7)."""
        self._assert_schema_error(
            self.payload(kind="section", value="АР.1", name="Архитектурные решения"),
        )

    def test_section_code_longer_than_20(self):
        self._assert_schema_error(
            self.payload(kind="section", value="А" * 21, name="Раздел"),
        )

    def test_section_without_name(self):
        self._assert_schema_error(
            self.payload(kind="section", value="ТР", name=""),
        )

    def test_unsupported_payload_version(self):
        body = self._assert_schema_error(
            self.payload(payload_version="k6-assignment-v2"),
        )
        self.assertIn("k6-assignment-v1", body["error"])

    def test_project_code_mismatch(self):
        other = Project.objects.create(
            company=self.company,
            code="K6-02",
            name="Другой проект К6",
            status="active",
            stage=Project.STAGE_PD,
            created_by=self.admin,
        )
        body = self._assert_schema_error(self.payload(project_code=other.code))
        self.assertIn("project_code", body["error"])

    def test_naive_assigned_at_rejected(self):
        self._assert_schema_error(self.payload(assigned_at="2026-12-12T09:30:00"))

    def test_reason_longer_than_limit(self):
        """``reason`` ≤500 (§3.7): отказ формы, а не ``500``."""
        self._assert_schema_error(self.payload(reason="о" * 501))

    def test_section_name_longer_than_limit(self):
        self._assert_schema_error(
            self.payload(kind="section", value="ТР", name="н" * 256),
        )

    def test_initiator_label_longer_than_limit(self):
        self._assert_schema_error(self.payload(initiator_label="и" * 256))

    def test_get_method_not_allowed(self):
        response = self.client.get(
            SYNC_URL.format(code=self.project.code),
            HTTP_AUTHORIZATION=f"Bearer {self.raw}",
        )
        self.assertEqual(response.status_code, 405)
        self.assertNoWrite()

    def test_reason_missing_gives_reason_required(self):
        data = self.payload()
        data.pop("reason")
        body = self._assert_schema_error(data)
        self.assertEqual(body["details"], {"reason": "reason_required"})

    def test_blank_reason_gives_reason_required(self):
        body = self._assert_schema_error(self.payload(reason="   "))
        self.assertEqual(body["details"], {"reason": "reason_required"})

    def test_error_envelope_has_no_token_or_exception_text(self):
        """§2.2: токен и текст исключения в тело не попадают."""
        response = self.post(self.payload(value="school"))
        body = response.json()
        self.assertEqual(set(body) - {"details", "errors"}, {
            "status", "code", "error",
        })
        self.assertNotIn(self.raw, response.content.decode())
        self.assertNotIn("Traceback", response.content.decode())


class AssignmentApplyTests(AssignmentSyncTestBase):
    """Шаги 2, 4, 5, 6: применение значения и запись в реестр."""

    def test_object_type_applied_with_gip_mark(self):
        response = self.post()

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["accepted"])
        self.assertEqual(body["applied_value"], "public")
        self.assertRegex(body["payload_version"], VERSION_RE)

        self.project.refresh_from_db()
        self.assertEqual(self.project.object_type, "public")
        self.assertEqual(
            self.project.object_type_source,
            Project.OBJECT_TYPE_SOURCE_GIP,
        )

        row = self.assignments().get()
        self.assertEqual(row.source, "assistant")
        self.assertEqual(row.external_id, EXTERNAL_ID)
        self.assertEqual(
            row.object_type,
            SpineExternalId.ObjectType.ASSIGNMENT,
        )
        self.assertEqual(row.object_id, str(self.project.pk))
        self.assertEqual(row.payload_version, body["payload_version"])
        self.assertTrue(row.is_active)
        self.assertEqual(len(row.payload_hash), 64)

    def test_idempotency_key_is_stored_as_call_key(self):
        response = self.post(
            **{"HTTP_IDEMPOTENCY_KEY": "call:" + "a" * 40},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            self.assignments().get().call_key,
            "call:" + "a" * 40,
        )

    def test_section_created_as_assigned(self):
        response = self.post(
            self.payload(
                kind="section",
                value="ТР",
                name="Требования к эксплуатации",
            ),
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(response.json()["applied_value"], "ТР")

        section = Section.objects.get(project=self.project, code="ТР")
        self.assertEqual(section.name, "Требования к эксплуатации")
        self.assertEqual(section.origin, Section.ORIGIN_ASSIGNED)
        self.assertEqual(section.assigned_by_label, "Иванов Иван (ГИП)")
        self.assertIsNotNone(section.assigned_at)
        self.assertEqual(section.state, Section.STATE_ACTIVE)
        self.assertEqual(section.order, 1)
        self.assertIsNone(section.parent_code)
        self.assertEqual(self.assignments().count(), 1)

    def test_section_is_appended_after_existing_sections(self):
        Section.objects.create(
            project=self.project,
            code="ПЗ",
            name="Пояснительная записка",
            order=3,
        )
        response = self.post(
            self.payload(kind="section", value="ТР", name="Требования"),
        )
        self.assertEqual(response.status_code, 200, response.content)
        section = Section.objects.get(project=self.project, code="ТР")
        self.assertEqual(section.order, 4)

    def test_gip_mark_visible_in_k0_snapshot(self):
        self.post()
        # К0-a читается под projects:read — это отдельный токен (narrow_raw).
        response = self.client.get(
            K0_URL.format(code=self.project.code),
            HTTP_AUTHORIZATION=f"Bearer {self.narrow_raw}",
        )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["object_type"], "public")
        self.assertEqual(data["object_type_source"], "gip")
        self.assertEqual(data["preset_key"], "PD:public")

    def test_section_mark_visible_in_k0_snapshot(self):
        self.post(self.payload(kind="section", value="ТР", name="Требования"))
        response = self.client.get(
            K0_URL.format(code=self.project.code),
            HTTP_AUTHORIZATION=f"Bearer {self.narrow_raw}",
        )
        self.assertEqual(response.status_code, 200, response.content)
        row = next(
            item for item in response.json()["sections"] if item["code"] == "ТР"
        )
        self.assertEqual(row["origin"], "assigned")
        self.assertEqual(row["assigned_by_label"], "Иванов Иван (ГИП)")
        self.assertIsNotNone(row["assigned_at"])


class AssignmentDuplicateTests(AssignmentSyncTestBase):
    """Шаг 4 и §7.3: повтор без записи."""

    def test_same_external_id_same_fact_is_duplicate(self):
        first = self.post()
        self.assertEqual(first.status_code, 200)

        second = self.post()

        self.assertEqual(second.status_code, 200, second.content)
        body = second.json()
        self.assertEqual(body["status"], "duplicate")
        self.assertFalse(body["accepted"])
        self.assertEqual(body["payload_version"], first.json()["payload_version"])
        # Строка реестра одна: повтор не пишет историю.
        self.assertEqual(self.assignments().count(), 1)
        self.assertEqual(self.assignments().filter(is_active=True).count(), 1)

    def test_same_value_new_external_id_is_duplicate_without_row(self):
        """Шаг 4: значение в СОД уже такое же — записи нет, даже в реестре."""
        self.post()
        response = self.post(self.payload(external_id=EXTERNAL_ID_2))

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "duplicate")
        self.assertEqual(self.assignments().count(), 1)
        self.assertEqual(
            self.assignments().filter(external_id=EXTERNAL_ID_2).count(),
            0,
        )

    def test_section_same_code_and_name_is_duplicate(self):
        payload = self.payload(kind="section", value="ТР", name="Требования")
        self.post(payload)
        response = self.post(
            dict(payload, external_id=EXTERNAL_ID_2),
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "duplicate")
        self.assertEqual(Section.objects.filter(project=self.project).count(), 1)
        self.assertEqual(self.assignments().count(), 1)

    def test_same_external_id_other_fact_is_idempotency_conflict(self):
        """§7.3: тот же ``external_id`` с другим фактом — ``409``, записи нет."""
        self.post()
        response = self.post(
            self.payload(reason="другое основание задания"),
        )

        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(body["code"], "idempotency_conflict")
        self.assertEqual(body["details"], {"external_id": EXTERNAL_ID})
        self.assertEqual(self.assignments().count(), 1)
        self.project.refresh_from_db()
        self.assertEqual(self.project.object_type_source, "gip")


class AssignmentValueAlreadySetTests(AssignmentSyncTestBase):
    """Шаг 3: значение уже задано и отличается → ``409 value_already_set``."""

    def test_object_type_already_set_differs(self):
        self.project.object_type = "residential"
        self.project.object_type_source = Project.OBJECT_TYPE_SOURCE_SOD
        self.project.save(update_fields=["object_type", "object_type_source"])

        response = self.post()

        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], "state_conflict")
        self.assertEqual(body["details"]["reason"], "value_already_set")
        self.assertEqual(body["details"]["current_value"], "residential")
        self.assertEqual(body["details"]["requested_value"], "public")

        self.project.refresh_from_db()
        self.assertEqual(self.project.object_type, "residential")
        self.assertEqual(self.project.object_type_source, "sod")
        self.assertEqual(self.assignments().count(), 0)

    def test_section_exists_with_other_name(self):
        """Задание не переименовывает существующий раздел (§3.7)."""
        Section.objects.create(
            project=self.project,
            code="ТР",
            name="Требования (по пресету)",
            order=1,
            origin=Section.ORIGIN_PRESET,
        )
        response = self.post(
            self.payload(kind="section", value="ТР", name="Другое имя"),
        )

        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual(body["code"], "state_conflict")
        self.assertEqual(body["details"]["reason"], "value_already_set")
        section = Section.objects.get(project=self.project, code="ТР")
        self.assertEqual(section.name, "Требования (по пресету)")
        self.assertEqual(section.origin, Section.ORIGIN_PRESET)
        self.assertEqual(self.assignments().count(), 0)

    def test_archived_section_code_is_value_already_set(self):
        """Архивный раздел (§3.5) код в проекте сохраняет — задание не дублирует.

        §3.7 шаг 2 говорит «только если кода нет в проекте»; архивный раздел
        код сохраняет, поэтому отказ ``409 value_already_set`` — осознанное
        решение (MINOR-4 аудита С14), а не пропущенный фильтр ``state``.
        """
        Section.objects.create(
            project=self.project,
            code="ТР",
            name="Требования (архив)",
            order=1,
            origin=Section.ORIGIN_PRESET,
            state=Section.STATE_ARCHIVED,
        )
        response = self.post(
            self.payload(kind="section", value="ТР", name="Требования"),
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            response.json()["details"]["reason"], "value_already_set",
        )
        self.assertEqual(
            Section.objects.filter(project=self.project, code="ТР").count(),
            1,
        )
        self.assertEqual(self.assignments().count(), 0)

    def test_section_existing_with_same_name_is_not_rewritten(self):
        Section.objects.create(
            project=self.project,
            code="ТР",
            name="Требования",
            order=1,
            origin=Section.ORIGIN_PRESET,
        )
        response = self.post(
            self.payload(kind="section", value="ТР", name="Требования"),
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["status"], "duplicate")
        section = Section.objects.get(project=self.project, code="ТР")
        self.assertEqual(section.origin, Section.ORIGIN_PRESET)


class AssignmentIsolationTests(AssignmentSyncTestBase):
    """Изоляция проектов и §7.2: журнал заданий читается по проекту."""

    def test_same_external_id_in_two_projects(self):
        second = Project.objects.create(
            company=self.company,
            code="K6-02",
            name="Второй проект К6",
            status="active",
            stage=Project.STAGE_PD,
            object_type=None,
            created_by=self.admin,
        )

        first = self.post()
        other = self.post(
            self.payload(project_code=second.code),
            code=second.code,
        )

        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(other.status_code, 200, other.content)
        self.assertEqual(other.json()["status"], "ok")
        self.assertEqual(self.assignments(self.project).count(), 1)
        self.assertEqual(self.assignments(second).count(), 1)
        second.refresh_from_db()
        self.assertEqual(second.object_type, "public")
        self.assertEqual(second.object_type_source, "gip")


class AssignmentIdempotencyKeyTests(AssignmentSyncTestBase):
    """``Idempotency-Key`` — заголовок клиента, предел §2 проверяется на входе.

    Длинный ключ раньше доходил до реестра, реестр отвергал его
    ``ExternalIdFactInvalid``, и маршрут отвечал ``500`` вне конверта §2.2.
    Теперь отказ — ``422 payload_rejected`` и ноль записи (MAJOR-3 аудита С14).
    """

    def test_key_longer_than_contract_limit_is_422(self):
        response = self.post(**{"HTTP_IDEMPOTENCY_KEY": "k" * 121})

        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], "payload_rejected")
        self.assertIn("Idempotency-Key", body["error"])
        self.assertNoWrite()

    def test_key_of_101_rejected_as_boundary_of_section_2(self):
        response = self.post(**{"HTTP_IDEMPOTENCY_KEY": "k" * 101})

        self.assertEqual(response.status_code, 422, response.content)
        self.assertNoWrite()

    def test_key_of_exactly_100_is_accepted(self):
        key = "k" * 100
        response = self.post(**{"HTTP_IDEMPOTENCY_KEY": key})

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.assignments().get().call_key, key)


class AssignmentRegistryFailureTests(AssignmentSyncTestBase):
    """Отказ реестра на шаге 6 откатывает значение и остаётся в конверте §2.3.

    Проверяется и атомарность (применённое значение не остаётся без следа в
    журнале заданий), и конверт: ``ExternalIdFactInvalid`` — наследник
    ``ExternalIdRegistryError``, а не ``500`` (MINOR-3/MINOR-5 аудита С14).
    """

    def test_registry_error_rolls_back_value_and_stays_in_envelope(self):
        from storage.domain.services.spine_external_ids import (
            ExternalIdFactInvalid,
        )

        with patch(
            "storage.domain.services.spine_assignments.register_external_id",
            side_effect=ExternalIdFactInvalid("реестр отверг факт"),
        ):
            response = self.post()

        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], "payload_rejected")
        self.assertIn("реестр отверг факт", body["error"])
        # Ноль записи: значение откатилось вместе с регистрацией (§3.7 шаг 6).
        self.assertNoWrite()
