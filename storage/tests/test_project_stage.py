from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from storage.domain.models import Company, Project
from storage.domain.services import create_project, update_project


User = get_user_model()


class ProjectStageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username='stage_admin', password='pass')
        self.company = Company.objects.create(name='Stage')
        self.client.force_login(self.user)

    def _project(self, code, stage=None):
        return create_project(
            company=self.company,
            code=code,
            name=f'Проект {code}',
            customer_id=None,
            created_by=self.user,
            stage=stage,
        )

    def test_create_without_stage_is_empty(self):
        project = self._project('STG-NONE')
        project.refresh_from_db()
        self.assertIsNone(project.stage)

    def test_set_pd_and_rd(self):
        p = self._project('STG-P', stage=Project.STAGE_PD)
        rd = self._project('STG-RD', stage=Project.STAGE_RD)
        p.refresh_from_db()
        rd.refresh_from_db()
        self.assertEqual(p.stage, Project.STAGE_PD)
        self.assertEqual(rd.stage, 'RD')

    def test_invalid_stage_rejected_on_update(self):
        project = self._project('STG-BAD')
        with self.assertRaises(ValueError):
            update_project(self.user, project, stage='XX')
        project.refresh_from_db()
        self.assertIsNone(project.stage)

    def test_unknown_stage_rejected_on_create(self):
        """``EP``/``ЭП``/``p``/``XX`` — отказ на создании с фактическим значением.

        M2 аудита С15: ``create_project`` писал любое значение. Валидация одна
        на все пути записи (``stages.ensure_known_stage``), поэтому в базе не
        может появиться стадия вне перечня ПП/ПД/РД.
        """
        for stage in ('EP', 'ЭП', 'p', 'XX'):
            with self.subTest(stage=stage):
                with self.assertRaises(ValueError) as caught:
                    self._project(f'STG-BAD-{stage}', stage=stage)
                self.assertIn(stage, str(caught.exception))
                self.assertFalse(
                    Project.objects.filter(code=f'STG-BAD-{stage}').exists(),
                    'отказ не должен создавать проект',
                )

    def test_unknown_stage_rejected_on_update_keeps_value(self):
        """``update_project(stage='ЭП')`` — отказ, прежняя стадия не теряется."""
        project = self._project('STG-KEEP', stage=Project.STAGE_RD)
        with self.assertRaises(ValueError) as caught:
            update_project(self.user, project, stage='ЭП')
        self.assertIn('ЭП', str(caught.exception))
        project.refresh_from_db()
        self.assertEqual(project.stage, Project.STAGE_RD)

    def test_update_with_legacy_alias_saves_pd(self):
        """``update_project(stage='P')`` сохраняет ``PD`` (нормализация до записи).

        До правки по M2 ``P`` на записи отвергался, хотя по §1.3 правило 4 это
        допустимый алиас ПД; нормализация перед проверкой сделала поведение
        создания и редактирования единым.
        """
        project = self._project('STG-ALIAS')
        update_project(self.user, project, stage='P')
        project.refresh_from_db()
        self.assertEqual(project.stage, Project.STAGE_PD)

    def test_update_stage_and_clear(self):
        project = self._project('STG-UPD')
        update_project(self.user, project, stage=Project.STAGE_RD)
        project.refresh_from_db()
        self.assertEqual(project.stage, 'RD')
        update_project(self.user, project, stage='')
        project.refresh_from_db()
        self.assertIsNone(project.stage)

    def test_list_shows_dash_for_empty_stage(self):
        self._project('STG-LIST')
        response = self.client.get(reverse('storage:project_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'STG-LIST')
        self.assertContains(response, '<td>—</td>', html=False)

    def test_list_shows_stage_label(self):
        self._project('STG-SHOW', stage=Project.STAGE_RD)
        response = self.client.get(reverse('storage:project_list'))
        self.assertContains(response, '<td>РД</td>', html=False)

    def test_edit_form_keeps_stage_outside_choices(self):
        """Форма редактирования показывает значение вне перечня выбранным (M3).

        Строка с legacy-кодом ``P`` (в базе до применения миграции 0057 или
        записанная путём, обходившим валидацию) не совпадала ни с одним
        вариантом перечня: браузер показывал «Не указана», а сохранение
        карточки обнуляло стадию (``ProjectEditView`` передаёт ``stage``
        всегда). Теперь такая строка даёт отдельный вариант «legacy».
        """
        project = self._project('STG-LEGACY')
        Project.objects.filter(pk=project.pk).update(stage='P')

        response = self.client.get(reverse('storage:project_list'))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('value="P" selected', html)
        self.assertIn('(legacy', html)
        # Канонические варианты перечня остаются на месте.
        for value in (Project.STAGE_PP, Project.STAGE_PD, Project.STAGE_RD):
            self.assertIn(f'value="{value}"', html)

    def test_edit_form_has_no_legacy_option_for_canonical_stage(self):
        """Для канонической стадии лишнего варианта «legacy» в форме нет."""
        self._project('STG-CANON', stage=Project.STAGE_PP)
        response = self.client.get(reverse('storage:project_list'))
        html = response.content.decode()
        self.assertIn('value="PP" selected', html)
        self.assertNotIn('(legacy', html)
