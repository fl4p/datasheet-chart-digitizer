---
name: dsdig-hidden-text-layer
description: "dsdig reads PDF text only through visible_text: white/alpha-0/render-mode-3 spans are real decoys in the corpus (Vishay Excel leftovers, HXY stale table cells, TI spacing text); OCR layers over scans are alpha-0 and must be kept"
metadata:
  type: project
---

Corpus census 2026-11-27 (vup mirror, 1357 PDFs / 12001 pages):
- 245 PDFs carry dropped (invisible) spans, nearly all white-on-white. 36 Vishay PDFs hold
  Excel template leftovers in white beside the plot ("Axis Title", "10000/1000/100",
  "1st/2nd line"): a hidden second Y tick column. TI "TEXT ADDED FOR SPACING".
  hxy/2N7002KDW.unicoded.pdf: unpainted stale table values (500/0.5/0.05 beside 5/3.75/0.375).
- Render mode 3 alone is rare (4 spans). Scanned PDFs (3 Infineon, all pages one image)
  carry alpha-0 OCR layers over the image: hidden text over an image is kept.
- char_flags 64 (FZ_STEXT_CLIP) + alpha 0 = text used as a clip path; it is visible
  (HXY "°C" cells). Not hidden.
- White-text visibility = dark share of the rendered page under the span; bimodal
  (5580 < 0.02, ~12.8k > 0.5), threshold 0.25.

Covered text (census 2026-11-28, 1521 PDFs / 13388 pages, covered_text.py): text painted,
then hidden by a later opaque fill/image. 822 glyphs in chart regions (57 PDFs: AO stale
Y tick column "17 5 2 10 0" under white boxes in ~40 PDFs, Littelfuse/EPC stale titles and
legends, xnrusemi axis titles), 2778 elsewhere (Vishay "Return to Index", stale footers).
- Decided by rendering a page copy without the text (diff <= 15 levels), the glyph's own
  ink (text-only render) and whether the page shows the glyph's shape within 2 pt.
- Infineon redraws whole text blocks as vector outlines ~0.7 pt off over a white box:
  per-cover redraw rule (>= 3 and >= 25 % of judged glyphs shown by a copy) keeps them.
- Never use page.get_texttrace (PyMuPDF 1.28 leaks a None ref per span, aborts long runs;
  kb tooling/pymupdf-get-texttrace-drops-none-references.md); paint order from get_bboxlog.
- Partly covered words are dropped (CRMicro "Temperatu|re" captions, AOD3N40 "Ga|te").
- A/B 211 PDFs (2026-11-29): find_charts leaned on covered words. AO stale "0" kept the
  Fig 3 caption from merging with Fig 4's "Temperature (°C)" row (106 pt gap not split);
  XR8G02L Fig 5 found only via an invisible x-axis title; CRMicro hides "Fig" of caption 3.
  All those panels were refused in base; AO body-diode p3 #6 error -> ok (log10 Y verified).

**Why:** these decoys silently change tick/title/unit/spec readings (gate-charge
nearest-column VGS axis, Vth column overwrite, owned axis titles).
**How to apply:** never call page.get_text for labels/titles/units/spec text; use
visible_text.words/payload/text/get, and run_text_bbox (poppler) already filters.
No module-level cache: tests/rds_digitize_cache.py requires a pristine package.
