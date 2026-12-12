"""Расхождение К0-a / К0-b по строкам подразделов ИОС (MAJOR-3 аудита С3).

**Что зафиксировано.** Снимок пресета К0-b отдаёт подразделы раздела ``ИОС``
отдельными строками ``sections[]`` (``ИОС1``…``ИОС6``, ``parent_code="ИОС"``,
§3.3.1 ред. 2.5). Развёртывание пресета в проект создаёт под эти подразделы
**папки** (``{base}-ИОС{N}`` и том ``{base}-ИОС{N}.K``), а строк ``Section``
не создаёт — поэтому в снимке К0-a этих кодов нет и не будет.

**Следствие по §3.4.** Приёмник ГИП применяет К0-a как полный снимок: «код
физически отсутствует в снимке → трактует как ``archived``». После копирования
К0-b в зеркало первый же pull К0-a превратит шесть строк подразделов в
архивные, хотя в проекте они не удалялись и не архивировались — это
наблюдаемое расхождение двух ресурсов одного контракта.

**Почему тест, а не исправление.** Структура развёртывания (подраздел — папка,
а не строка ``Section``) — продуктовое решение владельца, а не дефект пакета
С3; менять её в правках по вердикту нельзя. Тест держит расхождение
видимым и падает, если одна из сторон молча изменится: исчезнут строки ИОС из
К0-b (тогда падение скажет «расхождение закрыто, обновите решение») либо
появятся строки ``Section`` в К0-a (тогда падение скажет «вариант (а)
реализован»). Вопрос владельцу — в worklog пакета С3
(``_analysis/sod_s3_audit_fixes.md``), вариант (а) — создавать строки
подразделов при развёртывании, вариант (б) — исключить подразделы из К0-b.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Folder, Project, UserProfile
from storage.domain.services.project_templates import create_project_from_template
from storage.domain.services.spine_sections import (
    build_preset_snapshot,
    build_sections_snapshot,
)

User = get_user_model()

IOS_SUBSECTION_CODES = ("ИОС1", "ИОС2", "ИОС3", "ИОС4", "ИОС5", "ИОС6")


class IosSubsectionsGapTests(TestCase):
    """К0-b несёт строки ``ИОС1…ИОС6``, К0-a — нет (расхождение зафиксировано)."""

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
            base_code="1234-56",
            stage=Project.STAGE_PD,
            object_type="residential",
            deploy_scope="pd",
        )

    def test_preset_snapshot_has_ios_subsection_rows(self):
        preset = build_preset_snapshot(Project.STAGE_PD, "residential")
        subsections = [
            row for row in preset["sections"] if row["parent_code"] == "ИОС"
        ]

        self.assertEqual(
            tuple(row["code"] for row in subsections),
            IOS_SUBSECTION_CODES,
        )

    def test_project_snapshot_has_no_ios_subsection_rows(self):
        """В К0-a подразделов нет: развёртывание создаёт папки, не строки."""
        snapshot = build_sections_snapshot(self.project)
        codes = {row["code"] for row in snapshot["sections"]}

        self.assertIn("ИОС", codes, "раздел-владелец в снимке есть")
        self.assertFalse(
            codes & set(IOS_SUBSECTION_CODES),
            "строк Section подразделов быть не должно — иначе вариант (а) "
            "владельца реализован и тест-документация устарел",
        )

    def test_deployment_creates_subsection_folders_not_rows(self):
        """Факт проекта: подраздел живёт папкой с шифром ``{base}-ИОС{N}.K``."""
        folder_codes = set(
            Folder.objects.filter(project=self.project)
            .exclude(code="")
            .values_list("code", flat=True)
        )

        for number in range(1, 7):
            self.assertIn(
                f"1234-56-ИОС{number}.1",
                folder_codes,
                "том подраздела развёрнут папкой",
            )

    def test_receiver_would_archive_the_missing_codes_by_contract(self):
        """§3.4: отсутствие кода в полном снимке К0-a = архивация.

        Проверка формулирует следствие, а не поведение приёмника (его код в
        другом репозитории): набор «есть в К0-b, нет в К0-a» непуст.
        """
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

        missing = preset_codes - project_codes
        self.assertEqual(
            missing,
            set(IOS_SUBSECTION_CODES),
            "приёмник по §3.4 заархивирует ровно эти строки",
        )
