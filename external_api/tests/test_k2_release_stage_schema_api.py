"""Схемные тесты приёма этапа выпуска — К2 (§5.2 шаблона, §2.2/§2.3).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5. Здесь только
шаг 1 §5.3: тело не проходит схему §5.2 → ``422 payload_rejected`` и **ноль
записи**. Отдельный модуль — правило репозитория «файл ≤ 800 строк»: базовое
окружение и остальная матрица — ``test_k2_release_stage_sync_api.py``.
"""

from external_api.tests.test_k2_release_stage_sync_api import (
    ReleaseStageSyncTestBase,
)


class ReleaseStageSchemaTests(ReleaseStageSyncTestBase):
    """Шаг 1 §5.3: конверт не проходит схему §5.2 → ``422`` и ноль записи."""

    def assertRejected(self, payload, *, reason=None, **kwargs):
        response = self.post(payload, **kwargs)

        self.assertEqual(response.status_code, 422, response.content)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], "payload_rejected")
        if reason is not None:
            self.assertEqual(body["details"], {"reason": reason})
        self.assertNoWrite()
        return body

    def test_missing_required_field(self):
        payload = self.payload()
        payload.pop("notified_by_owner")
        self.assertRejected(payload)

    def test_missing_milestones(self):
        payload = self.payload()
        payload.pop("milestones")
        self.assertRejected(payload)

    def test_unsupported_payload_version(self):
        self.assertRejected(self.payload(payload_version="k2-stage-v2"))

    def test_legacy_schema_name_rejected(self):
        """``k2-frame-v1`` — старая схема, её больше нет (В9, §4)."""
        self.assertRejected(self.payload(payload_version="k2-frame-v1"))

    def test_project_code_mismatch(self):
        payload = self.payload()
        payload["project_code"] = "OTHER-CODE"
        self.assertRejected(payload)

    def test_status_outside_contract_list(self):
        self.assertRejected(self.payload(status="approved"))

    def test_name_longer_than_limit(self):
        self.assertRejected(self.payload(name="я" * 256))

    def test_naive_approved_at_rejected(self):
        """Момент без часового пояса не угадывается (§2)."""
        self.assertRejected(self.payload(approved_at="2026-12-12T09:30:00"))

    def test_planned_date_must_be_date(self):
        self.assertRejected(self.payload(planned_start_date="10.01.2027"))

    def test_section_scope_item_longer_than_20(self):
        self.assertRejected(self.payload(section_scope=["А" * 21]))

    def test_section_scope_more_than_200_items(self):
        codes = [f"С{i:03d}" for i in range(201)]
        self.assertRejected(self.payload(section_scope=codes))

    def test_section_scope_non_string_item(self):
        self.assertRejected(self.payload(section_scope=[["АР"]]))

    def test_error_envelope_has_no_token_or_exception_text(self):
        body = self.assertRejected(self.payload(status="bad"))

        self.assertNotIn(self.raw, str(body))
        self.assertIn("errors", body)

    def test_nested_schema_error_is_human_text(self):
        """Вложенная ошибка схемы — «поле.поле: текст», не ``repr`` (MINOR-4).

        ``goal_candidate`` — единственное вложенное поле схемы §5.2, и ГИП
        показывает ``error`` человеку: ``repr`` ``ErrorDetail`` в этом тексте
        нечитаем.
        """
        body = self.assertRejected(
            self.payload(goal_candidate={"formulation": "", "approved_at": None}),
        )

        self.assertIn("goal_candidate.formulation:", body["error"])
        self.assertNotIn("ErrorDetail", body["error"])
        self.assertNotIn("code='blank'", body["error"])
