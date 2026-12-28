"""Загрузчик статей справки «Помощь» из docs/help/*.md.

Формат файла: YAML-шапка между строками `---`, затем Markdown-тело.
Обязательные поля шапки: slug, title. Остальные: section, order, keywords, updated.
Кэш в процессе; сигнатура кэша — (количество файлов, сумма mtime_ns).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from django.conf import settings
from django.urls import NoReverseMatch, reverse
from markdown_it import MarkdownIt
from mdit_py_plugins.anchors import anchors_plugin

logger = logging.getLogger(__name__)

DEFAULT_SLUG = 'start'
DEFAULT_SECTION = 'Прочее'
DEFAULT_ORDER = 999

_FRONT_MATTER_RE = re.compile(r'\A---\s*\n(.*?)\n---\s*\n?', re.DOTALL)

# html=False: сырой HTML в статьях экранируется.
_md = (
    MarkdownIt('commonmark', options_update={'html': False})
    .use(anchors_plugin, min_level=1, max_level=6, permalink=False)
)


@dataclass(frozen=True)
class Article:
    slug: str
    title: str
    section: str
    order: int
    keywords: list[str]
    updated: str
    html: str
    plain_text: str
    headings: list[tuple[str, str]] = field(default_factory=list)
    summary: str = ''
    map_group: str = ''
    product_url: str = ''
    access: str = ''
    points: list[str] = field(default_factory=list)
    # Расшифровка для карты сайта: область продукта (fallback — section).
    @property
    def group(self) -> str:
        return self.map_group or self.section


@dataclass(frozen=True)
class Section:
    name: str
    articles: list[Article]


_cache_signature: tuple[int, int] | None = None
_cache_articles: dict[str, Article] = {}


def _split_front_matter(text: str) -> tuple[dict, str]:
    match = _FRONT_MATTER_RE.match(text)
    if not match:
        raise ValueError('нет YAML-шапки между строками ---')
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        raise ValueError('шапка должна быть YAML-словарём')
    return meta, text[match.end():]


def _plain_text(tokens) -> str:
    parts: list[str] = []
    for token in tokens:
        if token.type in ('inline', 'code_block', 'fence') and token.content:
            parts.append(token.content.strip())
    return '\n'.join(part for part in parts if part)


def _summary(tokens, fallback: str) -> str:
    """Первая строка описания: YAML summary или первый абзац Markdown."""
    for index, token in enumerate(tokens):
        if token.type != 'inline' or token.content.strip().startswith('#'):
            continue
        prev = tokens[index - 1] if index > 0 else None
        if prev is not None and prev.type == 'paragraph_open':
            text = re.sub(r'<[^>]+>', '', token.content).strip()
            if text:
                return text if len(text) <= 160 else text[:157].rstrip() + '…'
    return fallback


_HELP_URL_RE = re.compile(
    r"\{%\s*url\s+'help:article'\s+'([A-Za-z0-9_-]+)'\s*%\}"
)
_HELP_MAP_URL_RE = re.compile(r"\{%\s*url\s+'help:map'\s*%\}")


def _resolve_help_urls(text: str) -> str:
    """Позволяет статьям ссылаться через {% url 'help:...' %}."""
    def article_url(match: re.Match) -> str:
        slug = match.group(1)
        try:
            return reverse('help:article', args=[slug])
        except NoReverseMatch:
            return f'/help/{slug}/'

    text = _HELP_URL_RE.sub(article_url, text)
    try:
        map_url = reverse('help:map')
    except NoReverseMatch:
        map_url = '/help/map/'
    return _HELP_MAP_URL_RE.sub(map_url, text)


def _headings(tokens) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for index, token in enumerate(tokens):
        if token.type != 'heading_open':
            continue
        anchor = token.attrGet('id') or ''
        inline = tokens[index + 1] if index + 1 < len(tokens) else None
        text = inline.content if inline is not None and inline.type == 'inline' else ''
        if anchor:
            result.append((anchor, text))
    return result


def _parse_file(path: Path) -> Article | None:
    try:
        meta, body = _split_front_matter(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        logger.warning('help: файл %s пропущен: %s', path.name, exc)
        return None

    slug = str(meta.get('slug') or '').strip()
    title = str(meta.get('title') or '').strip()
    if not slug or not title:
        logger.warning('help: файл %s пропущен: нет slug или title', path.name)
        return None

    try:
        order = int(meta.get('order', DEFAULT_ORDER))
    except (TypeError, ValueError):
        order = DEFAULT_ORDER

    keywords = meta.get('keywords') or []
    if not isinstance(keywords, list):
        keywords = [keywords]

    points = meta.get('points') or []
    if not isinstance(points, list):
        points = [points]
    body = _resolve_help_urls(body)
    tokens = _md.parse(body)
    section = str(meta.get('section') or DEFAULT_SECTION).strip()
    return Article(
        slug=slug,
        title=title,
        section=section,
        order=order,
        keywords=[str(item) for item in keywords],
        updated=str(meta.get('updated') or ''),
        html=_md.renderer.render(tokens, _md.options, {}),
        plain_text=_plain_text(tokens),
        headings=_headings(tokens),
        summary=str(meta.get('summary') or '').strip() or _summary(tokens, title),
        map_group=str(meta.get('map_group') or section).strip(),
        product_url=str(meta.get('product_url') or '').strip(),
        access=str(meta.get('access') or '').strip(),
        points=[str(item) for item in points if str(item).strip()],
    )


def _signature(files: list[Path]) -> tuple[int, int]:
    return len(files), sum(path.stat().st_mtime_ns for path in files)


def load_articles(force: bool = False) -> dict[str, Article]:
    """Возвращает статьи по slug. Ошибки файлов не валят страницу."""
    global _cache_signature, _cache_articles

    directory = Path(settings.HELP_CONTENT_DIR)
    files = sorted(
        path for path in directory.glob('*.md')
        if path.name.lower() != 'coverage.md' and not path.name.startswith('_')
    ) if directory.is_dir() else []
    if not files:
        logger.warning('help: в каталоге %s нет статей', directory)
        _cache_signature, _cache_articles = None, {}
        return {}

    signature = _signature(files)
    if not force and signature == _cache_signature:
        return _cache_articles

    # Дубликат slug: выигрывает файл с большим mtime (при равенстве — по имени).
    candidates: dict[str, tuple[int, Path, Article]] = {}
    for path in files:
        article = _parse_file(path)
        if article is None:
            continue
        mtime = path.stat().st_mtime_ns
        current = candidates.get(article.slug)
        if current is None or mtime > current[0]:
            if current is not None:
                logger.warning('help: slug %r в %s перекрыт файлом %s', article.slug, current[1].name, path.name)
            candidates[article.slug] = (mtime, path, article)
        else:
            logger.warning('help: дубликат slug %r в %s пропущен', article.slug, path.name)

    articles = {slug: item[2] for slug, item in candidates.items()}
    _cache_signature, _cache_articles = signature, articles
    return articles


def get_article(slug: str) -> Article | None:
    return load_articles().get(slug)


def _tree(articles: dict[str, Article], key: str) -> list[Section]:
    grouped: dict[str, list[Article]] = {}
    for article in articles.values():
        grouped.setdefault(key(article), []).append(article)

    sections = [
        Section(name=name, articles=sorted(items, key=lambda a: (a.order, a.slug)))
        for name, items in grouped.items()
    ]
    sections.sort(key=lambda s: (min(a.order for a in s.articles), s.name))
    return sections


def toc_tree(articles: dict[str, Article]) -> list[Section]:
    """Группирует статьи по разделу; разделы и статьи — по order."""
    return _tree(articles, lambda article: article.section)


def map_tree(articles: dict[str, Article]) -> list[Section]:
    """Группирует статьи по области продукта для карты сайта справки."""
    return _tree(articles, lambda article: article.group)
