"""Админка моделей комплекта и контроля готовности (Ф0.2, спека §2.2).

Чтение открыто, опасные правки закрыты: статус комплекта, состав, пункты
гейта и журнал статусов меняются только сервисами. Тесты держат границу
«админ не подменяет гейт и не правит историю».
"""

from django.urls import reverse

from waves.domain.models import Increment, IncrementStatusLog
from waves.tests.increment_ui_base import IncrementUiTestBase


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
