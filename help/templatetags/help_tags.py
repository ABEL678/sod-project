from django import template

from help.content import get_article

register = template.Library()


@register.inclusion_tag('help/_hint_block.html', takes_context=True)
def help_hint(context, slug: str):
    """Компактный серверный блок «Что здесь можно сделать» для раздела."""
    article = get_article(slug)
    return {
        'slug': slug,
        'article': article,
        'request': context.get('request'),
    }
