"""Glyphs a later opaque paint covers.

A glyph is covered when all of these hold:

* a fill, shading or image painted after it (PDF paint order, the index
  in ``page.get_bboxlog()``) contains the glyph's core in its bbox;
* removing the text from a copy of the page changes no rendered pixel in the
  glyph's box by more than ``_TOL`` levels;
* the glyph has ink of its own (a render of the page's text alone), so a
  blank glyph (a space under another code) is not judged;
* the page does not show the glyph's shape at its place, give or take
  ``_SHIFT``: a vector or image copy of the same label painted over the text
  is what a reader sees;
* its cover is not a redraw background: when at least ``_REDRAW_MIN`` and
  ``_REDRAW`` of the judged glyphs under the topmost cover (removal changes
  nothing, own ink) show a copy, the cover is a background the block is
  redrawn on (Infineon paints a white box over a text block and redraws it as
  outlines, 0.7 pt off) and the rest under it are the same redraw,
  imperfectly matched.

The bbox test only selects candidates; the render decides. Clip paths, soft
masks, fill opacity and blend modes need no rule of their own.
"""

from __future__ import annotations

import numpy as np
import pymupdf

_COVERS = frozenset(("fill-path", "fill-image", "fill-imgmask", "fill-shade"))
_TEXTS = frozenset(("fill-text", "stroke-text"))
_MIN_COVER = 1.0  # pt, a thinner fill (a rule line) cannot hide a glyph core
_CORE = 0.25  # share of a glyph box trimmed off each side: what a cover must contain
_ZOOM = 2.0  # render scale
_TOL = 15  # levels (0xFF - visible_text._NEAR_WHITE): less change is not seen
_INK = 64  # levels below white: a pixel of the glyph's own ink
_SHAPE = 48  # levels from the background: the page shows ink there
_SHAPE_SHARE = 0.5  # share of the glyph's ink pixels shown: its shape is visible
_SHIFT = 2.0  # pt, offset of a copy of the glyph that still shows it
_SHIFT_PX = int(_SHIFT * _ZOOM)
_REDRAW = 0.25  # share of a cover's judged glyphs a copy shows: the cover is a redraw background
_REDRAW_MIN = 3  # glyphs a copy shows, at least
_NEAR = 36.0  # pt, candidates this close share one render


def covered_glyphs(page: pymupdf.Page, spans: list[list[tuple[str, tuple]]]) -> set[tuple[int, int]]:
    """Indices ``(span, char)`` of the covered glyphs among *spans* (each a
    list of ``(char, bbox)`` from ``get_text("rawdict")`` of *page*)."""
    verdicts = glyph_verdicts(page, spans)
    copied: dict[int, list[bool]] = {}
    for v in verdicts:
        if v["share"] is not None:
            copied.setdefault(v["cover"], []).append(v["seen"])
    redraw = {cover for cover, s in copied.items() if sum(s) >= _REDRAW_MIN and np.mean(s) >= _REDRAW}
    return {v["index"] for v in verdicts if v["share"] is not None and not v["seen"] and v["cover"] not in redraw}


def glyph_verdicts(page: pymupdf.Page, spans: list[list[tuple[str, tuple]]]) -> list[dict]:
    """Per candidate glyph of *spans*: index ``(span, char)``, topmost cover
    (``get_bboxlog`` index), whether a reader sees it (``seen``: its removal
    changes a pixel by more than ``_TOL``, or the page shows its shape) and
    the best share of its ink the page shows (``share``; None: changed the
    render, or no ink of its own, not judged).

    A glyph's paint order is that of the first text paint whose bbox holds
    its centre (``get_bboxlog`` boxes whole text objects, so a later one can
    hold it too); with none (bbox rounding), it counts as painted first. Paint
    order
    only selects candidates (``get_texttrace`` would give it per span, but
    PyMuPDF 1.28 drops a reference to None per span there and aborts long runs
    on Python 3.11).
    """
    log = page.get_bboxlog()
    covers = np.array([(i, *r) for i, (kind, r) in enumerate(log)
                       if kind in _COVERS and r[2] - r[0] >= _MIN_COVER and r[3] - r[1] >= _MIN_COVER],
                      float).reshape(-1, 5)
    if not len(covers):
        return []
    texts = np.array([(i, *r) for i, (kind, r) in enumerate(log) if kind in _TEXTS], float).reshape(-1, 5)
    if len(texts) and texts[:, 0].min() > covers[:, 0].max():
        return []  # every text paint follows the last cover
    glyphs = []
    for n, chars in enumerate(spans):
        for k, (c, bbox) in enumerate(chars):
            if c.isspace():
                continue
            box = pymupdf.Rect(bbox)
            dx, dy = box.width * _CORE, box.height * _CORE
            core = pymupdf.Rect(box.x0 + dx, box.y0 + dy, box.x1 - dx, box.y1 - dy)
            inside = covers[(covers[:, 1] <= core.x0) & (covers[:, 2] <= core.y0)
                            & (covers[:, 3] >= core.x1) & (covers[:, 4] >= core.y1)]
            if not len(inside):
                continue
            cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
            own = texts[(texts[:, 1] <= cx) & (texts[:, 3] >= cx) & (texts[:, 2] <= cy) & (texts[:, 4] >= cy), 0]
            later = inside[inside[:, 0] > (own.min() if len(own) else -1)]
            if len(later):
                glyphs.append(((n, k), box, core, n, int(later[:, 0].max())))
    return _render_test(page, glyphs) if glyphs else []


def _render_test(page: pymupdf.Page, glyphs: list) -> list[dict]:
    spans: dict[int, pymupdf.Rect] = {}
    for _, box, core, n, _ in glyphs:
        spans[n] = spans[n] | core if n in spans else pymupdf.Rect(core)
    member, clips = _clusters([g[1] for g in glyphs])
    margin = (-_SHIFT - 1, -_SHIFT - 1, _SHIFT + 1, _SHIFT + 1)
    clips = [clip + margin for clip in clips]
    doc = pymupdf.open()
    try:
        doc.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        copy = doc[0]
        shown = [_render(copy, clip) for clip in clips]
        for rect in spans.values():  # one redaction per span: thousands of them take minutes
            copy.add_redact_annot(rect, fill=False, cross_out=False)
        copy.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        without = [_render(copy, clip) for clip in clips]
        cells = [_cells(page, g[1], shown[member[i]]) for i, g in enumerate(glyphs)]
        same = {i for i, s in enumerate(cells)
                if s is not None and _max_diff(shown[member[i]][0][s], without[member[i]][0][s]) <= _TOL}
        if not same:
            return []
        doc.delete_page(0)
        doc.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        copy = doc[0]
        wanted = sorted({member[i] for i in same})
        for c in wanted:
            copy.add_redact_annot(clips[c], fill=False, cross_out=False)
        copy.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)
        alone = {c: _render(copy, clips[c]) for c in wanted}
    finally:
        doc.close()
    for c in wanted:
        if alone[c][1] != shown[c][1] or alone[c][0].shape != shown[c][0].shape \
                or without[c][0].shape != shown[c][0].shape:
            raise RuntimeError("covered-text renders differ in size")
    out = []
    for i, (index, _, _, _, cover) in enumerate(glyphs):
        c = member[i]
        share = _shape_share(shown[c][0], cells[i], alone[c][0][cells[i]]) if i in same else None
        out.append({"index": index, "cover": cover, "share": share,
                    "seen": i not in same or (share is not None and share >= _SHAPE_SHARE)})
    return out


def _clusters(boxes: list) -> tuple[list[int], list[pymupdf.Rect]]:
    """Cluster index per box and the clusters' bboxes: boxes within ``_NEAR``
    of each other share one render, distant ones do not (a page-wide clip of
    a large page exceeds MuPDF's image limit)."""
    rects: list[pymupdf.Rect] = []
    member = []
    for box in boxes:
        grown = box + (-_NEAR, -_NEAR, _NEAR, _NEAR)
        hit = next((c for c, r in enumerate(rects) if r.intersects(grown)), None)
        if hit is None:
            rects.append(pymupdf.Rect(box))
            member.append(len(rects) - 1)
        else:
            rects[hit] |= box
            member.append(hit)
    return member, rects


def _render(page: pymupdf.Page, clip: pymupdf.Rect):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(_ZOOM, _ZOOM), clip=clip * page.rotation_matrix,
                          colorspace=pymupdf.csRGB, alpha=False)
    arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n).astype(np.int16)
    return arr, (pix.x, pix.y)


def _cells(page, box: pymupdf.Rect, render):
    arr, origin = render
    shape = arr.shape
    q = box * page.rotation_matrix * pymupdf.Matrix(_ZOOM, _ZOOM)
    x0, y0 = max(int(q.x0) - origin[0], 0), max(int(q.y0) - origin[1], 0)
    x1, y1 = min(int(np.ceil(q.x1)) - origin[0], shape[1]), min(int(np.ceil(q.y1)) - origin[1], shape[0])
    return (slice(y0, y1), slice(x0, x1)) if x1 > x0 and y1 > y0 else None


def _max_diff(a: np.ndarray, b: np.ndarray) -> int:
    return int(np.abs(a - b).max())


def _shape_share(shown: np.ndarray, cells: tuple, alone: np.ndarray) -> float | None:
    """Largest share of the glyph's ink (*alone*, its *cells* of the page)
    that *shown* draws at an offset up to ``_SHIFT``; None when the glyph has
    no ink of its own or no background to compare."""
    ink = (0xFF - alone.min(axis=2)) > _INK
    if not ink.any() or ink.all():
        return None
    ref = np.median(shown[cells][~ink], axis=0)
    s = _SHIFT_PX
    rows, cols = cells
    y0, x0 = rows.start - s, cols.start - s
    window = shown[max(y0, 0):rows.stop + s, max(x0, 0):cols.stop + s]
    drawn = np.zeros((rows.stop - rows.start + 2 * s, cols.stop - cols.start + 2 * s), bool)
    drawn[max(-y0, 0):max(-y0, 0) + window.shape[0], max(-x0, 0):max(-x0, 0) + window.shape[1]] = (
        np.abs(window - ref).max(axis=2) > _SHAPE)
    iy, ix = np.nonzero(ink)
    best = 0.0
    for dy in range(-s, s + 1):
        for dx in range(-s, s + 1):
            best = max(best, float(drawn[iy + s + dy, ix + s + dx].mean()))
            if best >= _SHAPE_SHARE:
                return best
    return best
