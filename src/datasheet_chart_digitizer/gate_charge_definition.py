"""Reject gate-charge panels whose caption names a definition illustration.

"Gate charge waveform(s)" also captions real measured charts, so the caption
alone never rejects: the bound region must also show that it is not this
panel's own numeric chart.
"""

from __future__ import annotations

import re

import pymupdf

DEFINITION_CAPTION = re.compile(r"\bwaveforms?\b|\bdefinitions?\b", re.IGNORECASE)
SIBLING_FRAME_SHARE = 0.5
TEXT_REGION_COVER = 0.12
_SEGMENT_LABEL = re.compile(r"\bq ?(?:g[sd]|sw)\b")


def plot_rect(result) -> pymupdf.Rect:
    scale = result.dpi / 72.0
    x0, y0 = result.crop_box_pt[:2]
    bx0, by0, bx1, by1 = result.plot_box_px
    return pymupdf.Rect(x0 + bx0 / scale, y0 + by0 / scale, x0 + bx1 / scale, y0 + by1 / scale)


def definition_caption_reason(page: pymupdf.Page, result, results) -> str | None:
    """Return why a definition-captioned result holds no chart of its own, else None."""

    if not DEFINITION_CAPTION.search(result.panel.title or ""):
        return None
    rect = plot_rect(result)
    area = rect.get_area()
    if area <= 0:
        return None
    # the frame belongs to a neighbouring chart (finder box above its caption)
    for other in results:
        if (
            other is result
            or other.panel.page != result.panel.page
            or other.status == "rejected_non_gate"
            or DEFINITION_CAPTION.search(other.panel.title or "")
        ):
            continue
        other_rect = plot_rect(other)
        shared = rect & other_rect
        # mutual, so an over-wide neighbouring box cannot swallow a chart
        if not shared.is_empty and shared.get_area() >= SIBLING_FRAME_SHARE * max(
            area, other_rect.get_area()
        ):
            return "definition_caption_sibling_frame"
    words = [w for w in page.get_text("words", clip=rect) if pymupdf.Rect(w[:4]) in rect]
    # a table or footnote, not a plot
    if sum(pymupdf.Rect(w[:4]).get_area() for w in words) >= TEXT_REGION_COVER * area:
        return "definition_caption_text_region"
    # an idealized sketch: segment labels on the curve, no numeric ladder
    text = re.sub(r"[^a-z0-9]+", " ", " ".join(w[4] for w in words).lower())
    if result.y_tick_count < 2 and _SEGMENT_LABEL.search(text):
        return "definition_caption_sketch"
    return None
