import shutil
import tempfile
from datetime import date
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from issues.models import Issue
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    Section,
    UserProfile,
)
from storage.management.commands.create_demo_project import (
    Command,
    DEMO_CODE,
    DEMO_PASSWORD,
)
from waves.domain.models import Increment, Wave, WaveStatusLog


User = get_user_model()


class CreateDemoProjectTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)

    def _run(self, **options):
        stdout = StringIO()
        # Спринт 7: тестовый раннер принудительно ставит DEBUG=False,
        # поэтому все вызовы проходят с force=True (guard проверяется
        # отдельно в test_sprint7.DemoCommandGuardTests).
        options.setdefault('force', True)
        call_command(
            'create_demo_project',
            stdout=stdout,
            stderr=StringIO(),
            **options,
        )
        return stdout.getvalue()

    def test_create_demo_project_fills_data_and_public_link(self):
        output = self._run()

        project = Project.objects.get(code=DEMO_CODE)
        self.assertEqual(project.name, 'Демо-проект ЖК Солнечный')
        self.assertEqual(project.template_key, 'FULL')
        self.assertEqual(Document.objects.filter(project=project).count(), 4)
        self.assertEqual(
            DocumentVersion.objects.filter(document__project=project).count(),
            5,
        )
        self.assertEqual(Issue.objects.filter(document__project=project).count(), 6)

        plan = Document.objects.get(
            project=project,
            code='2345-12-АР-01',
        )
        self.assertEqual(plan.versions.count(), 2)
        self.assertIsNotNone(plan.public_link_token)
        self.assertIn('Демо-проект создан', output)
        self.assertIn('Share-ссылка:', output)
        for username in (
            'demo_admin',
            'demo_checker',
            'demo_developer',
            'demo_gip',
        ):
            self.assertIn(f'{username} / {DEMO_PASSWORD}', output)

        self.assertTrue(
            self.client.login(username='demo_admin', password=DEMO_PASSWORD)
        )
        response = self.client.get(
            reverse('storage:project_detail', args=[project.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Демо-проект ЖК Солнечный')
        self.assertContains(response, 'План 1 этажа')

        share_url = (
            reverse('storage:document_detail', args=[plan.pk])
            + f'?share={plan.public_link_token}'
        )
        public_response = Client().get(share_url)
        self.assertEqual(public_response.status_code, 200)
        self.assertContains(public_response, 'План 1 этажа')
        self.assertNotContains(
            public_response,
            'Проверить размеры помещения на плане 1 этажа.',
        )

    def test_second_run_without_reset_fails(self):
        self._run()

        with self.assertRaises(CommandError) as error:
            self._run()

        self.assertIn('--reset', str(error.exception))
        self.assertEqual(Project.objects.filter(code=DEMO_CODE).count(), 1)

    def test_reset_recreates_project(self):
        self._run()
        old_pk = Project.objects.get(code=DEMO_CODE).pk

        self._run(reset=True)

        project = Project.objects.get(code=DEMO_CODE)
        self.assertNotEqual(project.pk, old_pk)
        self.assertFalse(Project.objects.filter(pk=old_pk).exists())
        self.assertEqual(Document.objects.filter(project=project).count(), 4)
        self.assertEqual(Issue.objects.filter(document__project=project).count(), 6)

    def _live_wave(self, project):
        """Цикл вне статуса «Планируется» — как после работы в UI."""
        gip = User.objects.get(username='demo_gip')
        return Wave.objects.create(
            project=project,
            number=1,
            goal='Демо-цикл, запущенный в интерфейсе',
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            status=Wave.Status.IN_PROGRESS,
            created_by=gip,
        )

    def test_reset_removes_project_with_live_wave(self):
        """--reset работает и после запуска цикла (правка по повторному аудиту)."""
        self._run()
        old = Project.objects.get(code=DEMO_CODE)
        wave = self._live_wave(old)

        self._run(reset=True)

        new = Project.objects.get(code=DEMO_CODE)
        self.assertNotEqual(new.pk, old.pk)
        self.assertFalse(Project.objects.filter(pk=old.pk).exists())
        self.assertFalse(Wave.objects.filter(pk=wave.pk).exists())
        self.assertEqual(Wave.objects.filter(project=new).count(), 0)

    def test_replan_waves_logs_status_change_before_removal(self):
        """Перевод в «Планируется» не молчит: прежний статус остаётся в журнале."""
        self._run()
        project = Project.objects.get(code=DEMO_CODE)
        wave = self._live_wave(project)
        maintainer = User.objects.get(username='demo_gip')

        Command()._replan_waves_for_removal(project, maintainer)

        wave.refresh_from_db()
        self.assertEqual(wave.status, Wave.Status.PLANNED)
        log = WaveStatusLog.objects.get(wave=wave)
        self.assertEqual(log.old_status, Wave.Status.IN_PROGRESS)
        self.assertEqual(log.new_status, Wave.Status.PLANNED)
        self.assertEqual(log.changed_by_id, maintainer.pk)
        self.assertIn('--reset', log.comment)

    def _planned_wave_with_increment(self, project):
        """Цикл «Планируется» с комплектом — `Increment.wave` PROTECT."""
        gip = User.objects.get(username='demo_gip')
        wave = Wave.objects.create(
            project=project,
            number=1,
            goal='Демо-цикл с предъявляемым комплектом',
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            status=Wave.Status.PLANNED,
            created_by=gip,
        )
        increment = Increment.objects.create(
            project=project,
            wave=wave,
            number=1,
            name='Демо-комплект',
            created_by=gip,
        )
        return wave, increment

    def test_reset_removes_project_with_increment(self):
        """--reset работает и когда у планового цикла есть комплект.

        ``Increment.wave`` — ``PROTECT``: без подготовки комплектов
        `project.delete()` каскадом удалял бы цикл и падал
        необработанным ``ProtectedError`` (правка по аудиту Ф0.2).
        """
        self._run()
        old = Project.objects.get(code=DEMO_CODE)
        wave, increment = self._planned_wave_with_increment(old)

        self._run(reset=True)

        new = Project.objects.get(code=DEMO_CODE)
        self.assertNotEqual(new.pk, old.pk)
        self.assertFalse(Project.objects.filter(pk=old.pk).exists())
        self.assertFalse(Wave.objects.filter(pk=wave.pk).exists())
        self.assertFalse(Increment.objects.filter(pk=increment.pk).exists())
        self.assertEqual(Increment.objects.filter(project=new).count(), 0)

    def test_company_id_and_user_username_are_used(self):
        company = Company.objects.create(name='Тестовая компания')
        admin = User.objects.create_user('owner_admin', password='secret')
        UserProfile.objects.update_or_create(user=admin, defaults={'role': 'admin', 'company': company})[0]

        self._run(company_id=company.pk, user_username='owner_admin')

        project = Project.objects.get(code=DEMO_CODE)
        self.assertEqual(project.company_id, company.pk)
        self.assertEqual(project.created_by_id, admin.pk)

    def test_sections_canon_creates_exactly_seven_canon_sections_without_pd(self):
        self._run(sections='canon')

        project = Project.objects.get(code=DEMO_CODE)
        self.assertEqual(project.template_key, 'canon')
        pairs = list(
            Section.objects.filter(project=project)
            .order_by('order')
            .values_list('code', 'order')
        )
        # COMMON (order 0) — служебный раздел, далее ровно 7 канонических.
        self.assertEqual(
            pairs,
            [
                ('COMMON', 0),
                ('ГП', 1), ('АР', 2), ('КЖ', 3), ('КМ', 4), ('ОВ', 5),
                ('ВК', 6), ('ХС', 7), ('ТМ', 8), ('ЭС', 9), ('ЭМ', 10),
                ('ЭО', 11), ('ЭОМ', 12), ('ПС', 13), ('ОС', 14), ('СС', 15),
                ('РТ', 16), ('СПА', 17), ('ОГЗ', 18), ('АК', 19), ('ГСН', 20),
                ('ГСВ', 21), ('НВК', 22), ('ТС', 23), ('ЭН', 24),
            ],
        )
        self.assertEqual(Section.objects.filter(project=project).exclude(code='COMMON').count(), 24)
        eom = Section.objects.get(project=project, code='ЭОМ')
        self.assertEqual(
            eom.name,
            'Силовое электрооборудование и электрическое освещение (внутреннее)',
        )
        # Разделы ПД (ПЗ, ПЗУ) в РД-пресете не разворачиваются.
        for pd_code in ('ПЗ', 'ПЗУ', 'ИОС', 'ТБЭ'):
            self.assertFalse(Section.objects.filter(project=project, code=pd_code).exists())


class DemoIncrementRemovalTests(TestCase):
    """Подготовка `--reset` к PROTECT «Increment.wave» (правка по аудиту Ф0.2).

    Файлы здесь не пишутся: проверяется порядок удаления (комплекты →
    проект), из-за которого без подготовки `project.delete()` падал
    необработанным `ProtectedError`.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Компания --reset')
        self.gip = User.objects.create_user('reset_gip', password='pass')
        UserProfile.objects.update_or_create(
            user=self.gip,
            defaults={'role': 'gip', 'company': self.company},
        )
        self.project = Project.objects.create(
            company=self.company,
            code='RESET-1',
            name='Проект --reset',
            status='active',
            created_by=self.gip,
        )
        self.wave = Wave.objects.create(
            project=self.project,
            number=1,
            goal='Цикл с предъявляемым комплектом',
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            status=Wave.Status.PLANNED,
            created_by=self.gip,
        )
        self.increment = Increment.objects.create(
            project=self.project,
            wave=self.wave,
            number=1,
            name='Демо-комплект',
            created_by=self.gip,
        )

    def _command(self):
        return Command(stdout=StringIO(), stderr=StringIO())

    def test_increment_protects_project_deletion(self):
        with self.assertRaises(ProtectedError):
            with transaction.atomic():
                self.project.delete()
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())

    def test_cleanup_drops_increments_and_project_is_removed(self):
        self._command()._drop_increments_for_removal(self.project)
        self.assertFalse(Increment.objects.filter(pk=self.increment.pk).exists())
        self.project.delete()
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())
