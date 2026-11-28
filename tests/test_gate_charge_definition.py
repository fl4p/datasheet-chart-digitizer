import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pymupdf
import pytest

from datasheet_chart_digitizer import gate_charge as gate

DPI = 220
CROP = (40.0, 60.0, 560.0, 760.0)
FRAME_PT = (100.0, 100.0, 300.0, 250.0)


def _px(rect_pt):
    s = DPI / 72.0
    return tuple(int(round((v - CROP[i % 2]) * s)) for i, v in enumerate(rect_pt))


def _result(title, rect_pt=FRAME_PT, diagram=16, status="low_confidence", y_ticks=6):
    return SimpleNamespace(
        panel=SimpleNamespace(title=title, page=1, diagram=diagram),
        dpi=DPI,
        crop_box_pt=CROP,
        plot_box_px=_px(rect_pt),
        status=status,
        y_tick_count=y_ticks,
    )


def _page(lines):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=11)
    return doc, page


TABLE = [(105, 115 + 14 * row, "Gate charge total Qg - 38 44 nC VDD=30 V") for row in range(9)]


class DefinitionCaptionTests(unittest.TestCase):
    def setUp(self):
        from datasheet_chart_digitizer import gate_charge_definition

        self.reason = gate_charge_definition.definition_caption_reason

    def test_text_region_under_definition_caption_is_rejected(self):
        doc, page = _page(TABLE)
        footnote = _result("for gate charge parameter definition")
        self.assertEqual(self.reason(page, footnote, [footnote]), "definition_caption_text_region")
        # the caption gates the rule: a text-heavy region under a chart title stays
        chart = _result("Typ. gate charge")
        self.assertIsNone(self.reason(page, chart, [chart]))
        # the same table outside the plot box is not counted
        beside = _result("for gate charge parameter definition", rect_pt=(320, 100, 520, 250))
        self.assertIsNone(self.reason(page, beside, [beside]))
        doc.close()

    def test_frame_of_a_sibling_chart_is_rejected(self):
        doc, page = _page([])
        real = _result("Typ. gate charge", diagram=14, status="ok")
        waveform = _result("Gate charge waveforms", rect_pt=(100, 160, 300, 300))
        self.assertEqual(
            self.reason(page, waveform, [real, waveform]), "definition_caption_sibling_frame"
        )
        self.assertIsNone(self.reason(page, real, [real, waveform]))
        # a rejected or definition-captioned neighbour owns no frame
        rejected = SimpleNamespace(**{**vars(real), "status": "rejected_non_gate"})
        self.assertIsNone(self.reason(page, waveform, [rejected, waveform]))
        # ~40 % overlap is a neighbour, not the same frame
        below = _result("Gate charge waveforms", rect_pt=(100, 190, 300, 340))
        self.assertIsNone(self.reason(page, below, [real, below]))
        # an over-wide neighbouring box does not swallow a chart inside it
        wide = _result("Typ. gate charge", rect_pt=(20, 20, 580, 780), diagram=14, status="ok")
        self.assertIsNone(self.reason(page, waveform, [wide, waveform]))
        doc.close()

    def test_idealized_sketch_without_numeric_ladder_is_rejected(self):
        doc, page = _page([(150, 180, "Q GS"), (210, 180, "Q GD"), (180, 150, "Q G")])
        sketch = _result("Basic Gate Charge Waveform", y_ticks=0)
        self.assertEqual(self.reason(page, sketch, [sketch]), "definition_caption_sketch")
        # the same labels over a numeric VGS ladder are a measured chart
        laddered = _result("Basic Gate Charge Waveform", y_ticks=6)
        self.assertIsNone(self.reason(page, laddered, [laddered]))
        doc.close()

    def test_labels_do_not_match_across_words(self):
        doc, page = _page([(150, 180, "Qg defined"), (150, 200, "Qg switching")])
        chart = _result("Gate Charge Waveforms", y_ticks=0)
        self.assertIsNone(self.reason(page, chart, [chart]))
        doc.close()

    def test_measured_waveform_chart_is_kept(self):
        # "Gate Charge Waveforms" also captions real Qg curves (agmsemi, good_ark)
        doc, page = _page([(180, 200, "VDS=80V"), (180, 215, "ID=20A")])
        chart = _result("Gate Charge Waveforms", status="ok")
        self.assertIsNone(self.reason(page, chart, [chart]))
        doc.close()


@pytest.mark.slow
class DefinitionCaptionCorpusTests(unittest.TestCase):
    def test_definition_panels_are_rejected_and_real_charts_kept(self):
        root = Path(os.environ.get("DSDIG_DATASHEET_ROOT", ".")) / "datasheets"
        rejected = {
            # finder box above its caption, on the lower half of diagram 14's frame
            ("infineon/BSB280N15NZ3_G.pdf", 9, 16): "definition_caption_sibling_frame",
            # spec table above the footnote "see figure 16 for gate charge parameter definition"
            ("infineon/IPP040N06N.pdf", 3, 16): "definition_caption_text_region",
            ("infineon/IPI086N10N3GXKSA1.pdf", 3, 16): "definition_caption_text_region",
            # "Basic Gate Charge Waveform": Qgs/Qgd arrows, one "10 V" mark
            ("infineon/IRF3205.pdf", 6, 901): "definition_caption_sketch",
        }
        kept = {
            ("infineon/BSB280N15NZ3_G.pdf", 9, 14): 5.65,
            # measured chart captioned "Gate Charge Waveform"
            ("good_ark/SSFB3910L.pdf", 3, 4): 3.41,
        }
        pdfs = {rel for rel, _p, _d in [*rejected, *kept]}
        if not all((root / rel).exists() for rel in pdfs):
            self.skipTest("definition-panel regression PDFs are not configured")
        results = {}
        for rel in pdfs:
            for item in gate.digitize_gate_charge(root / rel):
                results[(rel, item.panel.page, item.panel.diagram)] = item
        for key, reason in rejected.items():
            with self.subTest(case=key):
                result = results[key]
                self.assertEqual(result.status, "rejected_non_gate")
                self.assertIsNone(result.vpl)
                self.assertEqual(result.diagnostics, (f"non_gate_plot:{reason}",))
        for key, vpl in kept.items():
            with self.subTest(case=key):
                self.assertEqual(results[key].status, "ok")
                self.assertAlmostEqual(results[key].vpl, vpl, delta=0.1)
        # a check that raises never leaves the chart served
        with mock.patch.object(gate, "definition_caption_reason", side_effect=RuntimeError("probe")):
            served, errors = gate.digitize_gate_charge_fail_closed(root / "good_ark/SSFB3910L.pdf")
        self.assertFalse([r for r in served if r.status != "rejected_non_gate"])
        self.assertIn("probe", [error["error"] for error in errors])


if __name__ == "__main__":
    unittest.main()
