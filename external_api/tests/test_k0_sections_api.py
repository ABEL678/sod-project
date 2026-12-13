"""Контрактные тесты К0 спайна (k0-sections-v1 / k0-preset-v1).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.1, §2.2 (конверт
ошибок), §2.3 (П3), §3.1–3.3 (К0-a и К0-b), §9 (С10). Тесты проверяют форму
ответа, обязательные поля, изоляцию по компании, scope и негативы.
"""

import hashlib
import re
from datetime import datetime, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from external_api.models import ApiToken
from storage.domain.models import Company, Project, Section, UserProfile
from storage.domain.project_templates import (
    PD_SECTIONS,
    PRESETS,
)
from storage.domain.services.project_templates import create_project_from_template

User = get_user_model()

SECTIONS_URL = "/api/v1/projects/{code}/sections/"
PRESET_URL = "/api/v1/section-presets/{stage}/{object_type}/"
SPEED_URL = "/api/v1/projects/{code}/speed/"
PRESENTATIONS_URL = "/api/v1/projects/{code}/presentations/"

SECTIONS_VERSION_RE = re.compile(r"^k0-sections-v1\.[0-9a-f]{12}$")
PRESET_VERSION_RE = re.compile(r"^k0-preset-v1\.[0-9a-f]{12}$")
ZULU_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")

# Подразделы ИОС в К0-b (Д7): коды те же, какими их разворачивает
# ``_populate_presets`` (``{base}-ИОС{N}``), плюс номер тома ``.1`` в шифре папки.
IOS_SUBSECTION_CODES = ["ИОС1", "ИОС2", "ИОС3", "ИОС4", "ИОС5", "ИОС6"]


def expected_preset_rows(preset):
    """Ожидаемые строки К0-b: разделы пресета + подразделы ИОС под ними."""

    rows = []
    for item in preset:
        rows.append((item["mark"], item["name"], None))
        for subsection in item.get("subsections", ()):
            rows.append(
                (
                    f"{item['mark']}{subsection['number'].split('.')[-1]}",
                    subsection["name"],
                    item["mark"],
                )
            )
    return rows


class K0ApiTestCase(TestCase):
    """Общая обвязка: две компании, проект П-стадии и токены."""

    def setUp(self):
        # Уборка кэша безопасна только потому, что тестовая сессия работает с
        # LocMem-кэшем, своим у каждого процесса (см.
        # sod_core/test_runner.py, pin_isolated_caches). С прод-кэшем
        # FileBasedCache этот clear() был общим для воркеров --parallel и
        # стирал чужие ключи: у ApiTokenUiTests.test_create_token_shows_raw_once
        # пропадал raw-токен между POST и GET (падение 11.12.2026), а
        # параллельное удаление файлов давало PermissionError. Полагаться на
        # clear() как на «уборку за всеми» нельзя: чистите только своё
        # состояние внутри теста.
        cache.clear()
        self.company = Company.objects.create(name="Компания К0")
        self.admin = User.objects.create_user("k0-admin", password="pass")
        UserProfile.objects.update_or_create(
            user=self.admin,
            defaults={"role": "admin", "company": self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code="K0-01",
            name="Проект К0",
            status="active",
            stage=Project.STAGE_PD,
            object_type="residential",
            created_by=self.admin,
        )

        self.foreign_company = Company.objects.create(name="Чужая К0")
        self.foreign_admin = User.objects.create_user("k0-foreign", password="pass")
        UserProfile.objects.update_or_create(
            user=self.foreign_admin,
            defaults={"role": "admin", "company": self.foreign_company},
        )
        self.foreign_project = Project.objects.create(
            company=self.foreign_company,
            code="K0-FOREIGN",
            name="Чужой проект",
            status="active",
            stage=Project.STAGE_PD,
            object_type="residential",
            created_by=self.foreign_admin,
        )

        self.read_token, self.read_raw = self._make_token(
            ApiToken.Scope.PROJECTS_READ,
        )
        self.narrow_token, self.narrow_raw = self._make_token(
            ApiToken.Scope.ISSUES_READ,
        )

    def _make_token(self, scope):
        raw = f"k0-{scope}-{self.admin.pk}-secret"
        token = ApiToken.objects.create(
            company=self.company,
            name=f"К0 {scope}",
            token_prefix=raw[:8],
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=[scope],
            created_by=self.admin,
        )
        return token, raw

    def _get(self, url, raw=None):
        headers = {}
        if raw is not None:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {raw}"
        return self.client.get(url, **headers)

    def _section(self, code, name=None, order=1, **extra):
        return Section.objects.create(
            project=self.project,
            code=code,
            name=name or f"Раздел {code}",
            order=order,
            **extra,
        )


class SectionsSnapshotApiTests(K0ApiTestCase):
    """К0-a: актуальный состав разделов проекта (§3.1–3.2)."""

    def test_snapshot_required_fields_and_types(self):
        self._section("АР", order=1)

        response = self._get(SECTIONS_URL.format(code=self.project.code), self.read_raw)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        for field in (
            "schema_version",
            "project_code",
            "project_stage",
            "object_type",
            "preset_key",
            "payload_version",
            "generated_at",
            "sections",
        ):
            self.assertIn(field, data, msg=field)

        self.assertEqual(data["schema_version"], "k0-sections-v1")
        self.assertEqual(data["project_code"], "K0-01")
        self.assertEqual(data["project_stage"], "PD")
        self.assertEqual(data["object_type"], "residential")
        self.assertEqual(data["preset_key"], "PD:residential")
        self.assertRegex(data["payload_version"], SECTIONS_VERSION_RE)
        self.assertRegex(data["generated_at"], ZULU_RE)
        self.assertIsInstance(data["sections"], list)
        self.assertEqual(len(data["sections"]), 1)

        row = data["sections"][0]
        for field in (
            "code",
            "name",
            "order",
            "state",
            "origin",
            "parent_code",
            "canonical_mark",
            "assigned_by_label",
            "assigned_at",
            "payload_version",
            "updated_at",
        ):
            self.assertIn(field, row, msg=field)
        self.assertLessEqual(len(row["code"]), 20)
        self.assertLessEqual(len(row["name"]), 255)
        self.assertIsInstance(row["order"], int)
        self.assertIn(row["state"], ("active", "archived"))
        self.assertIn(row["origin"], ("preset", "manual", "assigned"))
        self.assertRegex(row["payload_version"], SECTIONS_VERSION_RE)
        self.assertRegex(row["updated_at"], ZULU_RE)
        self.assertIsNone(row["parent_code"])
        self.assertIsNone(row["full_code"])

    def test_project_without_object_type_returns_valid_snapshot(self):
        """Проект без типа объекта: К0-a проходит, пустых строк в конверте нет.

        Живой прогон 12.12.2026: при ``object_type = None`` СОД отдавал ``''``,
        и приёмник отклонял **весь** снимок («object_type: пустое значение»),
        поэтому такой проект не синхронизировался вовсе. Честное отсутствие
        передаётся как ``null`` (ключ остаётся в конверте), а К0-b для пары без
        типа объекта недоступен — это штатно (`404 not_found`).
        """
        self.project.object_type = None
        self.project.save(update_fields=["object_type"])
        self._section("ПЗ", order=1, origin=Section.ORIGIN_MANUAL)

        response = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("object_type", data)
        self.assertIsNone(data["object_type"])
        self.assertIsNone(data["preset_key"])
        self.assertRegex(data["payload_version"], SECTIONS_VERSION_RE)
        self.assertRegex(data["generated_at"], ZULU_RE)

        # Ни одного пустого значения в обязательных полях конверта…
        for field in (
            "schema_version",
            "project_code",
            "project_stage",
            "payload_version",
            "generated_at",
        ):
            self.assertNotEqual(data[field], "", msg=field)
        # …и в обязательных полях строк раздела.
        self.assertEqual(len(data["sections"]), 1)
        row = data["sections"][0]
        for field in (
            "code",
            "name",
            "state",
            "origin",
            "payload_version",
            "updated_at",
        ):
            self.assertNotEqual(row[field], "", msg=field)
        # Пресета у проекта нет, но это больше не влияет на ``origin``:
        # значение — факт модели (§3.2, пакет С3), а не вывод из пресета.
        self.assertEqual(row["origin"], "manual")

    def test_project_stage_is_empty_string_without_stage(self):
        """Проект без стадии и без типа объекта: ``project_stage = ""`` (M6.5).

        Зафиксировано текущее поведение (``normalize_stage(None) or ''``), а не
        изменено: различение «стадия не задана» и «неизвестная стадия»
        (``null`` вместо ``""``, как у ``object_type``) — отдельный шаг вне
        пакета С15 (i2 аудита).
        """
        project = Project.objects.create(
            company=self.company,
            code="K0-NOSTAGE",
            name="Проект без стадии",
            status="active",
            stage=None,
            object_type=None,
            created_by=self.admin,
        )
        Section.objects.create(
            project=project,
            code="ПЗ",
            name="Раздел ПЗ",
            order=1,
            origin=Section.ORIGIN_MANUAL,
        )

        response = self._get(
            SECTIONS_URL.format(code=project.code),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["project_stage"], "")
        self.assertIsNone(data["object_type"])
        self.assertIsNone(data["preset_key"])
        self.assertEqual(
            [row["origin"] for row in data["sections"]],
            ["manual"],
            "у проекта без пары «стадия + тип» пресета нет",
        )

    def test_sections_sorted_by_order_then_code(self):
        self._section("КЖ", order=3)
        self._section("АР", order=1)
        self._section("КМ", order=1)

        data = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()

        self.assertEqual(
            [(row["order"], row["code"]) for row in data["sections"]],
            [(1, "АР"), (1, "КМ"), (3, "КЖ")],
        )

    def test_origin_comes_from_model_not_from_preset(self):
        """``origin`` — факт модели, а не вывод из пресета (§3.2, пакет С3).

        До С3 значение вычислялось по совпадению кода с пресетом проекта:
        «добавлен вручную» было диагнозом по справочнику. Теперь оно читается
        из ``Section.origin``, поэтому снимок обязан отдать ровно то, что
        записано, — в том числе когда запись расходится с составом пресета.
        """
        preset_code = PRESETS[(Project.STAGE_PD, "residential")][0]["mark"]
        self._section(preset_code, order=1, origin=Section.ORIGIN_MANUAL)
        self._section("РУЧНОЙ", order=2, origin=Section.ORIGIN_PRESET)

        data = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        origins = {row["code"]: row["origin"] for row in data["sections"]}

        self.assertEqual(origins[preset_code], "manual")
        self.assertEqual(origins["РУЧНОЙ"], "preset")

    def test_canonical_mark_comes_from_model(self):
        """``canonical_mark`` — поле модели, и оно заполняется штатным созданием.

        Проверка честная: проект создаётся обычным путём развёртывания пресета
        (``create_project_from_template``), марка руками не подставляется.
        Раньше тест сам передавал ``canonical_mark`` в строку, поэтому был
        зелёным при полностью неработающем заполнении поля (BLOCKER-1).
        """
        project = create_project_from_template(
            company=self.company,
            code="K0-MARK",
            name="Проект штатного создания",
            customer_id=None,
            gip=None,
            created_by=self.admin,
            base_code="9090-90",
            stage=Project.STAGE_PD,
            object_type="residential",
            deploy_scope="pd",
        )

        data = self._get(
            SECTIONS_URL.format(code=project.code),
            self.read_raw,
        ).json()
        marks = {row["code"]: row["canonical_mark"] for row in data["sections"]}

        self.assertEqual(marks["АР"], "АР")
        self.assertIsNone(marks["ПЗ"], "код ПП № 87 маркой ГОСТ не является")

        # Снимок читает именно поле: прямое обнуление в БД видно в ответе
        # (справочник на лету не подставляется — §3.2).
        Section.objects.filter(project=project, code="АР").update(
            canonical_mark=None,
        )
        cleared = self._get(
            SECTIONS_URL.format(code=project.code),
            self.read_raw,
        ).json()
        cleared_marks = {
            row["code"]: row["canonical_mark"] for row in cleared["sections"]
        }
        self.assertIsNone(cleared_marks["АР"])

    def test_state_comes_from_model(self):
        """Архивный раздел остаётся в снимке со ``state="archived"`` (§3.5)."""
        self._section("АР", order=1)
        self._section("КР", order=2, state=Section.STATE_ARCHIVED)

        data = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        states = {row["code"]: row["state"] for row in data["sections"]}

        self.assertEqual(states["АР"], "active")
        self.assertEqual(states["КР"], "archived")
        self.assertEqual(
            len(data["sections"]),
            2,
            "архивный раздел из снимка не исчезает — иначе приёмник не отличит "
            "архивацию от удаления",
        )

    def test_updated_at_is_section_timestamp_not_request_moment(self):
        """``updated_at`` строки — момент изменения факта, а не время запроса."""
        section = self._section("АР", order=1)
        stored = section.updated_at

        first = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        second = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()

        self.assertEqual(
            first["sections"][0]["updated_at"],
            second["sections"][0]["updated_at"],
            "время запроса не должно попадать в строку раздела",
        )
        reported = datetime.fromisoformat(
            first["sections"][0]["updated_at"].replace("Z", "+00:00"),
        )
        self.assertEqual(
            reported,
            stored.astimezone(dt_timezone.utc),
            "снимок обязан отдавать Section.updated_at",
        )

    def test_parent_code_and_canonical_mark_of_subsection(self):
        """Строка подраздела: ``parent_code`` — код раздела-владельца (§3.2)."""
        self._section("ИОС", order=1, canonical_mark=None)
        self._section("ИОС3", order=2, parent_code="ИОС")

        data = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        rows = {row["code"]: row for row in data["sections"]}

        self.assertIsNone(rows["ИОС"]["parent_code"])
        self.assertEqual(rows["ИОС3"]["parent_code"], "ИОС")
        self.assertIsNone(
            rows["ИОС3"]["canonical_mark"],
            "подраздел маркой ГОСТ не является",
        )

    def test_deployed_project_snapshot_has_ios_subsection_rows(self):
        """К0-a штатно созданного проекта: подразделы ИОС — строки из модели.

        Решение владельца 14.12.2026: подраздел — настоящая запись раздела
        проекта (вложенная в «ИОС»). Шесть кодов ``ИОС1…ИОС6`` приходят в
        снимке теми же, что отдаёт образец пресета К0-b (§3.3), поэтому
        приёмник по §3.4 не считает их архивными. Проект создаётся обычным
        развёртыванием пресета — значения не подставляются в тесте.
        """
        project = create_project_from_template(
            company=self.company,
            code="K0-IOS-ROWS",
            name="Проект с подразделами ИОС",
            customer_id=None,
            gip=None,
            created_by=self.admin,
            base_code="9090-90",
            stage=Project.STAGE_PD,
            object_type="residential",
            deploy_scope="pd",
        )

        data = self._get(
            SECTIONS_URL.format(code=project.code),
            self.read_raw,
        ).json()
        rows = {row["code"]: row for row in data["sections"]}

        self.assertEqual(
            sorted(
                code for code in rows
                if code.startswith("ИОС") and code != "ИОС"
            ),
            IOS_SUBSECTION_CODES,
        )
        for code in IOS_SUBSECTION_CODES:
            self.assertEqual(rows[code]["parent_code"], "ИОС")
            self.assertEqual(rows[code]["origin"], "preset")
            self.assertEqual(rows[code]["state"], "active")
            self.assertIsNone(rows[code]["canonical_mark"])
        self.assertEqual(
            rows["ИОС1"]["name"],
            "Подраздел 5.1. Система электроснабжения",
            "наименование — полное по ПП № 87, из справочника СОД",
        )
        self.assertIsNone(rows["ИОС"]["parent_code"])

    def test_assigned_fields_are_reported_only_for_assigned_origin(self):
        """``assigned_by_label`` / ``assigned_at`` — только у ``origin=assigned``."""
        moment = timezone.now()
        self._section(
            "ЗАДАНО",
            order=1,
            origin=Section.ORIGIN_ASSIGNED,
            assigned_by_label="ГИП Иванов",
            assigned_at=moment,
        )
        self._section(
            "ПРЕСЕТ",
            order=2,
            assigned_by_label="не должно утечь",
            assigned_at=moment,
        )

        data = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        rows = {row["code"]: row for row in data["sections"]}

        self.assertEqual(rows["ЗАДАНО"]["assigned_by_label"], "ГИП Иванов")
        self.assertRegex(rows["ЗАДАНО"]["assigned_at"], ZULU_RE)
        self.assertIsNone(rows["ПРЕСЕТ"]["assigned_by_label"])
        self.assertIsNone(rows["ПРЕСЕТ"]["assigned_at"])

    def test_payload_version_stable_until_section_changes(self):
        section = self._section("АР", order=1)

        first = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        second = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()
        self.assertEqual(first["payload_version"], second["payload_version"])

        section.name = "Архитектурные решения (переименован)"
        section.save(update_fields=["name"])
        third = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()

        self.assertNotEqual(first["payload_version"], third["payload_version"])
        self.assertNotEqual(
            first["sections"][0]["payload_version"],
            third["sections"][0]["payload_version"],
        )

    def test_snapshot_does_not_expose_database_ids(self):
        self._section("АР", order=1)

        data = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        ).json()

        self.assertNotIn("id", data)
        self.assertNotIn("id", data["sections"][0])

    def test_foreign_project_returns_404(self):
        response = self._get(
            SECTIONS_URL.format(code=self.foreign_project.code),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")

    def test_unknown_project_returns_404(self):
        response = self._get(
            SECTIONS_URL.format(code="НЕТ-ТАКОГО"),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")

    def test_missing_token_returns_401(self):
        response = self._get(SECTIONS_URL.format(code=self.project.code))

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["code"], "unauthorized")

    def test_scope_is_required(self):
        response = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.narrow_raw,
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "forbidden")

    def test_snapshot_over_limit_returns_500(self):
        Section.objects.bulk_create([
            Section(
                project=self.project,
                code=f"S{index:03d}",
                name=f"Раздел {index}",
                order=index,
            )
            for index in range(201)
        ])

        response = self._get(
            SECTIONS_URL.format(code=self.project.code),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 500)
        payload = response.json()
        self.assertEqual(payload["code"], "internal_error")
        self.assertNotIn("sections", payload)


class PresetSnapshotApiTests(K0ApiTestCase):
    """К0-b: пресет-образец по паре «стадия + тип объекта» (§3.3)."""

    def test_snapshot_required_fields_and_types(self):
        response = self._get(
            PRESET_URL.format(stage="PD", object_type="linear"),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        for field in (
            "schema_version",
            "preset_key",
            "stage",
            "object_type",
            "template",
            "payload_version",
            "generated_at",
            "sections",
        ):
            self.assertIn(field, data, msg=field)

        self.assertEqual(data["schema_version"], "k0-preset-v1")
        self.assertEqual(data["preset_key"], "PD:linear")
        self.assertEqual(data["stage"], "PD")
        self.assertEqual(data["object_type"], "linear")
        self.assertEqual(data["template"], "PD_87")
        self.assertRegex(data["payload_version"], PRESET_VERSION_RE)
        self.assertRegex(data["generated_at"], ZULU_RE)

        row = data["sections"][0]
        for field in (
            "code",
            "name",
            "order",
            "parent_code",
            "canonical_mark",
            "note",
        ):
            self.assertIn(field, row, msg=field)
        self.assertLessEqual(len(row["code"]), 20)

    def test_all_pairs_match_presets_matrix(self):
        for (stage, object_type), preset in PRESETS.items():
            with self.subTest(stage=stage, object_type=object_type):
                response = self._get(
                    PRESET_URL.format(stage=stage, object_type=object_type),
                    self.read_raw,
                )
                self.assertEqual(response.status_code, 200)
                data = response.json()

                # Подразделы ИОС — отдельные строки под своим разделом (Д7),
                # поэтому снимок сравнивается с пресетом с учётом подразделов.
                expected = expected_preset_rows(preset)
                self.assertEqual(
                    [row["code"] for row in data["sections"]],
                    [code for code, _name, _parent in expected],
                )
                self.assertEqual(
                    [row["name"] for row in data["sections"]],
                    [name for _code, name, _parent in expected],
                )
                self.assertEqual(
                    [row["parent_code"] for row in data["sections"]],
                    [parent for _code, _name, parent in expected],
                )
                self.assertEqual(
                    [row["order"] for row in data["sections"]],
                    list(range(1, len(expected) + 1)),
                )
                self.assertEqual(
                    data["template"],
                    "RD_GOST" if stage == Project.STAGE_RD else "PD_87",
                )
                self.assertEqual(data["stage"], stage)
                self.assertEqual(data["preset_key"], f"{stage}:{object_type}")

    def test_pp_preset_pair_returns_five_codes(self):
        """ПП-пресет адресуется парой ``("PP", <object_type>)`` — 5 кодов.

        §1.3.1: облегчённый объём ПП № 87, шаблон состава — ``PD_87``.
        Подразделы ИОС входят в тот же снимок отдельными строками, поэтому
        «пять кодов» — это строки верхнего уровня, а не ``len(sections)``.
        """
        for object_type in ("residential", "public", "industrial", "linear"):
            with self.subTest(object_type=object_type):
                response = self._get(
                    PRESET_URL.format(stage="PP", object_type=object_type),
                    self.read_raw,
                )
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data["preset_key"], f"PP:{object_type}")
                self.assertEqual(data["stage"], "PP")
                self.assertEqual(data["template"], "PD_87")
                self.assertEqual(
                    [
                        row["code"] for row in data["sections"]
                        if row["parent_code"] is None
                    ],
                    ["ПЗ", "ПЗУ", "АР", "КР", "ИОС"],
                )

    def test_ios_subsections_are_child_rows_of_ios(self):
        """Д7: К0-b для ``PD`` и для ``PP`` несёт подразделы ИОС.

        Строки подразделов имеют ``parent_code="ИОС"``, коды ``ИОС1…ИОС6`` —
        те же, что создаёт развёртывание (``{base}-ИОС{N}``), имена — из
        справочника подразделов, порядок — сразу за разделом ИОС, без точки
        в коде (§1.2: допустимые символы кода ``section.code`` точки не
        содержат; точка живёт только в шифре тома ``Folder.code``).
        """
        ios_dictionary = next(
            item for item in PD_SECTIONS if item["mark"] == "ИОС"
        )
        for stage in ("PD", "PP"):
            with self.subTest(stage=stage):
                data = self._get(
                    PRESET_URL.format(stage=stage, object_type="residential"),
                    self.read_raw,
                ).json()
                rows = [
                    row for row in data["sections"]
                    if row["parent_code"] is not None
                ]
                self.assertEqual(
                    [row["code"] for row in rows],
                    IOS_SUBSECTION_CODES,
                )
                self.assertEqual(
                    {row["parent_code"] for row in rows},
                    {"ИОС"},
                )
                self.assertEqual(
                    [row["name"] for row in rows],
                    [
                        subsection["name"]
                        for subsection in ios_dictionary["subsections"]
                    ],
                )
                for row in rows:
                    self.assertNotIn(".", row["code"])
                    # Марки ГОСТ подразделы не имеют — то же правило, что у
                    # остальных строк без соответствия в CANONICAL_MARKS.
                    self.assertIsNone(row["canonical_mark"])

                codes = [row["code"] for row in data["sections"]]
                self.assertEqual(
                    codes.index("ИОС") + 1,
                    codes.index("ИОС1"),
                    "подразделы должны идти сразу за разделом ИОС",
                )

    def test_rd_preset_has_no_ios_subsections(self):
        """У РД ИОС-ветки нет: в К0-b подразделов не появляется."""
        for object_type in ("residential", "linear"):
            with self.subTest(object_type=object_type):
                data = self._get(
                    PRESET_URL.format(stage="RD", object_type=object_type),
                    self.read_raw,
                ).json()
                self.assertEqual(
                    [
                        row["code"] for row in data["sections"]
                        if row["parent_code"] is not None
                    ],
                    [],
                )

    def test_legacy_stage_alias_p_serves_pd_preset(self):
        """Legacy ``P`` на чтении — это ПД: 200 и ``PD``-конверт, без ``P:…``.

        §1.3 правило 4: ``P`` — единственный допустимый legacy-алиас ПД;
        наружу отдаётся только канонический код, ``P:…`` не отдаётся никогда.
        """
        response = self._get(
            PRESET_URL.format(stage="P", object_type="residential"),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["stage"], "PD")
        self.assertEqual(data["preset_key"], "PD:residential")
        self.assertEqual(
            [
                row["code"] for row in data["sections"]
                if row["parent_code"] is None
            ],
            [item["mark"] for item in PRESETS[(Project.STAGE_PD, "residential")]],
        )
        self.assertNotIn("P:", data["preset_key"])

    def test_note_of_nonproduction_tx_is_passed_through(self):
        data = self._get(
            PRESET_URL.format(stage="PD", object_type="residential"),
            self.read_raw,
        ).json()

        notes = {row["code"]: row["note"] for row in data["sections"]}
        self.assertIn("в задании на проектирование", notes["ТХ"])

    def test_preset_payload_version_is_stable(self):
        first = self._get(
            PRESET_URL.format(stage="RD", object_type="industrial"),
            self.read_raw,
        ).json()
        second = self._get(
            PRESET_URL.format(stage="RD", object_type="industrial"),
            self.read_raw,
        ).json()

        self.assertEqual(first["payload_version"], second["payload_version"])

    def test_unknown_pair_returns_404(self):
        for stage, object_type in (("X", "linear"), ("PD", "unknown")):
            with self.subTest(stage=stage, object_type=object_type):
                response = self._get(
                    PRESET_URL.format(stage=stage, object_type=object_type),
                    self.read_raw,
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["code"], "not_found")

    def test_pp_with_unknown_object_type_returns_404(self):
        """Пара ``PP`` + неизвестный тип объекта — ``404 not_found`` (M6.4).

        К0-b адресуется парой: стадия ``PP`` существует, но пары с таким
        типом объекта в матрице нет, поэтому отказ, а не пустой пресет.
        """
        response = self._get(
            PRESET_URL.format(stage="PP", object_type="unknown"),
            self.read_raw,
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["code"], "not_found")

    def test_scope_is_required(self):
        response = self._get(
            PRESET_URL.format(stage="PD", object_type="residential"),
            self.narrow_raw,
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "forbidden")

    def test_missing_token_returns_401(self):
        response = self._get(PRESET_URL.format(stage="PD", object_type="residential"))

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["code"], "unauthorized")


class ErrorEnvelopeTests(K0ApiTestCase):
    """Единый конверт ошибок на весь /api/v1/ (П4, §2.2)."""

    def test_error_envelope_has_contract_fields(self):
        response = self._get(SECTIONS_URL.format(code=self.project.code))

        self.assertEqual(response.status_code, 401)
        payload = response.json()
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["code"], "unauthorized")
        self.assertIsInstance(payload["error"], str)
        self.assertTrue(payload["error"])
        # Переходное дублирование для потребителей 4A–4D на одну редакцию.
        self.assertIn("errors", payload)

    def test_error_body_does_not_leak_token(self):
        response = self._get(
            SECTIONS_URL.format(code=self.project.code),
            "invalid-k0-token",
        )

        self.assertEqual(response.status_code, 401)
        self.assertNotIn("invalid-k0-token", response.content.decode())

    def test_validation_error_carries_validation_code(self):
        _token, raw = self._make_token(ApiToken.Scope.PROJECTS_CREATE)

        response = self.client.post(
            "/api/v1/projects/",
            data="{не json",
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {raw}",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "validation_error")


class EnabledPullContractsTests(K0ApiTestCase):
    """Ревизия 2.7: К4 и К5 отдают частичный 200, а не 501 (§4.1–§4.3).

    Требование С10 («501 на весь роут») снято решением владельца «включить оба
    сразу»; вместо него действует правило перехода §4.3. Здесь проверяется
    **общая** для обоих маршрутов часть — обязательный параметр этапа
    (``400``, а не пустой успех) и изоляция компании (``404``); полнота схем
    проверяется в ``test_k4_speed_api.py`` и ``test_k5_presentations_api.py``.
    """

    def setUp(self):
        super().setUp()
        _token, self.tasks_raw = self._make_token(ApiToken.Scope.TASKS_READ)

    def test_pull_contracts_require_stage_param(self):
        """§4: без обязательного параметра — ``400``, а не пустой ``200``."""
        for url in (
            SPEED_URL.format(code=self.project.code),
            PRESENTATIONS_URL.format(code=self.project.code),
        ):
            with self.subTest(url=url):
                response = self._get(url, self.tasks_raw)
                self.assertEqual(response.status_code, 400)
                payload = response.json()
                self.assertEqual(payload["code"], "validation_error")
                self.assertEqual(payload["status"], "error")
                # Снимка в теле нет ни под каким именем (§2.2).
                self.assertNotIn("schema_version", payload)

    def test_pull_contracts_keep_project_isolation(self):
        """Чужой проект неотличим от несуществующего (``404``, §2)."""
        for url in (
            SPEED_URL.format(code=self.foreign_project.code),
            PRESENTATIONS_URL.format(code=self.foreign_project.code),
        ):
            with self.subTest(url=url):
                response = self._get(url, self.tasks_raw)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["code"], "not_found")
