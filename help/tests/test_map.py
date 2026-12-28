import re
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import Resolver404, resolve, reverse

from help import content


class HelpMapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username='help-map-user', password='pw-help-map-12345',
        )

    def setUp(self):
        self.client.force_login(self.user)
        content.load_articles(force=True)

    def _docs_slugs(self):
        directory = Path(settings.BASE_DIR) / 'docs' / 'help'
        slugs = []
        for path in sorted(directory.glob('*.md')):
            if path.name.lower() == 'coverage.md' or path.name.startswith('_'):
                continue
            meta, _body = content._split_front_matter(path.read_text(encoding='utf-8'))
            slug = str(meta.get('slug') or '').strip()
            if slug:
                slugs.append(slug)
        return slugs

    def test_map_page_opens_without_js(self):
        response = self.client.get(reverse('help:map'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'help/map.html')
        self.assertContains(response, 'data-role="help-map"')
        self.assertContains(response, 'Карта сайта справки')

    def test_map_contains_every_docs_help_article(self):
        response = self.client.get(reverse('help:map'))
        html = response.content.decode('utf-8')
        for slug in self._docs_slugs():
            self.assertIn(f'data-slug="{slug}"', html, f'нет статьи {slug} в карте')
            self.assertIn(reverse('help:article', args=[slug]), html)

    def test_map_links_resolve(self):
        response = self.client.get(reverse('help:map'))
        html = response.content.decode('utf-8')
        links = re.findall(r'href="([^"]+)"', html)
        internal = [
            link for link in links
            if link.startswith('/') and not link.startswith('/static/')
        ]
        self.assertTrue(internal)
        for link in internal:
            path = urlsplit(link).path
            try:
                resolve(path)
            except Resolver404:
                self.fail(f'битая ссылка карты (маршрут не найден): {link}')
            if path.startswith('/help/'):
                page = self.client.get(link)
                self.assertIn(page.status_code, (200, 302), f'недоступная статья карты: {link}')

    def test_toc_and_map_are_consistent(self):
        response = self.client.get(reverse('help:map'))
        html = response.content.decode('utf-8')
        map_slugs = re.findall(r'data-slug="([^"]+)"', html)
        articles = content.load_articles(force=True)
        toc_slugs = [
            article.slug
            for section in content.toc_tree(articles)
            for article in section.articles
        ]
        self.assertEqual(set(map_slugs), set(toc_slugs))
        self.assertEqual(set(map_slugs), set(self._docs_slugs()))

    def test_toc_contains_map_link(self):
        response = self.client.get(reverse('help:article', args=['start']))
        self.assertContains(response, reverse('help:map'))

    def test_article_pages_open(self):
        for slug in self._docs_slugs():
            response = self.client.get(reverse('help:article', args=[slug]))
            self.assertEqual(response.status_code, 200, f'статья {slug} не открылась')
