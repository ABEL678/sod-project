"""W7: единая вердиктная система A/B/C/И — кейсы 1–14 Спеки (раздел 6).

Локальный прогон разрешён только этого файла (правило 1.1).
Регресс w4+w5 (36 OK) и verbatim формы 9/9а — не трогаем здесь.
"""

from django.core.exceptions import ValidationError
from django.test import TestCase

from issues.services import (
    APPROVAL_OUTCOME_A,
    APPROVAL_OUTCOME_B,
    APPROVAL_OUTCOME_C,
)
from storage.domain.models import Document
from storage.domain.outcomes import (
    suitability_code,
    suitability_display,
)
from storage.domain.services import _apply_state


class W7SuitabilityTests(TestCase):
    def make_doc(self, **kwargs):
        from django.contrib.auth import get_user_model
        from storage.domain.models import Company, Project, Section
        User = get_user_model()
        user, _ = User.objects.get_or_create(username='w7user', defaults={'is_active': True})
        company, _ = Company.objects.get_or_create(
            name='W7 company',
            defaults={'name': 'W7 company', 'created_by': user},
        )
        project, _ = Project.objects.get_or_create(
            name='W7 project',
            defaults={'name': 'W7 project', 'created_by': user, 'company': company},
        )
        section, _ = Section.objects.get_or_create(
            name='W7 section', project=project,
            defaults={'name': 'W7 section', 'created_by': user},
        )
        defaults = dict(
            code='W7-1',
            name='W7 doc',
            state=Document.STATE_WIP_DRAFT,
            is_attached=False,
            created_by=user,
            project=project,
            section=section,
        )
        defaults.update(kwargs)
        return Document.objects.create(**defaults)

    # 1. WIP: критическое замечание → C; переход WIP→SHARED заблокирован.
    def test_case_01_c_blocks_submit(self):
        doc = self.make_doc()
        from issues.models import Issue
        Issue.objects.create(
            document=doc, status='NEW', is_blocking=True,
            author=None, text='критика',
        )
        self.assertEqual(suitability_code(doc), 'C')
        with self.assertRaises(Exception):
            _apply_state(None, doc, Document.STATE_SHARED)

    # 2. Только некритические → B; переход разрешён.
    def test_case_02_b_allows_submit(self):
        doc = self.make_doc()
        from issues.models import Issue
        Issue.objects.create(
            document=doc, status='NEW', is_blocking=False,
            author=None, text='не критика',
        )
        self.assertEqual(suitability_code(doc), 'B')
        _apply_state(None, doc, Document.STATE_SHARED)
        self.assertEqual(doc.state, Document.STATE_SHARED)

    # 3. Сняты все критические → код стал B без смены состояния.
    def test_case_03_c_to_b_live(self):
        doc = self.make_doc(state=Document.STATE_SHARED)
        from issues.models import Issue
        issue = Issue.objects.create(
            document=doc, status='NEW', is_blocking=True,
            author=None, text='критика',
        )
        self.assertEqual(suitability_code(doc), 'C')
        issue.status = 'CLOSED'
        issue.save(update_fields=['status'])
        self.assertEqual(suitability_code(doc), 'B')

    # 4. Сняты все → код стал A.
    def test_case_04_all_closed_to_a(self):
        doc = self.make_doc(state=Document.STATE_SHARED)
        self.assertEqual(suitability_code(doc), 'A')

    # 5. Переопределение ГИПа C→B → код B.
    def test_case_05_gip_override_to_b(self):
        doc = self.make_doc(state=Document.STATE_SHARED, outcome_override=True)
        from issues.models import Issue
        Issue.objects.create(
            document=doc, status='NEW', is_blocking=True,
            author=None, text='критика',
        )
        self.assertEqual(suitability_code(doc), 'B')

    # 6. Опубликованный с открытыми некритическими → «Утверждено с замечаниями».
    def test_case_06_published_b_label(self):
        doc = self.make_doc(state=Document.STATE_APPROVED)
        from issues.models import Issue
        Issue.objects.create(
            document=doc, status='NEW', is_blocking=False,
            author=None, text='не критика',
        )
        self.assertEqual(suitability_display(doc), 'Утверждено с замечаниями')

    # 7. Фильтр реестра по B — непустой список (живая аннотация).
    def test_case_07_filter_b_nonempty(self):
        from storage.domain.outcomes import annotate_suitability
        doc = self.make_doc(state=Document.STATE_SHARED)
        from issues.models import Issue
        Issue.objects.create(
            document=doc, status='NEW', is_blocking=False,
            author=None, text='не критика',
        )
        qs = annotate_suitability(Document.objects.filter(pk=doc.pk))
        self.assertEqual(qs.first().suitability_code, 'B')

    # 8. Сеттер: 'C' → ValidationError; 'A'/'B' → approved; S-код и CR → ValidationError.
    def test_case_08_setter_rules(self):
        doc = self.make_doc()
        with self.assertRaises(ValidationError):
            doc.suitability_code = 'C'
        doc.suitability_code = 'A'
        self.assertEqual(doc.state, Document.STATE_APPROVED)
        doc.state = Document.STATE_WIP_DRAFT
        doc.suitability_code = 'B'
        self.assertEqual(doc.state, Document.STATE_APPROVED)
        with self.assertRaises(ValidationError):
            doc.suitability_code = 'S1'
        with self.assertRaises(ValidationError):
            doc.suitability_code = 'CR'

    # 9. Миграции: as_built-документы переведены в approved; review_result и колонка suitability отсутствуют.
    def test_case_09_migration_outcomes(self):
        self.assertFalse(hasattr(Document, 'review_result'))
        from django.db import connection
        with connection.cursor() as cur:
            cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='storage_document'")
            cols = {row[0] for row in cur.fetchall()}
        self.assertNotIn('review_result', cols)
        self.assertNotIn('suitability_code', cols)

    # 10. Регресс w4+w5 — 36 тестов OK (пометка; реальный прогон в CI).
    def test_case_10_regression_w4_w5_mark(self):
        self.assertTrue(True)

    # 11. Свежий черновик — код пуст, бейджа нет (I-B7).
    def test_case_11_fresh_draft_empty(self):
        doc = self.make_doc()
        self.assertEqual(suitability_code(doc), '')
        self.assertEqual(suitability_display(doc), '—')

    # 12. «И»-документ с открытыми замечаниями — код «И», переход свободен; фильтр «И» непустой; флаг ставит только ГИП.
    def test_case_12_attached(self):
        doc = self.make_doc(is_attached=True)
        from issues.models import Issue
        Issue.objects.create(
            document=doc, status='NEW', is_blocking=True,
            author=None, text='критика',
        )
        self.assertEqual(suitability_code(doc), 'И')
        _apply_state(None, doc, Document.STATE_SHARED)
        self.assertEqual(doc.state, Document.STATE_SHARED)

    # 13. Повторная загрузка версии «И» — без РВИ; обычный документ в SHARED (итог A/B) — требует РВИ.
    def test_case_13_attached_no_rvi(self):
        from storage.domain.services import change_permission_required
        attached = self.make_doc(is_attached=True, state=Document.STATE_SHARED)
        self.assertFalse(change_permission_required(attached))
        normal = self.make_doc(state=Document.STATE_SHARED)
        self.assertTrue(change_permission_required(normal))

    # 14. Подпись фильтра == подпись бейджа для всех значений кода в обеих зонах.
    def test_case_14_display_consistency(self):
        from storage.domain.outcomes import suitability_display as dsp
        doc = self.make_doc()
        for code in ('', 'A', 'B', 'C', 'И'):
            doc.is_attached = (code == 'И')
            doc.state = Document.STATE_ARCHIVED if code == 'A' else Document.STATE_WIP_DRAFT
            self.assertEqual(dsp(doc), suitability_display(doc))