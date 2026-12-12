"""Расхождения К0-a / К0-b по строкам подразделов ИОС больше нет (С3, MAJOR-3).

**История.** Снимок пресета К0-b отдавал подразделы раздела ``ИОС`` отдельными
строками (``ИОС1``…``ИОС6``, ``parent_code="ИОС"``, §3.3.1 ред. 2.5), а
развёртывание пресета в проект создавало под них **только папки**
(``{base}-ИОС{N}`` и том ``{base}-ИОС{N}.K``) — строк ``Section`` не было.
По §3.4 приёмник ГИП применяет К0-a как полный снимок: «код физически
отсутствует в снимке → ``archived``». Первый же pull К0-a превратил бы шесть
строк подразделов в архивные, хотя в проекте их не удаляли. Этот файл держал
расхождение видимым и падал, если одна из сторон менялась.

**Решение владельца (14.12.2026, вариант (а), не пересматривается).**
Подразделы становятся **настоящими записями раздела** проекта (с указанием,
что они вложены в «ИОС»). Наименования — строго из справочника СОД, полные по
ПП № 87; сокращения вида «ИОС2 — водоснабжение» недопустимы.

**Что проверяет файл теперь.** Отсутствие расхождения: К0-a содержит те же
шесть строк, что К0-b (коды, полные наименования, ``parent_code``), и «набор
кодов, которые приёмник счёл бы архивными» пуст. Папки хранения при этом никуда
не делись — структура развёртывания не менялась, запись раздела её дополняет.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Folder, Project, UserProfile
from storage.domain.project_templates import PD_SECTIONS
from storage.domain.services.project_templates import create_project_from_template
from storage.domain.services.spine_sections import (
    build_preset_snapshot,
    build_sections_snapshot,
)
from storage.domain.stages import STAGE_PD, STAGE_PP

User = get_user_model()

IOS_SUBSECTION_CODES = ["ИОС1", "ИОС2", "ИОС3", "ИОС4", "ИОС5", "ИОС6"]
IOS_SUBSECTIONS = next(
    item for item in PD_SECTIONS if item["mark"] == "ИОС"
)["subsections"]
BASE_CODE = "1234-56"


class IosSubsectionsAgreementTests(TestCase):
    """К0-b и К0-a отдают подразделы ИОС одинаково — расхождения нет."""

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name="Компания ИОС")
        cls.admin = User.objects.create_user("ios-admin", password="pass")
        UserProfile.objects.update_or_create(
            user=cls.admin,
            defaults={"role": "admin", "company": cls.company},
        )
        cls.project = create_project_from_template(
            company=cls.company,
            code="IOS-GAP",
            name="Проект с пресетом ПД",
            customer_id=None,
            gip=None,
            created_by=cls.admin,
            base_code=BASE_CODE,
            stage=Project.STAGE_PD,
            object_type="residential",
            deploy_scope="pd",
        )

    def _subsection_rows(self, snapshot):
        return [
            row for row in snapshot["sections"] if row["parent_code"] == "ИОС"
        ]

    def test_project_snapshot_has_ios_subsection_rows(self):
        """К0-a: подразделы приходят строками — данные из модели, не подстановка."""
        snapshot = build_sections_snapshot(self.project)
        rows = self._subsection_rows(snapshot)
        ios = next(
            row for row in snapshot["sections"] if row["code"] == "ИОС"
        )

        self.assertEqual([row["code"] for row in rows], IOS_SUBSECTION_CODES)
        self.assertEqual(
            [row["name"] for row in rows],
            [subsection["name"] for subsection in IOS_SUBSECTIONS],
            "наименования — полные по ПП № 87 из справочника СОД",
        )
        self.assertEqual(
            [row["order"] for row in rows],
            list(range(ios["order"] + 1, ios["order"] + 7)),
            "order подраздела — сплошное продолжение порядка раздела ИОС",
        )
        self.assertEqual({row["origin"] for row in rows}, {"preset"})
        self.assertEqual({row["state"] for row in rows}, {"active"})
        self.assertEqual(
            [row["full_code"] for row in rows],
            [f"{BASE_CODE}-{code}" for code in IOS_SUBSECTION_CODES],
        )
        for row in rows:
            # Марка ГОСТ у подраздела — «честное отсутствие» (§3.2).
            self.assertIsNone(row["canonical_mark"])
            self.assertNotIn(
                ".",
                row["code"],
                "точка живёт только в шифре тома ({base}-ИОС{N}.K)",
            )

    def test_ios_subsections_follow_their_section_in_flat_snapshot(self):
        """MAJOR-3: в плоском снимке К0-a подраздел идёт сразу за ``ИОС``.

        Снимок сортируется по ``order`` и коду, поэтому проверяется именно
        порядок строк: расхождение нумерации (MAJOR-1) делало бы эту проверку
        красной. До правки такой проверки для К0-a не было ни в одном файле —
        был только тест для К0-b.
        """
        snapshot = build_sections_snapshot(self.project)
        codes = [row["code"] for row in snapshot["sections"]]

        self.assertEqual(
            codes.index("ИОС") + 1,
            codes.index("ИОС1"),
            "подразделы обязаны идти сразу за строкой раздела ИОС",
        )
        self.assertEqual(
            [
                row["order"] for row in snapshot["sections"]
                # COMMON — служебный контейнер с order=0, в состав пресета он
                # не входит и сплошную нумерацию не нарушает.
                if row["code"] != "COMMON"
            ],
            list(range(1, len(codes))),
            "порядок строк проекта — сплошной, без пересечения областей",
        )

    def test_full_row_sequence_matches_preset(self):
        """MAJOR-1: К0-a и К0-b дают одинаковый порядок строк целиком.

        Сравниваются коды, ``order`` и ``parent_code`` всех строк пресета и
        проекта: у ПД-пресета это 19 строк (13 разделов + 6 подразделов),
        где ``ИОС`` — пятая, подразделы — 6…11.
        """
        preset_rows = build_preset_snapshot(
            Project.STAGE_PD, "residential",
        )["sections"]
        project_rows = [
            row for row in build_sections_snapshot(self.project)["sections"]
            if row["code"] != "COMMON"
        ]

        def quadruple(rows):
            return [
                (row["code"], row["order"], row["parent_code"], row["name"])
                for row in rows
            ]

        self.assertEqual(quadruple(project_rows), quadruple(preset_rows))

    def test_no_preset_code_is_missing_from_project_snapshot(self):
        """§3.4: набор «есть в К0-b, нет в К0-a» пуст — архивировать нечего."""
        preset_codes = {
            row["code"]
            for row in build_preset_snapshot(
                Project.STAGE_PD, "residential",
            )["sections"]
        }
        project_codes = {
            row["code"]
            for row in build_sections_snapshot(self.project)["sections"]
        }

        self.assertEqual(
            preset_codes - project_codes,
            set(),
            "приёмник по §3.4 счёл бы эти строки архивными",
        )

    def test_preset_and_project_subsection_rows_agree(self):
        """Строки подразделов совпадают по коду, наименованию, родителю и порядку.

        ``order`` входит в сравнение с правки MAJOR-3 аудита 16.12.2026: без
        него расхождение нумерации К0-a/К0-b (MAJOR-1) было невидимо — тест
        оставался зелёным при любом порядке.
        """
        preset_rows = self._subsection_rows(
            build_preset_snapshot(Project.STAGE_PD, "residential"),
        )
        project_rows = self._subsection_rows(
            build_sections_snapshot(self.project),
        )

        def quadruple(rows):
            return [
                (row["code"], row["name"], row["parent_code"], row["order"])
                for row in rows
            ]

        self.assertEqual(quadruple(project_rows), quadruple(preset_rows))

    def test_pp_project_also_has_subsection_rows(self):
        """ПП-пресет содержит ``ИОС``, значит подразделы есть и в ПП-проекте."""
        project = create_project_from_template(
            company=self.company,
            code="IOS-GAP-PP",
            name="Проект с ПП-пресетом",
            customer_id=None,
            gip=None,
            created_by=self.admin,
            base_code=BASE_CODE,
            stage=STAGE_PP,
            object_type="residential",
            deploy_scope="pd",
        )

        rows = self._subsection_rows(build_sections_snapshot(project))

        self.assertEqual([row["code"] for row in rows], IOS_SUBSECTION_CODES)
        self.assertEqual(
            {row["parent_code"] for row in rows},
            {"ИОС"},
        )

    def test_deployment_still_creates_subsection_folders(self):
        """Папки и тома подразделов создаются по-прежнему — структура хранения.

        Запись раздела и папка живут вместе: запись отвечает за факт состава
        (§3.2), папка — за хранение документов. Схема та же, что у образца
        пресета: подраздел ``ИОС{N}`` → папка ``{base}-ИОС{N}`` и том
        ``{base}-ИОС{N}.K``.
        """
        folder_codes = set(
            Folder.objects.filter(project=self.project)
            .exclude(code="")
            .values_list("code", flat=True)
        )

        for number in range(1, 7):
            self.assertIn(f"{BASE_CODE}-ИОС{number}.1", folder_codes)

        # И строка раздела существует: одно другого не заменяет.
        self.assertEqual(
            self.project.sections.filter(parent_code="ИОС").count(),
            6,
        )
