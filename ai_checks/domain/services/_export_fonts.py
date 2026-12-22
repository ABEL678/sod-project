"""Регистрация TTF-шрифта с кириллицей для экспорта отчётов (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

def _register_cyrillic_font() -> tuple[str, str]:
    """TTF-шрифт с кириллицей для экспорта отчётов (блок 3 зачистки).

    Раньше использовался CID-шрифт STSong-Light (Adobe-GB1): кириллица
    шла «разрядкой» с подстановкой глифов, шрифт не встраивался в PDF —
    это был дефект бэта-теста. Порядок поиска (строго по ТЗ):
    static/fonts/GolosText-Regular.ttf → static/fonts/DejaVuSans.ttf →
    системный DejaVuSans. Возвращает пару (regular, bold); bold может
    совпадать с regular, если найден только один файл. Если TTF с
    кириллицей нет нигде — RuntimeError с понятной ошибкой (битая
    кириллица в PDF хуже честного сбоя экспорта).
    """
    from pathlib import Path

    from django.conf import settings as dj_settings

    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    roots: list[Path] = []
    base_dir = getattr(dj_settings, 'BASE_DIR', None)
    if base_dir is not None:
        roots.append(Path(base_dir))
    # корень репозитория (ai_checks/domain/services/_export_fonts.py →
    # на 3 уровня вверх)
    roots.append(Path(__file__).resolve().parents[3])

    regular_candidates: list[tuple[str, Path]] = []
    bold_candidates: list[tuple[str, Path]] = []
    for root in roots:
        fonts_dir = root / 'static' / 'fonts'
        regular_candidates.extend([
            ('GolosText', fonts_dir / 'GolosText-Regular.ttf'),
            ('GolosText', fonts_dir / 'GolosText.ttf'),
            ('DejaVuSans', fonts_dir / 'DejaVuSans.ttf'),
        ])
        bold_candidates.extend([
            ('GolosText-Bold', fonts_dir / 'GolosText-Bold.ttf'),
            ('DejaVuSans-Bold', fonts_dir / 'DejaVuSans-Bold.ttf'),
        ])
    system_fonts = Path('/usr/share/fonts/truetype/dejavu')
    regular_candidates.extend([
        ('DejaVuSans', system_fonts / 'DejaVuSans.ttf'),
        ('DejaVuSans', system_fonts / 'DejaVuSansCondensed.ttf'),
    ])
    bold_candidates.append(
        ('DejaVuSans-Bold', system_fonts / 'DejaVuSans-Bold.ttf'),
    )

    for name, path in regular_candidates:
        if not path.exists():
            continue
        pdfmetrics.registerFont(TTFont(name, str(path)))
        bold_name = name
        for bold_name_candidate, bold_path in bold_candidates:
            if bold_path.exists():
                pdfmetrics.registerFont(
                    TTFont(bold_name_candidate, str(bold_path)),
                )
                bold_name = bold_name_candidate
                break
        addMapping(name, 0, 0, name)
        addMapping(name, 1, 0, bold_name)
        return name, bold_name

    # Блок 3 зачистки: заглушки STSong-Light больше нет — она давала
    # битую кириллицу («разрядка», подстановочные глифы). Честная ошибка.
    searched = '\n'.join(
        f'  - {path}' for _name, path in regular_candidates
    )
    raise RuntimeError(
        'Экспорт PDF недоступен: не найден TTF-шрифт с кириллицей. '
        'Положите GolosText-Regular.ttf или DejaVuSans.ttf в '
        'static/fonts/ (bold: GolosText-Bold.ttf / DejaVuSans-Bold.ttf) '
        'либо установите системный DejaVuSans. Проверенные пути:\n'
        f'{searched}'
    )
