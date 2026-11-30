"""A caption line ends at a column-wide gap.

Alpha & Omega page 3 puts Figure 4's axis title "Temperature (°C)" on nearly
the baseline of "Figure 3: ... and Gate"; the merged caption got no panel.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

from datasheet_chart_digitizer import find_charts as fc
from datasheet_chart_digitizer.chart_classifier import classify_chart, rdson_formula_direction
from datasheet_chart_digitizer.finder_types import PageText, Word

DATASHEETS = Path(os.environ.get("DSDIG_DATASHEET_ROOT", "/Users/fab/dev/pv/pwr-mosfet-lib")) / "datasheets"


def _row(y: float, x0: float, text: str, h: float = 9.0) -> list[Word]:
    words, x = [], x0
    for token in text.split():
        words.append(Word(token, x, y, x + 3.3 * len(token), y + h))
        x += 3.3 * len(token) + 2.0
    return words


def _titles(words: list[Word]) -> list[tuple[int, str]]:
    page = PageText(page_num=3, width_pt=612.0, height_pt=792.0, words=words)
    return [(t.number, t.title) for t in fc.find_caption_titles(page)]


class CaptionColumnGapTests(unittest.TestCase):
    def test_axis_title_on_caption_baseline_is_cut_off(self) -> None:
        # AO4882 p3 geometry: 99 pt (11 word heights) between "Gate" and "Temperature".
        words = (
            _row(436.0, 128.0, "Figure 3: On-Resistance vs. Drain Current and Gate")
            + _row(436.5, 397.0, "Temperature (°C)")
            + _row(444.0, 197.0, "Voltage (Note E)")
            + _row(444.5, 347.0, "Figure 4: On-Resistance vs. Junction Temperature")
        )
        titles = dict(_titles(words))
        self.assertEqual(titles[3], "On-Resistance vs. Drain Current and Gate Voltage (Note E)")
        self.assertEqual(titles[4], "On-Resistance vs. Junction Temperature")

    def test_tab_after_figure_label_is_kept(self) -> None:
        # No title text before the gap: the label's tab stop is not a column break.
        words = _row(300.0, 60.0, "Figure 4.") + _row(300.0, 140.0, "Transfer characteristics")
        self.assertEqual(_titles(words), [(4, "Transfer characteristics")])

    def test_wide_in_title_gap_below_threshold_is_kept(self) -> None:
        # Infineon "12 : Forward characteristics  of reverse diode": 1.6 heights.
        words = _row(300.0, 60.0, "Figure 12: Forward characteristics") + _row(300.0, 182.7, "of reverse diode")
        self.assertEqual(_titles(words), [(12, "Forward characteristics of reverse diode")])

    def test_subscript_inside_a_wider_word_opens_no_gap(self) -> None:
        # AOD5N40 p3: "SD" (x 400-406) lies inside "Body-Diode" (382-422) and sorts after it.
        words = _row(635.5, 141.0, "Figure 5: Break Down vs. Junction Temperature", h=6.5) + [
                 Word("Figure", 350.8, 638.1, 372.5, 644.6), Word("6:", 374.2, 638.1, 380.5, 644.6),
                 Word("Body-Diode", 382.4, 638.1, 421.7, 644.6), Word("SD", 400.0, 633.5, 406.4, 637.8),
                 Word("Forward", 423.9, 638.1, 452.0, 644.6), Word("Characteristics", 454.0, 638.1, 505.0, 644.6)]
        titles = dict(_titles(words))
        self.assertTrue(titles.get(6, "").endswith("Forward Characteristics"), titles)

    def test_zero_height_words_are_not_cut(self) -> None:
        words = [Word(t, x, 300.0, x + 3.3 * len(t), 300.0) for t, x in (
            ("Figure", 50.0), ("3:", 74.0), ("Gate", 82.0), ("Charge", 102.0), ("Characteristics", 127.0))]
        self.assertEqual(_titles(words), [(3, "Gate Charge Characteristics")])

    def test_pdf_text_layer_caption_is_cut_at_column_gap(self) -> None:
        with TemporaryDirectory(prefix="capgap-") as tmp:
            pdf = Path(tmp) / "capgap.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=612, height=792)
            for x, y, text in (
                (128, 444, "Figure 3: On-Resistance vs. Drain Current and Gate"),
                (397, 444.6, "Temperature (°C)"),
                (197, 452, "Voltage (Note E)"),
                (347, 452.6, "Figure 4: On-Resistance vs. Junction Temperature"),
            ):
                page.insert_text((x, y), text, fontsize=7.5)
            doc.save(pdf)
            doc.close()
            (page_text,) = fc.run_text_bbox(pdf)
        titles = {t.number: t for t in fc.find_caption_titles(page_text)}
        self.assertEqual(titles[3].title, "On-Resistance vs. Drain Current and Gate Voltage (Note E)")
        self.assertLess(titles[3].bbox_pt[2], 330.0)


class VisibleCaptionNamesChartTests(unittest.TestCase):
    def test_rds_versus_formula_names_its_axis(self) -> None:
        self.assertEqual(rdson_formula_direction("R DS(ON) vs. I D"), "current")
        self.assertEqual(rdson_formula_direction("RDS(on) versus TJ"), "temperature")
        self.assertIsNone(rdson_formula_direction("R DS(ON) vs. V GS"))

    def test_plural_diodes_forward_caption_is_body_diode(self) -> None:
        # GSFP1080 p3 prints only "Figure 5. Source-Drain Diodes Forward".
        self.assertEqual(classify_chart("Source-Drain Diodes Forward", ""), "body_diode")


class CaptionColumnGapCorpusTests(unittest.TestCase):
    def test_ao_rds_current_caption_owns_its_panel(self) -> None:
        for name in ("AO4882", "AO4482", "AOB260L"):
            pdf = DATASHEETS / "ao" / f"{name}.pdf"
            with self.subTest(name), TemporaryDirectory(prefix="capgap-ao-") as tmp:
                if not pdf.exists():
                    self.skipTest(f"missing local corpus PDF: {pdf}")
                panels = fc.process_pdf(pdf, Path(tmp), dpi=100)
                fig3 = [p for p in panels if (p.page, p.diagram) == (3, 3)]
                self.assertEqual([p.kind for p in fig3], ["rds_on"])
                self.assertEqual(fig3[0].title, "On-Resistance vs. Drain Current and Gate Voltage (Note E)")

    def _panels(self, rel: str) -> list:
        pdf = DATASHEETS / rel
        if not pdf.exists():
            self.skipTest(f"missing local corpus PDF: {pdf}")
        with TemporaryDirectory(prefix="capgap-") as tmp:
            return fc.process_pdf(pdf, Path(tmp), dpi=100)

    def test_rds_current_caption_without_visible_axis_title(self) -> None:
        # XR8G02L p4: Figure 5's x-axis title is painted over; the caption names ID.
        fig5 = [p for p in self._panels("xnrusemi/XR8G02L.pdf") if (p.page, p.diagram) == (4, 5)]
        self.assertEqual([p.kind for p in fig5], ["rds_on"])
        self.assertLess(fig5[0].bbox_pt[2], 300.0)

    def test_truncated_body_diode_caption_keeps_its_panel(self) -> None:
        # GSFP1080 p3: "Voltage" on Figure 5's baseline wraps Figure 6's caption.
        fig5 = [p for p in self._panels("good_ark/GSFP1080.pdf") if (p.page, p.diagram) == (3, 5)]
        self.assertEqual([(p.kind, p.title) for p in fig5], [("body_diode", "Source-Drain Diodes Forward")])


if __name__ == "__main__":
    unittest.main()
