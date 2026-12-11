"""UI комплекта: карточка цикла, сборка и карточка комплекта (Ф0.2, §5).

Проверяет сценарии спеки 4.0 §2.2 п. 5–6 на уровне HTTP:

- блок «Комплекты» в карточке цикла (кнопка — по правам, прогресс гейта);
- форма сборки комплекта из версий документов проекта;
- карточка комплекта: состав, чек-лист с кнопками **по правам**,
  «Замечания комплекта», отказ «Готов» при неполном гейте;
- стражи N+1: число запросов на карточку цикла и на карточку комплекта
  не зависит от числа комплектов и пунктов гейта;
- негативы: заказчик не видит внутренних экранов (403), чужая компания
  → 404, пункт гейта не закрывается чужой ролью.

Страница шаблонов контроля готовности — ``test_dod_template_views``,
руководители разделов и приёмка работ — ``test_section_leaders_views``,
админка — ``test_increment_admin``.

Якоря шаблонов — ``data-role`` (литеральные CSS-ассерты запрещены
правилами проекта).
"""

from django.urls import reverse

from waves.domain import increments
from waves.domain.models import DoDItem, DoDKind, Increment, IncrementStatusLog
from waves.tests.increment_ui_base import IncrementUiTestBase, count_anchors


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
        self.assertEqual(count_anchors(response, 'increment-dod-button'), 0)
        self.assertEqual(count_anchors(response, 'increment-dod-denied'), 8)
        self.assertNotContains(response, 'data-role="increment-ready"')
        self.assertNotContains(response, 'data-role="increment-item-add"')

    def test_checker_closes_only_his_kind_of_items(self):
        increment = self._increment()
        self._login(self.checker)
        response = self.client.get(self._card_url(increment))
        # Проверяющий закрывает completeness, xml_check, custom,
        # internal_check; нормоконтроль, подпись ГИПа и готовность
        # разделов — чужие роли.
        self.assertEqual(count_anchors(response, 'increment-dod-button'), 4)
        self.assertEqual(count_anchors(response, 'increment-dod-denied'), 4)

    def test_normocontrol_closes_only_normocontrol_and_shared_kinds(self):
        increment = self._increment()
        self._login(self.normocontrol)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(count_anchors(response, 'increment-dod-button'), 4)

    def test_gip_closes_gip_sign_and_section_readiness(self):
        increment = self._increment()
        self._login(self.gip)
        response = self.client.get(self._card_url(increment))
        # ГИП: подпись ГИПа, комплектность, XML, особый пункт и обе
        # готовности разделов; нормоконтроль и внутренняя проверка — нет.
        self.assertEqual(count_anchors(response, 'increment-dod-button'), 6)
        self.assertEqual(count_anchors(response, 'increment-dod-denied'), 2)

    def test_section_leader_closes_only_own_section_readiness(self):
        increment = self._increment()
        self._login(self.leader_ar)
        response = self.client.get(self._card_url(increment))
        self.assertEqual(count_anchors(response, 'increment-dod-button'), 1)
        self.assertEqual(count_anchors(response, 'increment-dod-denied'), 7)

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

    def test_gate_item_comment_field_is_rendered(self):
        """Поле комментария пункта гейта есть в форме (спека §5).

        Сценарий проверяющего «комментарий по желанию» должен быть
        достижим через интерфейс, а не только прямым POST.
        """
        increment = self._increment()
        self._login(self.normocontrol)
        response = self.client.get(self._card_url(increment))
        self.assertContains(response, 'data-role="increment-dod-comment"')
        item = self._item(increment, DoDKind.NORMOCONTROL)
        self.client.post(
            reverse('waves:increment_dod_item', args=[increment.pk, item.pk]),
            {'comment': 'замечание из формы'},
        )
        item.refresh_from_db()
        self.assertEqual(item.comment, 'замечание из формы')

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


class IncrementCardQueryBudgetTests(IncrementUiTestBase):
    """Стражи N+1: число запросов не растёт с числом строк на странице.

    Оба теста сравнивают два замера между собой, а не с константой:
    «меньше 60 запросов» пропускало бы N+1, пока он не перевалит порог.
    """

    def _query_count(self, url):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return len(queries)

    def test_wave_card_query_count_stable_with_extra_increments(self):
        self._increment()
        self._login(self.gip)
        one = self._query_count(self._wave_url())

        for extra in range(2):
            increments.create_increment(
                self.gip, self.project, self.wave,
                f'Комплект {extra + 2}',
                [self.version_kr.pk],
            )
        many = self._query_count(self._wave_url())
        self.assertEqual(many, one)

    def test_card_query_count_stable_with_extra_gate_items(self):
        increment = self._increment()
        self._login(self.gip)
        base = self._query_count(self._card_url(increment))

        # Права пунктов считаются один раз на карточку: рост числа
        # пунктов гейта не должен добавлять запросы.
        for extra in range(6):
            DoDItem.objects.create(
                increment=increment,
                label=f'Дополнительный пункт {extra + 1}',
                kind=DoDKind.COMPLETENESS,
                order=100 + extra,
            )
        more = self._query_count(self._card_url(increment))
        self.assertEqual(more, base)


class CycleRemovalWithIncrementTests(IncrementUiTestBase):
    """Цикл с комплектом не снимается с планирования без внятного refusal.

    ``Increment.wave`` — ``PROTECT``: физическое удаление цикла с
    комплектом невозможно. Ответ должен быть сообщением, а не 500.
    """

    def test_remove_cycle_with_increment_returns_message(self):
        from waves.domain.models import Wave

        increment = self._increment()
        self._login(self.gip)
        response = self.client.post(
            reverse('waves:wave_status', args=[self.wave.pk]),
            {'action': 'remove'},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, 'в нём есть предъявляемые комплекты',
        )
        self.assertTrue(Wave.objects.filter(pk=self.wave.pk).exists())
        self.assertTrue(Increment.objects.filter(pk=increment.pk).exists())

    def test_remove_empty_cycle_still_deletes(self):
        from waves.domain.models import Wave

        self._login(self.gip)
        response = self.client.post(
            reverse('waves:wave_status', args=[self.wave.pk]),
            {'action': 'remove'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Wave.objects.filter(pk=self.wave.pk).exists())


class WaveCardStatusAfterStartTests(IncrementUiTestBase):
    """В цикле «В работе» комплекты собираются, в «Завершён» — нет."""

    def test_create_button_hidden_in_closed_cycle(self):
        from waves.domain.services import (
            close_cycle,
            move_cycle_to_review,
            start_cycle,
        )

        start_cycle(self.gip, self.wave)
        move_cycle_to_review(self.gip, self.wave)
        close_cycle(self.gip, self.wave, comment='')
        self._login(self.gip)
        response = self.client.get(self._wave_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-role="increment-create"')
