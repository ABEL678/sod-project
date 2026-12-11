"""Общая база UI-тестов комплекта (пакет Ф0.2).

Не тестовый модуль: имя не начинается с ``test``, поэтому сборщиком
Django не подхватывается — это общая база для ``test_increment_views``,
``test_dod_template_views``, ``test_section_leaders_views`` и
``test_increment_admin``.
"""

from django.urls import reverse

from waves.tests.increment_base import IncrementTestBase


def count_anchors(response, anchor):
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
