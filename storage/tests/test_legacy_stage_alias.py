"""Legacy-код стадии ПД ``P`` в модели: хранится ``PD``, читается как ``PD``.

Вынесено из ``test_project_templates.py`` отдельным модулем: правило проекта
``AGENTS.md`` «один файл не более 800 строк» (после добавления тестов записей
подразделов ИОС файл перешёл предел). Тесты перенесены без изменения логики.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from storage.domain.models import Company, Project
from storage.domain.project_templates import PRESETS
from storage.domain.services import (
    create_project_from_template,
    deploy_preset_to_project,
)
from storage.domain.services.spine_sections import (
    TEMPLATE_BY_STAGE,
    build_sections_snapshot,
)
from storage.domain.stages import (
    STAGE_PD,
    STAGE_PP,
    STAGE_RD,
    normalize_stage,
)

User = get_user_model()


class LegacyStageAliasTests(TestCase):
    """Legacy-код ПД ``P``: хранится ``PD``, читается как ``PD`` (§1.3, п. 4).

    До переименования пакетом С15 код ПД в модели был ``P``. Переименование
    значений — data-миграция 0057, но чтение обязано работать и до неё:
    ``P`` — единственный допустимый алиас ПД, наружу отдаётся только ``PD``.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='legacy_stage_admin',
            password='pass',
        )
        self.company = Company.objects.create(name='LegacyStage Co')

    def _legacy_project(self, code='LEGACY-P'):
        """Проект с ``stage='P'`` в базе — как до миграции 0057.

        Пишем через queryset, а не через сервис: сервис нормализует стадию на
        записи (``P`` в базу больше не попадает), а проверяется именно чтение
        уже существующего legacy-значения.
        """
        project = Project.objects.create(
            company=self.company,
            code=code,
            name='Старый проект ПД',
            status='active',
            stage=STAGE_PD,
            object_type='residential',
            created_by=self.user,
        )
        Project.objects.filter(pk=project.pk).update(stage='P')
        project.refresh_from_db()
        self.assertEqual(project.stage, 'P')
        return project

    def test_legacy_value_normalized_to_pd(self):
        """``normalize_stage``: ``P`` → ``PD``, канонические коды не меняются."""
        self.assertEqual(normalize_stage('P'), STAGE_PD)
        self.assertEqual(normalize_stage(STAGE_PP), STAGE_PP)
        self.assertEqual(normalize_stage(STAGE_PD), STAGE_PD)
        self.assertEqual(normalize_stage(STAGE_RD), STAGE_RD)
        self.assertEqual(normalize_stage(None), '')
        self.assertEqual(normalize_stage(''), '')

    def test_legacy_alias_normalized_on_create_from_template(self):
        """``create_project_from_template(stage='P')`` пишет в базу ``PD``.

        M2 аудита С15: нормализация была, проверки перечня не было; теперь
        оба шага делает ``stages.ensure_known_stage`` в ``create_project``.
        """
        project = create_project_from_template(
            company=self.company,
            code='LEGACY-WRITE',
            name='Запись legacy-кода',
            customer_id=None,
            gip=None,
            created_by=self.user,
            template_key=None,
            base_code='2345-12',
            stage='P',
            object_type='residential',
            deploy_scope='pd',
        )
        project.refresh_from_db()
        self.assertEqual(project.stage, STAGE_PD)
        self.assertNotEqual(project.stage, 'P')

    def test_legacy_stage_uses_pd_template(self):
        """``TEMPLATE_BY_STAGE`` отвечает ПД-шаблоном и для legacy ``P``."""
        self.assertEqual(TEMPLATE_BY_STAGE[normalize_stage('P')], 'PD_87')
        self.assertEqual(TEMPLATE_BY_STAGE[STAGE_PP], 'PD_87')
        self.assertEqual(TEMPLATE_BY_STAGE[STAGE_PD], 'PD_87')
        self.assertEqual(TEMPLATE_BY_STAGE[STAGE_RD], 'RD_GOST')

    def test_legacy_stage_expands_pd_preset(self):
        """Проект с ``stage='P'`` разворачивается ПД-набором (13 кодов, Д6)."""
        from storage.domain.services.section_selection import scope_section_codes

        project = self._legacy_project()
        pd_codes = [item['mark'] for item in PRESETS[(STAGE_PD, 'residential')]]
        legacy_codes = list(
            scope_section_codes(project.object_type, 'pd', project.stage)
        )
        self.assertEqual(legacy_codes, pd_codes)
        self.assertEqual(len(legacy_codes), 13)

        created = deploy_preset_to_project(self.user, project, 'pd')
        self.assertTrue(created, 'ПД-набор не развернулся в legacy-проект')
        codes = set(
            project.sections.exclude(code='COMMON')
            .filter(parent_code__isnull=True)
            .values_list('code', flat=True)
        )
        self.assertEqual(codes, set(pd_codes))
        # Подразделы ИОС разворачиваются строками и здесь (13 + 6 = 19 строк).
        self.assertEqual(
            sorted(
                project.sections.filter(parent_code='ИОС')
                .values_list('code', flat=True)
            ),
            [f'ИОС{number}' for number in range(1, 7)],
        )

    def test_legacy_stage_snapshot_reports_pd(self):
        """К0-a для legacy-строки отдаёт ``PD`` — не ``P`` и не ошибку."""
        project = self._legacy_project('LEGACY-K0')
        snapshot = build_sections_snapshot(project)
        self.assertEqual(snapshot['project_stage'], STAGE_PD)
        self.assertEqual(snapshot['preset_key'], 'PD:residential')
        self.assertNotIn('P:', snapshot['preset_key'])
