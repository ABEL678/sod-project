"""Координаты bbox с учётом поворота листа и кроп изображения находки (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

import base64

from ai_checks import pdfium_tools

from ._common import logger

def bbox_ratios_for_rotation(
    file_path: str,
    page_number: int | None,
    bbox,
    viewer_rotation: int | None = None,
) -> dict:
    """Ratios bbox с учётом поворота листа (vьювер/PDF).

    Координаты bbox — неповёрнутая система (как в PyMuPDF); вьювер рисует
    лист с поворотом (viewer_rotation — текущий поворот вьювера; если не
    задан, берётся page.rotation из PDF). Возвращает x1/y1/x2/y2/x/y
    в долях 0..1 или {} (если данных нет).

    Неоткрываемый файл (PdfiumError: обрыв при передаче, пустой файл)
    тоже даёт {} — подтверждение находки не должно падать 500
    (view подставляет ratios по умолчанию, кроп не строится).
    """
    if bbox is None or page_number is None:
        return {}
    try:
        with pdfium_tools.open_pdf(file_path) as pdf:
            if not (1 <= int(page_number) <= len(pdf)):
                return {}
            view = pdfium_tools.PdfPageView(pdf, int(page_number) - 1)
            rotation = (
                int(viewer_rotation)
                if viewer_rotation is not None and str(viewer_rotation) != ''
                else int(view.rotation or 0)
            ) % 360

            width = float(view.mediabox.width)
            height = float(view.mediabox.height)
            view.close()
            x0, y0, x1, y1 = (float(v) for v in bbox)
            x0, x1 = min(x0, x1), max(x0, x1)
            y0, y1 = min(y0, y1), max(y0, y1)

            if rotation == 90:
                px0, py0 = height - y1, x0
                px1, py1 = height - y0, x1
                display_w, display_h = height, width
            elif rotation == 180:
                px0, py0 = width - x1, height - y1
                px1, py1 = width - x0, height - y0
                display_w, display_h = width, height
            elif rotation == 270:
                px0, py0 = y0, width - x1
                px1, py1 = y1, width - x0
                display_w, display_h = height, width
            else:
                px0, py0, px1, py1 = x0, y0, x1, y1
                display_w, display_h = width, height
    except pdfium_tools.PdfiumError:
        return {}
    except (ValueError, TypeError) as exc:
        # Бэта-тест 2026-11-08: viewer_rotation приходит из hx-vals кнопки —
        # подделанный/повреждённый запрос (rotation='abc') или битый bbox в
        # БД давали ValueError -> 500 «Подтвердить». Пустой результат —
        # вьюха подставит координаты по умолчанию, кроп не строится.
        logger.warning(
            'bbox_ratios_for_rotation: некорректные данные (%s: %s)',
            type(exc).__name__, exc,
        )
        return {}

    def ratio(value: float, size: float) -> float:
        return min(1.0, max(0.0, value / size))

    x1_ratio = ratio(px0, display_w)
    y1_ratio = ratio(py0, display_h)
    x2_ratio = ratio(px1, display_w)
    y2_ratio = ratio(py1, display_h)
    if x1_ratio >= x2_ratio or y1_ratio >= y2_ratio:
        return {}
    return {
        'x1_ratio': x1_ratio,
        'y1_ratio': y1_ratio,
        'x2_ratio': x2_ratio,
        'y2_ratio': y2_ratio,
        'x_ratio': (x1_ratio + x2_ratio) / 2.0,
        'y_ratio': (y1_ratio + y2_ratio) / 2.0,
    }


def crop_finding_image(
    file_path: str,
    page_number: int,
    bbox,
    margin: float = 8.0,
    zoom: float = 2.0,
) -> str | None:
    """Кроп bbox из PDF (JPEG, base64) для Issue.crop_image.

    create_issue ожидает base64 JPEG (магия \\xff\\xd8, ≤5 МБ).
    """
    if bbox is None or page_number is None:
        return None
    with pdfium_tools.open_pdf(file_path) as pdf:
        if not (1 <= int(page_number) <= len(pdf)):
            return None
        view = pdfium_tools.PdfPageView(pdf, int(page_number) - 1)
        page_rect = view.mediabox
        clip = pdfium_tools.Rect(
            max(page_rect.x0, float(bbox[0]) - margin),
            max(page_rect.y0, float(bbox[1]) - margin),
            min(page_rect.x1, float(bbox[2]) + margin),
            min(page_rect.y1, float(bbox[3]) + margin),
        )
        if clip.is_empty or clip.width < 1 or clip.height < 1:
            view.close()
            return None
        try:
            data = view.render_jpeg_clip(clip, scale=zoom)
            # Бэта-тест 2026-11-08: create_issue отклоняет кроп > 5 МБ
            # (ValueError -> был 500 в confirm_finding). Плотный
            # крупноформатный лист при zoom=2 легко превышает лимит —
            # пересобираем кроп с меньшим масштабом/качеством (до 3 раз).
            quality = 95
            scale = zoom
            for _ in range(3):
                if len(data) <= 4 * 1024 * 1024:
                    break
                scale = max(0.5, scale * 0.6)
                quality = max(60, quality - 20)
                data = view.render_jpeg_clip(
                    clip, scale=scale, quality=quality,
                )
        finally:
            view.close()
    return base64.b64encode(data).decode('ascii')
