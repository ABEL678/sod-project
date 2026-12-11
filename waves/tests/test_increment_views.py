"""UI комплекта, контроля готовности и руководителя группы (Ф0.2, §5).

Проверяет сценарии спеки 4.0 §2.2 п. 5–6 на уровне HTTP:

- блок «Комплекты» в карточке цикла (кнопка — по правам, прогресс гейта);
- карточка комплекта: состав, чек-лист с кнопками **по правам**,
  «Замечания комплекта», отказ «Готов» при неполном гейте;
- страница «Шаблоны контроля готовности» (создание, правка, активация);
- блок «Руководители разделов» на вкладке «Участники проекта»;
- кнопки «Принять работу» / «Назначить исполнителя» и фильтр «задания
  моего раздела»;
- негативы: заказчик не видит внутренних экранов (403), чужая компания
  → 404, пункт гейта не закрывается чужой ролью.

Якоря шаблонов — ``data-role`` (литеральные CSS-ассерты запрещены
правилами проекта).
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from storage.domain.models import (
    DesignTask,
    ProjectMembership,
    SectionAssignment,
    UserProfile,
)

from waves.domain import dod, increments
from waves.domain.models import (
    DoDKind,
    DoDTemplate,
    Increment,
    IncrementStatusLog,
)
from waves.domain.services import start_cycle
from waves.tests.increment_base import IncrementTestBase

User = get_user_model()

TODAY = date(2026, 12, 15)


def _count_anchors(response, anchor):
    """Сколько раз якорь ``data-role="…"`` встречается в ответе."""
    return response.content.decode().count(f'data-role="{anchor}"')


class IncrementUiTestBase(IncrementTestBase):

    def _login(self, user):
        self.client.force_login(user)

    def _wave_url(self):
        return reverse('waves:wave_detail', args=[self.wave.pk])

    def _card_url(self, increment):
        return reverse('waves:increment_detail', args=[increment.pk])

    def _create_url(self):
        return reverse('waves:increment_create', args=[self.wave.pk])

    def _task(self, source=None, target=None, title='Шифровка листов',
              author=None):
        from storage.domain.services import create_task

        return create_task(
            author or self.gip,
            self.project,
            source or self.section_ar,
            target or self.section_kr,
            title=title,
            description='Описание',
        )


class WaveIncrementsBlockTests(IncrementUiTestBase):
    """Блок «Комплекты» в карточке цикла (спека §2.2 п. 5)."""

    def test_gip_sees_block_empty_state_and_create_button(self):
        self._login(self.gip)
        response = self.client.get(self._wave_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="wave-increments"')
        self.assertContains(response, 'data-role="wave-increments-empty"')
        self.assertContains(response, 'data-role="increment-create"')
        self.assertContains(response, 'data-role="increment-modal"')
        self.assertContains(response, 'data-role="dod-templates-link"')

    def test_list_shows_status_and_gate_progress(self):
        increment = self._increment()
        increments.set_dod_item(
            self.checker, self._item(increment, DoDKind.INTERNAL_CHECK),
        )
        self._login(self.gip)
        response = self.client.get(self._wave_url())
        self.assertContains(response, 'data-role="wave-increments-table"')
        self.assertContains(response, 'data-role="increment-progress"')
        self.assertContains(response, f'data-role="increment-link"')
        self.assertContains(response, 'ПД АР — предъявление №1')
        # Прогресс «1/8»: закрыт один пункт из восьми (шаблон + разделы).
        self.assertContains(response, '1/8')

    def test_developer_sees_block_without_create_button(self):
        self._login(self.dev)
        response = self.client.get(self._wave_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="wave-increments"')
        self.assertNotContains(response, 'data-role="increment-create"')

    def test_customer_has_no_access_to_wave_card(self):
        self._login(self.customer)
        response = self.client.get(self._wave_url())
        self.assertEqual(response.status_code, 403)


class IncrementCreateFormTests(IncrementUiTestBase):

    def test_form_fragment_lists_project_versions(self):
        self._login(self.gip)
        response = self.client.get(self._create_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="increment-form"')
        self.assertContains(response, 'data-role="increment-version-checkbox"')
        self.assertContains(response, 'data-role="increment-name"')
        self.assertContains(response, f'value="{self.version_ar.pk}"')

    def test_form_search_filters_versions(self):
        self._login(self.gip)
        response = self.client.get(self._create_url(), {'q': 'КР-01'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{self.version_kr.pk}"')
        self.assertNotContains(response, f'value="{self.version_ar.pk}"')

    def test_form_forbidden_to_developer_and_customer(self):
        for user in (self.dev, self.customer):
            self._login(user)
            response = self.client.get(self._create_url())
            self.assertEqual(response.status_code, 403, user.username)

    def test_post_creates_increment_and_redirects_to_card(self):
        self._login(self.gip)
        response = self.client.post(self._create_url(), {
            'name': '  ПД АР — предъявление №1  ',
            'version_ids': [
                str(self.version_ar.pk), str(self.version_kr.pk),
            ],
        })
        self.assertEqual(response.status_code, 302)
        increment = Increment.objects.get(project=self.project)
        self.assertTrue(response.url.endswith(self._card_url(increment)))
        self.assertEqual(increment.name, 'ПД АР — предъявление №1')
        self.assertEqual(increment.items.count(), 2)
        self.assertEqual(increment.dod_items.count(), 8)

    def test_htmx_post_answers_with_redirect_header(self):
        self._login(self.gip)
        response = self.client.post(
            self._create_url(),
            {'name': 'Комплект', 'version_ids': [str(self.version_ar.pk)]},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 204)
        increment = Increment.objects.get(project=self.project)
        self.assertIn(str(increment.pk), response['HX-Redirect'])

    def test_post_without_versions_returns_form_error(self):
        self._login(self.gip)
        response = self.client.post(self._create_url(), {'name': 'Пусто'})
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            'Добавьте в комплект хотя бы одну версию документа',
            status_code=400,
        )
        self.assertFalse(Increment.objects.exists())

    def test_post_forbidden_for_developer(self):
        self._login(self.dev)
        response = self.client.post(self._create_url(), {
            'name': 'Комплект', 'version_ids': [str(self.version_ar.pk)],
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Increment.objects.exists())


class IncrementCardTests(IncrementUiTestBase):
    """Карточка комплекта: состав, гейт, замечания, «Готов»."""

    def test_card_shows_composition_gate_and_issues_empty_state(self):
        increment = self._increment()
        self._login(self.gip)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="increment-card"')
        self.assertContains(response, 'data-role="increment-composition"')
        self.assertContains(response, 'data-role="increment-items"')
        self.assertContains(response, 'data-role="increment-item-add"')
        self.assertContains(response, 'data-role="increment-dod-items"')
        self.assertContains(response, 'data-role="increment-issues-empty"')
        self.assertContains(response, 'Открытых замечаний нет')
        self.assertContains(response, 'data-role="increment-ready"')
        self.assertContains(response, '0/8')

    def test_ready_button_shows_refusal_text(self):
        increment = self._increment()
        self._login(self.gip)
        response = self.client.get(self._card_url(increment))
        self.assertContains(response, 'data-role="increment-ready-blocked"')
        self.assertContains(response, 'Контроль готовности не закрыт: 7 пунктов')

    def test_customer_has_no_access_to_card(self):
        increment = self._increment()
        self._login(self.customer)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(response.status_code, 403)

    def test_foreign_company_gip_gets_404(self):
        increment = self._increment()
        self._login(self.outsider)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(response.status_code, 404)

    def test_developer_sees_no_close_buttons(self):
        increment = self._increment()
        self._login(self.dev)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(_count_anchors(response, 'increment-dod-button'), 0)
        self.assertEqual(_count_anchors(response, 'increment-dod-denied'), 8)
        self.assertNotContains(response, 'data-role="increment-ready"')
        self.assertNotContains(response, 'data-role="increment-item-add"')

    def test_checker_closes_only_his_kind_of_items(self):
        increment = self._increment()
        self._login(self.checker)
        response = self.client.get(self._card_url(increment))
        # Проверяющий закрывает completeness, xml_check, custom,
        # internal_check; нормоконтроль, подпись ГИПа и готовность
        # разделов — чужие роли.
        self.assertEqual(_count_anchors(response, 'increment-dod-button'), 4)
        self.assertEqual(_count_anchors(response, 'increment-dod-denied'), 4)

    def test_normocontrol_closes_only_normocontrol_and_shared_kinds(self):
        increment = self._increment()
        self._login(self.normocontrol)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(_count_anchors(response, 'increment-dod-button'), 4)

    def test_gip_closes_gip_sign_and_section_readiness(self):
        increment = self._increment()
        self._login(self.gip)
        response = self.client.get(self._card_url(increment))
        # ГИП: подпись ГИПа, комплектность, XML, особый пункт и обе
        # готовности разделов; нормоконтроль и внутренняя проверка — нет.
        self.assertEqual(_count_anchors(response, 'increment-dod-button'), 6)
        self.assertEqual(_count_anchors(response, 'increment-dod-denied'), 2)

    def test_section_leader_closes_only_own_section_readiness(self):
        increment = self._increment()
        self._login(self.leader_ar)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(_count_anchors(response, 'increment-dod-button'), 1)
        self.assertEqual(_count_anchors(response, 'increment-dod-denied'), 7)

    def test_close_item_by_wrong_role_is_refused(self):
        increment = self._increment()
        item = self._item(increment, DoDKind.NORMOCONTROL)
        self._login(self.dev)
        self.client.post(
            reverse('waves:increment_dod_item', args=[increment.pk, item.pk]),
            {'comment': 'пробую'},
        )
        item.refresh_from_db()
        self.assertFalse(item.is_done)

    def test_close_item_by_right_role_writes_done_by(self):
        increment = self._increment()
        item = self._item(increment, DoDKind.NORMOCONTROL)
        self._login(self.normocontrol)
        self.client.post(
            reverse('waves:increment_dod_item', args=[increment.pk, item.pk]),
            {'comment': 'нормоконтроль пройден'},
        )
        item.refresh_from_db()
        self.assertTrue(item.is_done)
        self.assertEqual(item.done_by_id, self.normocontrol.pk)
        self.assertEqual(item.comment, 'нормоконтроль пройден')

    def test_section_leader_of_other_section_cannot_close(self):
        increment = self._increment()
        item = self._item(
            increment, DoDKind.SECTION_READINESS, self.section_kr,
        )
        self._login(self.leader_ar)
        self.client.post(
            reverse('waves:increment_dod_item', args=[increment.pk, item.pk]),
        )
        item.refresh_from_db()
        self.assertFalse(item.is_done)

    def test_ready_refused_while_gate_incomplete(self):
        increment = self._increment()
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:increment_ready', args=[increment.pk]),
            follow=True,
        )
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.DRAFT)
        self.assertFalse(IncrementStatusLog.objects.exists())
        self.assertContains(response, 'Контроль готовности не закрыт: 7 пунктов')

    def test_ready_success_after_full_gate(self):
        increment = self._increment()
        self._close_required(increment)
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:increment_ready', args=[increment.pk]),
            follow=True,
        )
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.READY)
        self.assertEqual(IncrementStatusLog.objects.count(), 1)
        self.assertContains(response, 'data-role="increment-ready-done"')
        self.assertNotContains(response, 'data-role="increment-dod-button"')
        self.assertContains(
            response, 'data-role="increment-composition-frozen"',
        )

    def test_composition_is_frozen_after_ready(self):
        increment = self._increment()
        self._close_required(increment)
        self._login(self.gip)
        self.client.post(reverse('waves:increment_ready', args=[increment.pk]))
        # Новая версия того же документа появляется в проекте, но в
        # состав комплекта не попадает: ссылка, а не копия.
        self._version(self.doc_ar, 3)
        increment.refresh_from_db()
        self.assertEqual(increment.items.count(), 2)
        response = self.client.post(
            reverse('waves:increment_item_add', args=[increment.pk]),
            {'version_id': str(self.version_ar2.pk)},
            follow=True,
        )
        self.assertContains(
            response, 'Изменять состав можно только у комплекта в статусе',
        )
        self.assertEqual(increment.items.count(), 2)

    def test_draft_composition_can_be_changed(self):
        increment = self._increment()
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:increment_item_add', args=[increment.pk]),
            {'version_id': str(self.version_ar2.pk)},
            follow=True,
        )
        self.assertEqual(increment.items.count(), 3)
        item = increment.items.get(document_version=self.version_ar2)
        self.client.post(
            reverse(
                'waves:increment_item_remove',
                args=[increment.pk, item.pk],
            ),
            follow=True,
        )
        self.assertEqual(increment.items.count(), 2)

    def test_issues_block_lists_open_document_issues(self):
        from issues.models import Issue

        increment = self._increment()
        Issue.objects.create(
            document=self.doc_ar,
            version=self.version_ar,
            description='Не тот штамп',
            author=self.checker,
        )
        self._login(self.gip)
        response = self.client.get(self._card_url(increment))
        self.assertContains(response, 'data-role="increment-issues"')
        self.assertContains(response, 'Не тот штамп')

    def test_issues_of_documents_outside_composition_not_shown(self):
        from issues.models import Issue

        increment = self._increment(versions=[self.version_ar])
        Issue.objects.create(
            document=self.doc_kr,
            version=self.version_kr,
            description='Замечание вне состава',
            author=self.checker,
        )
        self._login(self.gip)
        response = self.client.get(self._card_url(increment))
        self.assertNotContains(response, 'Замечание вне состава')

    def test_delete_draft_and_refusal_after_ready(self):
        increment = self._increment()
        self._login(self.gip)
        url = reverse('waves:increment_delete', args=[increment.pk])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Increment.objects.exists())

        second = self._increment('Второй комплект')
        self._close_required(second)
        self.client.post(
            reverse('waves:increment_ready', args=[second.pk]),
        )
        response = self.client.post(url.replace(
            str(increment.pk), str(second.pk),
        ), follow=True)
        self.assertTrue(Increment.objects.filter(pk=second.pk).exists())
        self.assertContains(
            response, 'Удалить можно только комплект в статусе «Черновик»',
        )


class DoDTemplatePageTests(IncrementUiTestBase):

    def _list_url(self):
        return reverse('waves:dod_template_list')

    def test_gip_sees_templates_page_with_items(self):
        self._login(self.gip)
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="dod-templates-page"')
        self.assertContains(response, 'data-role="dod-templates-list"')
        self.assertContains(response, 'Шаблон испытаний')
        self.assertContains(response, 'data-role="dod-template-active"')
        self.assertContains(response, 'data-role="dod-template-item"')
        self.assertContains(response, 'data-role="dod-template-edit"')
        self.assertContains(response, 'data-role="dod-template-create"')

    def test_page_forbidden_to_developer_and_customer(self):
        for user in (self.dev, self.customer, self.checker):
            self._login(user)
            response = self.client.get(self._list_url())
            self.assertEqual(response.status_code, 403, user.username)

    def test_create_template_from_form(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {
                'name': 'Новый шаблон ПД',
                'scope': 'pd',
                'label_1': 'Нормоконтроль',
                'kind_1': DoDKind.NORMOCONTROL,
                'is_required_1': 'on',
                'label_2': 'XML-проверка',
                'kind_2': DoDKind.XML_CHECK,
            },
        )
        self.assertEqual(response.status_code, 302)
        template = DoDTemplate.objects.get(name='Новый шаблон ПД')
        self.assertFalse(template.is_active)
        self.assertEqual(template.items.count(), 2)
        required = template.items.get(kind=DoDKind.NORMOCONTROL)
        self.assertTrue(required.is_required)
        optional = template.items.get(kind=DoDKind.XML_CHECK)
        self.assertFalse(optional.is_required)

    def test_create_without_items_returns_form_error(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {'name': 'Пустой шаблон', 'scope': 'pd'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response, 'Шаблон должен содержать хотя бы один пункт',
            status_code=400,
        )
        self.assertFalse(DoDTemplate.objects.filter(name='Пустой шаблон').exists())

    def test_activate_and_deactivate_template(self):
        other = dod.create_dod_template(
            self.gip, 'Второй шаблон',
            items=[{'label': 'Пункт', 'kind': DoDKind.CUSTOM}],
        )
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_activate', args=[other.pk]),
        )
        self.assertEqual(response.status_code, 302)
        other.refresh_from_db()
        self.template.refresh_from_db()
        self.assertTrue(other.is_active)
        self.assertFalse(self.template.is_active)

        self.client.post(
            reverse('waves:dod_template_deactivate', args=[other.pk]),
        )
        other.refresh_from_db()
        self.assertFalse(other.is_active)
        self.assertIsNone(dod.get_active_template())

    def test_edit_template_changes_items(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:dod_template_edit', args=[self.template.pk]),
            {
                'name': 'Шаблон испытаний v2',
                'scope': 'pd',
                'label_1': 'Нормоконтроль',
                'kind_1': DoDKind.NORMOCONTROL,
                'is_required_1': 'on',
                'label_2': 'Особый пункт',
                'kind_2': DoDKind.CUSTOM,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.template.refresh_from_db()
        self.assertEqual(self.template.name, 'Шаблон испытаний v2')
        self.assertEqual(self.template.items.count(), 2)

    def test_template_edit_does_not_touch_existing_increment(self):
        increment = self._increment()
        before = increment.dod_items.count()
        self._login(self.gip)
        self.client.post(
            reverse('waves:dod_template_edit', args=[self.template.pk]),
            {
                'name': self.template.name,
                'scope': 'pd',
                'label_1': 'Единственный пункт',
                'kind_1': DoDKind.CUSTOM,
                'is_required_1': 'on',
            },
        )
        increment.refresh_from_db()
        self.assertEqual(increment.dod_items.count(), before)
        self.assertFalse(
            increment.dod_items.filter(label='Единственный пункт').exists(),
        )

    def test_create_forbidden_to_developer(self):
        self._login(self.dev)
        response = self.client.post(
            reverse('waves:dod_template_create'),
            {'name': 'Хак', 'scope': 'pd', 'label_1': 'Пункт',
             'kind_1': DoDKind.CUSTOM, 'is_required_1': 'on'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(DoDTemplate.objects.filter(name='Хак').exists())


class SectionLeadersBlockTests(IncrementUiTestBase):

    def _participants_url(self):
        return reverse(
            'storage:project_detail', args=[self.project.pk],
        ) + '?tab=participants'

    def test_gip_sees_leaders_table(self):
        self._login(self.gip)
        response = self.client.get(self._participants_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="section-leaders-toolbar"')
        self.assertContains(response, 'data-role="section-leaders-table"')
        self.assertContains(response, 'data-role="section-leader-row"')
        self.assertContains(response, 'data-role="section-leader-assign"')
        self.assertContains(response, 'data-role="section-leader-gap-checkbox"')

    def test_empty_state_when_nobody_assigned(self):
        from waves.domain.services import remove_section_leader

        remove_section_leader(self.gip, self.project, self.section_ar)
        remove_section_leader(self.gip, self.project, self.section_kr)
        self._login(self.gip)
        response = self.client.get(self._participants_url())
        self.assertContains(response, 'data-role="section-leaders-empty"')
        self.assertContains(response, 'Руководители разделов не назначены')

    def test_assign_and_remove_leader_through_ui(self):
        from waves.domain.services import remove_section_leader

        remove_section_leader(self.gip, self.project, self.section_kr)
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {'section': str(self.section_kr.pk), 'user': str(self.leader_kr.pk)},
        )
        self.assertEqual(response.status_code, 302)
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_kr,
        )
        self.assertEqual(assignment.user_id, self.leader_kr.pk)
        self.assertFalse(assignment.is_gap)

        self.client.post(reverse(
            'waves:section_leader_remove',
            args=[self.project.pk, self.section_kr.pk],
        ))
        self.assertFalse(
            SectionAssignment.objects.filter(
                project=self.project, section=self.section_kr,
            ).exists(),
        )

    def test_gap_signature_only_for_ar_section(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {
                'section': str(self.section_kr.pk),
                'user': str(self.leader_kr.pk),
                'is_gap': '1',
            },
            follow=True,
        )
        self.assertContains(
            response, 'Подпись ГАП допустима только для раздела АР',
        )
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_kr,
        )
        self.assertFalse(assignment.is_gap)

        self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {
                'section': str(self.section_ar.pk),
                'user': str(self.leader_ar.pk),
                'is_gap': '1',
            },
        )
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_ar,
        )
        self.assertTrue(assignment.is_gap)

    def test_outsider_must_be_project_member(self):
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {
                'section': str(self.section_ar.pk),
                'user': str(self.outsider.pk),
            },
            follow=True,
        )
        self.assertContains(
            response, 'Руководитель группы должен быть участником проекта',
        )

    def test_block_hidden_and_post_forbidden_for_others(self):
        self._login(self.dev)
        response = self.client.get(self._participants_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="section-leaders-toolbar"')
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {'section': str(self.section_ar.pk), 'user': str(self.dev.pk)},
        )
        self.assertEqual(response.status_code, 403)
        assignment = SectionAssignment.objects.get(
            project=self.project, section=self.section_ar,
        )
        self.assertEqual(assignment.user_id, self.leader_ar.pk)

    def test_customer_post_forbidden(self):
        self._login(self.customer)
        response = self.client.post(
            reverse('waves:section_leader_assign', args=[self.project.pk]),
            {'section': str(self.section_ar.pk), 'user': str(self.customer.pk)},
        )
        self.assertEqual(response.status_code, 403)


class TaskSectionWorkUiTests(IncrementUiTestBase):
    """Кнопки «Принять работу»/«Назначить исполнителя» и фильтр заданий."""

    def _task_url(self, task):
        return reverse('storage:task_detail', args=[self.project.pk, task.pk])

    def _task_to_ar(self, **kwargs):
        """Задание, у которого раздел-цель — АР (принимает leader_ar)."""
        task = self._task(source=self.section_kr, target=self.section_ar,
                          **kwargs)
        task.status = DesignTask.Status.COMPLETED
        task.save(update_fields=['status'])
        return task

    def test_leader_sees_accept_button_for_own_target_section(self):
        task = self._task_to_ar()
        self._login(self.leader_ar)
        response = self.client.get(self._task_url(task))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="task-section-work"')
        self.assertContains(response, 'data-role="task-accept-button"')
        self.assertContains(response, 'data-role="task-my-sections"')

    def test_leader_of_other_section_has_no_accept_button(self):
        task = self._task_to_ar()
        self._login(self.leader_kr)
        response = self.client.get(self._task_url(task))
        self.assertNotContains(response, 'data-role="task-accept-button"')

    def test_developer_has_no_section_work_block(self):
        task = self._task_to_ar()
        self._login(self.dev)
        response = self.client.get(self._task_url(task))
        self.assertNotContains(response, 'data-role="task-section-work"')

    def test_accept_button_hidden_for_open_task(self):
        task = self._task(source=self.section_kr, target=self.section_ar)
        self._login(self.leader_ar)
        response = self.client.get(self._task_url(task))
        self.assertNotContains(response, 'data-role="task-accept-button"')

    def test_accept_work_by_target_section_leader(self):
        task = self._task_to_ar()
        self._login(self.leader_ar)
        response = self.client.post(
            reverse(
                'waves:task_accept', args=[self.project.pk, task.pk],
            ),
            follow=True,
        )
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.ACCEPTED)
        self.assertEqual(task.closed_by_id, self.leader_ar.pk)
        self.assertContains(response, 'принята')

    def test_accept_work_refused_for_other_section_leader(self):
        task = self._task_to_ar()
        self._login(self.leader_kr)
        response = self.client.post(
            reverse(
                'waves:task_accept', args=[self.project.pk, task.pk],
            ),
            follow=True,
        )
        task.refresh_from_db()
        self.assertEqual(task.status, DesignTask.Status.COMPLETED)
        self.assertContains(
            response,
            'Принимать работу раздела может его руководитель группы',
        )

    def test_assignee_assigned_by_source_section_leader(self):
        task = self._task(source=self.section_ar, target=self.section_kr)
        self._login(self.leader_ar)
        response = self.client.post(
            reverse(
                'waves:task_assignee', args=[self.project.pk, task.pk],
            ),
            {'assignee': str(self.dev.pk)},
            follow=True,
        )
        task.refresh_from_db()
        self.assertEqual(task.assignee_id, self.dev.pk)
        self.assertContains(response, 'Исполнитель задания')

    def test_assignee_refused_without_rights(self):
        task = self._task(source=self.section_ar, target=self.section_kr)
        self._login(self.dev)
        response = self.client.post(
            reverse(
                'waves:task_assignee', args=[self.project.pk, task.pk],
            ),
            {'assignee': str(self.dev.pk)},
            follow=True,
        )
        task.refresh_from_db()
        self.assertIsNone(task.assignee_id)
        self.assertContains(
            response,
            'Назначать исполнителя может руководитель группы',
        )

    def test_assignee_locked_on_accepted_task(self):
        task = self._task(source=self.section_ar, target=self.section_kr)
        task.status = DesignTask.Status.ACCEPTED
        task.save(update_fields=['status'])
        self._login(self.leader_ar)
        response = self.client.post(
            reverse(
                'waves:task_assignee', args=[self.project.pk, task.pk],
            ),
            {'assignee': str(self.dev.pk)},
            follow=True,
        )
        task.refresh_from_db()
        self.assertIsNone(task.assignee_id)
        self.assertContains(
            response, 'У принятого или отменённого задания исполнитель',
        )

    def test_my_section_filter_visible_to_leader_only(self):
        tasks_url = reverse(
            'storage:project_detail', args=[self.project.pk],
        ) + '?tab=tasks'
        self._login(self.leader_ar)
        response = self.client.get(tasks_url)
        self.assertContains(response, 'data-role="task-mine-filter"')

        self._login(self.dev)
        response = self.client.get(tasks_url)
        self.assertNotContains(response, 'data-role="task-mine-filter"')

    def test_my_section_filter_narrows_task_list(self):
        own = self._task(source=self.section_ar, target=self.section_kr,
                         title='Работа моего раздела')
        foreign = self._task(
            source=self.section_kr, target=self.section_kr,
            title='Работа чужого раздела', author=self.gip,
        )
        tasks_url = reverse(
            'storage:project_detail', args=[self.project.pk],
        ) + '?tab=tasks&mine=1'
        self._login(self.leader_ar)
        response = self.client.get(tasks_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own.title)
        self.assertNotContains(response, foreign.title)


class IncrementAdminTests(IncrementUiTestBase):
    """Админка новых моделей: чтение есть, опасные правки закрыты."""

    def test_increment_changelist_opens_and_add_is_closed(self):
        increment = self._increment()
        self._login(self.admin)
        response = self.client.get(reverse('admin:waves_increment_changelist'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, increment.name)
        add_url = reverse('admin:waves_increment_add')
        response = self.client.get(add_url)
        self.assertEqual(response.status_code, 403)

    def test_increment_status_is_read_only_in_admin(self):
        increment = self._increment()
        self._login(self.admin)
        response = self.client.get(
            reverse('admin:waves_increment_change', args=[increment.pk]),
        )
        self.assertEqual(response.status_code, 200)
        # Поле статуса — только чтение: значения «Готов» нет в форме.
        self.assertNotContains(response, 'name="status"')

    def test_increment_delete_closed_in_admin(self):
        increment = self._increment()
        self._login(self.admin)
        response = self.client.get(
            reverse('admin:waves_increment_delete', args=[increment.pk]),
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Increment.objects.filter(pk=increment.pk).exists())

    def test_gate_item_cannot_be_changed_in_admin(self):
        increment = self._increment()
        item = increment.dod_items.first()
        self._login(self.admin)
        # Форма открывается только на чтение (view-permission), POST — 403.
        response = self.client.get(
            reverse('admin:waves_doditem_change', args=[item.pk]),
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse('admin:waves_doditem_change', args=[item.pk]),
            {'is_done': 'on'},
        )
        self.assertEqual(response.status_code, 403)
        item.refresh_from_db()
        self.assertFalse(item.is_done)

    def test_template_admin_add_closed_and_active_read_only(self):
        self._login(self.admin)
        self.assertEqual(
            self.client.get(reverse('admin:waves_dodtemplate_add')).status_code,
            403,
        )
        response = self.client.get(
            reverse('admin:waves_dodtemplate_change', args=[self.template.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="is_active"')

    def test_increment_status_log_is_append_only(self):
        increment = self._increment()
        self._close_required(increment)
        self._login(self.gip)
        self.client.post(
            reverse('waves:increment_ready', args=[increment.pk]),
        )
        log = IncrementStatusLog.objects.get(increment=increment)
        self._login(self.admin)
        # Чтение журнала есть, правка и удаление закрыты.
        response = self.client.get(
            reverse('admin:waves_incrementstatuslog_change', args=[log.pk]),
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse('admin:waves_incrementstatuslog_change', args=[log.pk]),
            {'comment': 'подмена'},
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.get(
            reverse('admin:waves_incrementstatuslog_delete', args=[log.pk]),
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(IncrementStatusLog.objects.count(), 1)


class SectionLeadersAssignmentServiceUiTests(IncrementUiTestBase):
    """Роль руководителя группы связывает назначение и права в UI."""

    def test_leader_without_profile_role_gets_no_buttons(self):
        # Роль профиля снята — назначение без роли прав не даёт.
        UserProfile.objects.filter(user=self.leader_ar).update(
            role='developer',
        )
        increment = self._increment()
        self._login(self.leader_ar)
        response = self.client.get(
            reverse('waves:increment_detail', args=[increment.pk]),
        )
        self.assertEqual(_count_anchors(response, 'increment-dod-button'), 0)

    def test_project_member_without_assignment_cannot_accept(self):
        task = self._task(source=self.section_kr, target=self.section_ar)
        task.status = DesignTask.Status.COMPLETED
        task.save(update_fields=['status'])
        SectionAssignment.objects.filter(
            project=self.project, section=self.section_ar,
        ).delete()
        self._login(self.leader_ar)
        response = self.client.get(
            reverse('storage:task_detail', args=[self.project.pk, task.pk]),
        )
        self.assertNotContains(response, 'data-role="task-accept-button"')


class IncrementCardQueryBudgetTests(IncrementUiTestBase):
    """Счётчики блока «Комплекты» не дают N+1 на карточке цикла."""

    def test_wave_card_query_count_stable_with_extra_increments(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        increment = self._increment()
        for extra in range(2):
            increments.create_increment(
                self.gip, self.project, self.wave,
                f'Комплект {extra + 2}',
                [self.version_kr.pk],
            )
        self._login(self.gip)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self._wave_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Комплект 3', count=1)
        self.assertLess(len(queries), 60)
        self.assertEqual(increment.items.count(), 2)


class WaveCardStatusAfterStartTests(IncrementUiTestBase):
    """В цикле «В работе» комплекты собираются, в «Завершён» — нет."""

    def test_create_button_hidden_in_closed_cycle(self):
        from waves.domain.services import (
            close_cycle,
            move_cycle_to_review,
        )

        start_cycle(self.gip, self.wave)
        move_cycle_to_review(self.gip, self.wave)
        close_cycle(self.gip, self.wave, comment='')
        self._login(self.gip)
        response = self.client.get(self._wave_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="increment-create"')
