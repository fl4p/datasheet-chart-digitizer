"""Package-owned gate-charge chart digitization API."""

from __future__ import annotations

import math
import re
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import pymupdf
import numpy as np
from PIL import Image
from .charge_units import gate_charge_unit
from .curve_provenance import enforce_curve_provenance
from .find_charts import (
    ChartPanel,
    PageText,
    process_page_texts,
    process_pdf,
    run_tesseract_page_text,
)
from .gate_charge_grid_anchor import (
    GateAxisGrid,
    check_gate_x_on_grid,
    seat_gate_x_ticks,
    seat_gate_y_ticks,
    served_value,
)
from .gridline_anchor import GridCheck
from .gate_charge_plot_box import bind_plot_box_to_rules as _bind_plot_box_to_rules
from .gate_charge_spec_table import parse_charge_split_rows as _parse_charge_split_rows
from .gate_charge_spec_table import parse_qg_spec_rows as _parse_qg_spec_rows
from .gate_charge_table_check import PLATEAU_MAX_QG_REL as _PLATEAU_MAX_QG_REL
from .gate_charge_table_check import TableCheck as _TableCheck, table_check as _table_check
from .gate_charge_table_check import PlateauCheck as _PlateauCheck, plateau_check as _plateau_check
from .gate_charge_estimation import (
    _best_x_axis_for_panel,
    _best_y_axis_for_panel,
    _drop_glyph_offset_tick,
    _estimate_vpl_from_curve,
    _has_gate_charge_evidence,
    _local_y_ticks_for_plot,
    y_axis_side_and_identity as _y_axis_side_and_identity,
    _non_gate_plot_reason,
    _text_near_rect,
)
from .gate_charge_branch import BRANCH_HOP_DIAGNOSTIC, cut_at_branch_hop
from .gate_charge_definition import definition_caption_reason
from .gate_charge_trace import (
    _curve_clipped_by_plot_box,
    _curve_score,
    _detect_aligned_plot_frame,
    _detect_inner_plot_box,
    _detect_regular_grid_box,
    _gate_curve_is_monotone,
    _mask_page_text,
    _pdf_to_px,
    _repair_narrow_plateau_branch_excursion,
    _smooth_polyline,
    _trace_gate_curve,
    _trace_monotone_upper_gate_curve,
    _trace_vector_gate_curve,
    _trim_terminal_branch_hop,
    gate_ink_mask,
)
from .gate_charge_per_vdd import (
    analyse as _analyse_per_vdd,
    build_safely as _build_per_vdd,
    curve_gates as _per_vdd_curve_gates,
    finalize as _finalize_per_vdd,
    legacy_fit as _legacy_per_vdd_fit,
    lowest_curve as _lowest_per_vdd_curve,
    plateau_shared as _per_vdd_plateau_shared,
    serialize as _serialize_per_vdd,
)
from .gate_charge_blend import BLEND_DIAGNOSTIC, served_curve_blend
from .gate_charge_trims import (  # noqa: F401  (re-exported: tests use gate._trim_*)
    TERMINAL_FLAT_MAX_RIGHT_GAP_FRACTION,
    _trim_after_upper_axis_reach,
    _trim_dual_y_terminal_branch_switch,
    _trim_dual_y_terminal_grid_capture,
    _trim_terminal_flat_grid_capture,
)
from .gate_axis_label_recovery import page_ocr as page_label_ocr, recover_axis_labels
from .gate_axis_ocr import (
    carried_x_ticks,
    MAX_PLOT_BOX_ASPECT as _MAX_PLOT_BOX_ASPECT,
    bounded_axis_result_is_trusted as _bounded_axis_result_is_trusted,
    bounded_gate_axis_ocr,
    depletion_vpl_is_source_plausible as _depletion_vpl_is_source_plausible,
    dual_y_axis_ocr_page as _dual_y_axis_ocr_page,
    needs_bounded_axis_ocr as _needs_bounded_axis_ocr,
    needs_dual_y_axis_ocr as _needs_dual_y_axis_ocr,
    poppler_low_text_page_text,
    plot_box_aspect_implausible as _plot_box_aspect_implausible,
    recalibrate_gate_result,
    refine_oversized_ocr_gate_panel,
    vpl_extrapolated_beyond_ticks as _vpl_extrapolated_beyond_ticks,
)
from . import visible_text

EDGE_TICK_SNAP_MAX_FRACTION = 0.04
MAX_CURVE_LEFT_GAP_FRACTION = 0.055
PANEL_CELL_ALIGNMENT_TOLERANCE_PT = 2.5
PANEL_CELL_CONTAINMENT_TOLERANCE_PT = 3.0
PANEL_CELL_MAX_AREA_MULTIPLIER = 4.0
DUAL_Y_LIGHT_TRACE_THRESHOLD = 190
@dataclass(frozen=True)
class GateChargeResult:
    """One package-native gate-charge chart result.

    Page numbers follow the public chart manifest and are therefore 1-based.
    Pixel coordinates are relative to ``crop_box_pt`` rendered at ``dpi``.
    """

    pdf: str
    panel: ChartPanel
    vpl: float | None
    status: str
    score: float
    trace_source: str
    dpi: int
    crop_box_pt: tuple[float, float, float, float]
    plot_box_px: tuple[int, int, int, int]
    curve_px: tuple[tuple[int, int], ...]
    vpl_y_px: float | None
    y_tick_count: int
    diagnostics: tuple[str, ...] = ()
    x_ticks_px: tuple[tuple[float, float], ...] = ()
    y_ticks_px: tuple[tuple[float, float], ...] = ()
    x_tick_unit: str | None = None
    y_tick_unit: str = "V"
    # gate_charge_grid_anchor: VGS ticks seated on their rules + served check
    y_grid: dict | None = None
    # gate_charge_per_vdd: one curve per VDD/VDS with its bound label
    per_vdd: dict | None = None
    # Qg ticks seated on their rules + the served-axis check of the FINAL
    # x_ticks_px (gate_charge_grid_anchor.check_gate_x_on_grid)
    x_grid: dict | None = None
    # Qg label glyph centres (value, continuous crop px): identity evidence
    # for the served-axis check, never a served pixel
    x_label_ticks_px: tuple[tuple[float, float], ...] = ()
    # gate_charge_plot_box: the input box and what each edge was bound to
    plot_box_binding: dict | None = None
    # gate_charge_table_check: the spec table's Qg typ against the curve read
    # through the served axes (agrees / contradicts / not_evaluable)
    qg_table_check: dict | None = None
    # gate_charge_table_check.plateau_check: the table's Qgs / Qgd against the
    # plateau, run only when it decides an ordinal Qg axis (None: not run)
    qgs_qgd_check: dict | None = None
    # low_confidence ONLY because the VGS axis is bound by rule order; a
    # spec-table Qg agreement verifies it (see _check_served_qg_axis)
    y_pending_table: bool = False

    @property
    def qg_axis_status(self) -> str:
        """``verified``/``failed``/``unverified`` for the served Qg mapping."""
        check = (self.x_grid or {}).get("grid_check") or {}
        return str(check.get("status") or "unverified")

    def to_manifest(self) -> dict[str, object]:
        payload = asdict(self)
        payload["panel"] = asdict(self.panel)
        physical_output_available = self.status == "ok"
        payload["physical_output_available"] = physical_output_available
        # Field gating. Vpl is read through VGS only: it follows ``status``,
        # which already requires the VGS rule check. Curve POINTS are (Qg, VGS)
        # pairs and Qg readings (per-VDD plateau_qg) are Qg values: both need
        # the served Qg axis verified on its rules as well. Unverified is not
        # verified: a Qg axis that could not be checked withholds them too.
        qg_status = self.qg_axis_status
        curve_available = physical_output_available and qg_status == "verified"
        payload["qg_axis_status"] = qg_status
        payload["curve_physical_output_available"] = curve_available
        if not physical_output_available:
            # Keep the candidate on the in-memory result so review overlays can
            # explain a refusal, but never serialize an untrusted scalar or
            # pixel curve that a status-blind consumer could ingest.
            payload["vpl"] = None
            payload["curve_px"] = ()
            payload["vpl_y_px"] = None
        elif not curve_available:
            payload["curve_px"] = ()
        payload["per_vdd"] = _serialize_per_vdd(
            self.per_vdd, physical_output_available, qg_verified=qg_status == "verified"
        )
        return payload


def digitize_gate_charge(
    pdf_path: str | Path,
    *,
    dpi: int = 220,
    finder_dpi: int = 120,
    _errors: list[dict[str, object]] | None = None,
) -> list[GateChargeResult]:
    """Find and digitize every plausible gate-charge chart in ``pdf_path``."""

    pdf = Path(pdf_path).expanduser().resolve()
    if not pdf.exists():
        raise FileNotFoundError(pdf)

    with tempfile.TemporaryDirectory(prefix="dsdig-gate-charge-") as tmp:
        panels, page_text = _discover_gate_panels(pdf, Path(tmp), finder_dpi)

    results: list[GateChargeResult] = []
    # Keep retry OCR panel-local: mutating discovery text can bleed a
    # neighboring normalized axis into a later gate-charge result.
    retry_ocr: dict[int, PageText] = {}
    ocr_attempted = bool(page_text)
    # the spec table's Total Gate Charge rows, parsed once per PDF on demand
    spec_cache: list = []

    def spec_rows():
        if not spec_cache:
            spec_cache.append(_parse_qg_spec_rows(pdf))
        return spec_cache[0]

    # its Qgs / Qgd rows, parsed only when an ordinal axis needs them
    split_cache: list = []

    def split_rows():
        if not split_cache:
            split_cache.append(_parse_charge_split_rows(pdf))
        return split_cache[0]

    with pymupdf.open(pdf) as doc:
        for panel in panels:
            try:
                result = _digitize_panel(pdf, doc, panel, dpi, page_text.get(panel.page))
                if result is not None and _needs_dual_y_axis_ocr(panel, result):
                    bounded_ocr = _dual_y_axis_ocr_page(pdf, doc, panel, result)
                    if bounded_ocr is not None:
                        ocr_result = _digitize_panel(pdf, doc, panel, dpi, bounded_ocr)
                        if ocr_result is not None and (
                            ocr_result.status == "rejected_non_gate"
                            or (
                                ocr_result.y_tick_count >= 3
                                and _vpl_is_plausible(ocr_result.vpl)
                                and ocr_result.x_tick_unit is not None
                            )
                        ):
                            result = replace(
                                ocr_result,
                                diagnostics=tuple(
                                    dict.fromkeys(
                                        (*ocr_result.diagnostics, "axis_ocr_bounded_dual_y")
                                    )
                                ),
                            )
                if result is not None and _needs_bounded_axis_ocr(result):
                    bounded_ocr = bounded_gate_axis_ocr(
                        pdf, doc[panel.page - 1], panel, result
                    )
                    if bounded_ocr is not None:
                        ocr_result = _digitize_panel(
                            pdf, doc, panel, dpi, bounded_ocr
                        )
                        bounded_diagnostics = _bounded_ocr_diagnostics(panel)
                        if _bounded_axis_result_is_trusted(ocr_result):
                            result = replace(
                                ocr_result,
                                diagnostics=tuple(
                                    dict.fromkeys(
                                        (
                                            *ocr_result.diagnostics,
                                            *bounded_diagnostics,
                                        )
                                    )
                                ),
                            )
                        else:
                            recalibrated = recalibrate_gate_result(
                                result, bounded_ocr
                            )
                            if recalibrated is not None:
                                vpl, y_ticks_px, x_tick_unit = recalibrated
                                # OCR label centres identify values only: seat
                                # them on their rules and read Vpl there
                                seated = seat_gate_y_ticks(
                                    _result_crop_gray(doc[panel.page - 1], result),
                                    list(y_ticks_px),
                                    result.plot_box_px,
                                )
                                y_ticks_px = seated.ticks_px
                                vpl = served_value(y_ticks_px, float(result.vpl_y_px))
                                retained_diagnostics = tuple(
                                    item
                                    for item in result.diagnostics
                                    if item not in {
                                        "axis_assumed_0_10",
                                        "axis_inferred_from_regular_grid",
                                        "gate_charge_unit_unresolved",
                                        "vpl_extrapolated_beyond_ticks",
                                        "vpl_outside_expected_range",
                                        "vpl_unresolved",
                                    }
                                    and not item.startswith("y_axis_grid_check_")
                                )
                                diagnostics = tuple(
                                    dict.fromkeys(
                                        (
                                            *retained_diagnostics,
                                            *bounded_diagnostics,
                                            *_recalibrated_vpl_diagnostics(
                                                result, vpl, y_ticks_px, seated.check.status
                                            ),
                                        )
                                    )
                                )
                                result = replace(
                                    result,
                                    vpl=vpl,
                                    status=_gate_status(diagnostics),
                                    y_pending_table=False,
                                    y_tick_count=len(y_ticks_px),
                                    y_ticks_px=y_ticks_px,
                                    x_ticks_px=result.x_ticks_px or carried_x_ticks(ocr_result, result),
                                    x_label_ticks_px=(
                                        result.x_label_ticks_px
                                        if result.x_ticks_px or ocr_result is None
                                        else carried_x_ticks(
                                            replace(ocr_result, x_ticks_px=ocr_result.x_label_ticks_px),
                                            result,
                                        )
                                    ),
                                    x_tick_unit=x_tick_unit,
                                    y_grid=seated.payload(),
                                    diagnostics=diagnostics,
                                )
                if result is not None and result.status in {"axis_assumed", "axis_grid_inferred"} and not (panel.diagram >= 900 and "waveform" in panel.title.lower()):
                    # Raster charts often retain accurate numeric labels that the
                    # native PDF text layer omits.  Retry a provisional axis once
                    # with bounded OCR before deciding that no scalar is safe.
                    if not retry_ocr and not ocr_attempted:
                        retry_ocr.update(
                            {page.page_num: page for page in run_tesseract_page_text(pdf, dpi=200)}
                        )
                        ocr_attempted = True
                    ocr_text = retry_ocr.get(panel.page)
                    if ocr_text is not None:
                        ocr_result = _digitize_panel(pdf, doc, panel, dpi, ocr_text)
                        if ocr_result is not None and (
                            ocr_result.status == "rejected_non_gate"
                            or (
                                ocr_result.y_tick_count >= 3
                                and ocr_result.vpl is not None
                                and _vpl_is_plausible(ocr_result.vpl)
                            )
                        ):
                            result = ocr_result
                if result is not None:
                    result = enforce_curve_provenance(pdf, result)
                    # the Qg mapping that is SERVED, after every retry/replace
                    result = _check_served_qg_axis(doc[panel.page - 1], result, spec_rows, split_rows)
                    # printed labels the bounded OCR column read missed; the
                    # Qg axis is then checked again on what is now served
                    recovered = _recover_missing_axis_labels(pdf, doc[panel.page - 1], result)
                    if recovered is not result:
                        result = _check_served_qg_axis(doc[panel.page - 1], recovered, spec_rows, split_rows)
                    if getattr(result, "per_vdd", None):
                        # per-VDD statuses and values from the FINAL ticks/status
                        result = replace(result, per_vdd=_finalize_per_vdd(result))
                    results.append(result)
                elif _errors is not None:
                    # a finder gate-charge panel never vanishes without a status
                    _errors.append({
                        "kind": "gate_charge",
                        "page": panel.page,
                        "diagram": panel.diagram,
                        "error": "gate-charge digitizer produced no result for this panel",
                    })
            except Exception as error:
                if _errors is None:
                    raise
                _errors.append({
                    "kind": "gate_charge",
                    "page": panel.page,
                    "diagram": panel.diagram,
                    "error": str(error),
                })
        checked = []
        for result in results:
            if result.status != "rejected_non_gate":
                try:
                    reason = definition_caption_reason(doc[result.panel.page - 1], result, results)
                except Exception as error:
                    if _errors is None:
                        raise
                    # unevaluated: dropped with an error, like a panel that raised
                    _errors.append({"kind": "gate_charge", "page": result.panel.page,
                                    "diagram": result.panel.diagram, "error": str(error)})
                    continue
                if reason is not None:
                    rejected = _rejected_non_gate_result(
                        pdf, result.panel, result.dpi, pymupdf.Rect(result.crop_box_pt),
                        result.plot_box_px, [], reason,
                    )
                    result = replace(rejected, y_tick_count=result.y_tick_count)
            checked.append(result)
    return sorted(checked, key=_result_sort_key)


def digitize_gate_charge_fail_closed(
    pdf_path: str | Path,
    *,
    dpi: int = 220,
    finder_dpi: int = 120,
) -> tuple[list[GateChargeResult], list[dict[str, object]]]:
    """Digitize owned panels independently and retain explicit refusals."""

    errors: list[dict[str, object]] = []
    results = digitize_gate_charge(
        pdf_path,
        dpi=dpi,
        finder_dpi=finder_dpi,
        _errors=errors,
    )
    return results, errors


def _discover_gate_panels(
    pdf: Path, out_dir: Path, dpi: int
) -> tuple[list[ChartPanel], dict[int, PageText]]:
    """Use OCR only when normal discovery yields no gate-charge panels."""

    try:
        panels = [
            panel
            for panel in process_pdf(pdf, out_dir, dpi)
            if panel.kind == "gate_charge"
        ]
    except RuntimeError as error:
        if "both bbox text paths returned no words" not in str(error):
            raise
        panels = []
    ocr_by_page: dict[int, PageText] = {}
    if not panels:
        ocr_pages = poppler_low_text_page_text(pdf)
        if ocr_pages:
            panels = [
                panel
                for panel in process_page_texts(pdf, out_dir, dpi, ocr_pages)
                if panel.kind == "gate_charge"
            ]
        if not panels:
            ocr_pages = run_tesseract_page_text(pdf)
        if ocr_pages:
            ocr_by_page = {page.page_num: page for page in ocr_pages}
            panels = panels or [
                panel
                for panel in process_page_texts(pdf, out_dir, dpi, ocr_pages)
                if panel.kind == "gate_charge"
            ]
    return [_detach_transient_panel_artifacts(panel) for panel in panels], ocr_by_page


class _PageWordOverride:
    """Delegate page graphics while exposing injected OCR words to text consumers."""

    def __init__(self, page: pymupdf.Page, page_text: PageText):
        self._page = page
        self.text_source = page_text.text_source
        self._words = [
            (word.x0, word.y0, word.x1, word.y1, word.text)
            for word in page_text.words
        ]

    def get_text(self, option: str, *args, **kwargs):
        if option == "words":
            return self._words
        return visible_text.get(self._page, option, *args, **kwargs)

    def __getattr__(self, name: str):
        return getattr(self._page, name)


def _x_ticks_with_zero(
    ticks: list[tuple[float, float]], panel_rect: pymupdf.Rect
) -> list[tuple[float, float]]:
    """Extrapolate an omitted zero from a short arithmetic x-axis run."""

    ordered = sorted(ticks, key=lambda item: item[1])
    if len(ordered) < 3 or ordered[0][0] <= 0:
        return ordered
    values = np.array([value for value, _x in ordered], dtype=float)
    xs = np.array([x for _value, x in ordered], dtype=float)
    value_steps = np.diff(values)
    x_steps = np.diff(xs)
    if np.any(value_steps <= 0) or np.any(x_steps <= 0):
        return ordered
    value_step = float(np.median(value_steps))
    x_step = float(np.median(x_steps))
    if ordered[0][0] > 1.5 * value_step:
        return ordered
    if np.max(np.abs(value_steps - value_step)) > 0.12 * value_step:
        return ordered
    if np.max(np.abs(x_steps - x_step)) > 0.12 * x_step:
        return ordered
    slope, intercept = np.polyfit(values, xs, 1)
    zero_x = float(intercept)
    if not panel_rect.x0 - 30.0 <= zero_x < xs[0]:
        return ordered
    if xs[0] - zero_x > 1.5 * x_step:
        return ordered
    return [(0.0, zero_x), *ordered]


def _y_ticks_with_zero(
    ticks: list[tuple[float, float]], panel_rect: pymupdf.Rect
) -> list[tuple[float, float]]:
    """Extrapolate one omitted edge zero from a proven arithmetic Y run."""

    ordered = sorted(ticks, key=lambda item: item[1])
    if len(ordered) < 3 or abs(ordered[-1][0]) < 1e-9:
        return ordered
    values = np.asarray([value for value, _y in ordered], dtype=float)
    ys = np.asarray([y for _value, y in ordered], dtype=float)
    value_steps = np.diff(values)
    y_steps = np.diff(ys)
    if np.any(y_steps <= 0):
        return ordered
    value_step = float(np.median(value_steps))
    y_step = float(np.median(y_steps))
    if abs(value_step) < 1e-9 or abs(ordered[-1][0] + value_step) > 0.12 * abs(value_step):
        return ordered
    if np.max(np.abs(value_steps - value_step)) > 0.12 * abs(value_step):
        return ordered
    if np.max(np.abs(y_steps - y_step)) > 0.12 * y_step:
        return ordered
    zero_y = float(ys[-1] + y_step)
    if not ys[-1] < zero_y <= panel_rect.y1 + 12.0:
        return ordered
    return [*ordered, (0.0, zero_y)]


def _detach_transient_panel_artifacts(panel: ChartPanel) -> ChartPanel:
    """Clear finder paths whose temporary output directory will be deleted."""

    return replace(panel, crop_png="")


def _recalibrated_vpl_diagnostics(result, vpl, y_ticks_px, grid_status: str) -> tuple[str, ...]:
    """The value gates of ``_digitize_panel`` on a Vpl re-read through seated
    ticks (``recalibrate_gate_result`` bounds the extrapolation itself)."""
    if vpl is None or not math.isfinite(vpl):
        return ("vpl_unresolved",)
    found = []
    if not (_vpl_is_plausible(vpl) or _depletion_vpl_is_source_plausible(
        vpl, result.vpl_y_px, list(result.curve_px), result.plot_box_px, list(y_ticks_px)
    )):
        found.append("vpl_outside_expected_range")
    if grid_status != "verified":
        found.append(f"y_axis_grid_check_{grid_status}")
    return tuple(found)


def _numeric_label_columns_on_both_sides(text_page, crop_rect, scale, plot_box) -> bool:
    return all(
        len(_local_y_ticks_for_plot(text_page, crop_rect, scale, plot_box, side=side)) >= 2
        for side in ("left", "right")
    )


def _vpl_is_plausible(vpl: float | None) -> bool:
    return vpl is not None and 1.0 <= abs(float(vpl)) <= 12.0


CURVE_CLIPPED_DIAGNOSTIC = "plot_box_clips_source_curve"
# Curve-fidelity findings an axis repair cannot cure.
CURVE_BLOCKING_DIAGNOSTICS = frozenset(
    {"non_monotone_gate_curve", CURVE_CLIPPED_DIAGNOSTIC, "low_trace_confidence", BLEND_DIAGNOSTIC}
)
DUAL_Y_IDENTITY_DIAGNOSTIC = "y_axis_dual_column_identity_unverified"
# no flat plateau stretch was read: Vpl is the mean of a rising segment
VPL_SLOPE_FALLBACK_DIAGNOSTIC = "vpl_from_slope_fallback"
# Every finding that keeps a traced Vpl from "ok"; y_axis_grid_check_* by prefix.
LOW_CONFIDENCE_DIAGNOSTICS = CURVE_BLOCKING_DIAGNOSTICS | {
    "curve_missing_initial_ramp", "curve_missing_axis_origin", BRANCH_HOP_DIAGNOSTIC,
    "vpl_outside_expected_range", "vpl_extrapolated_beyond_ticks", "plot_box_aspect_implausible",
    "y_axis_title_names_drain_not_gate", DUAL_Y_IDENTITY_DIAGNOSTIC, VPL_SLOPE_FALLBACK_DIAGNOSTIC,
}


def _status_blockers(diagnostics) -> set[str]:
    return {
        item for item in diagnostics
        if item in LOW_CONFIDENCE_DIAGNOSTICS or item.startswith("y_axis_grid_check_")
    }


def _gate_status(diagnostics) -> str:
    items = set(diagnostics)
    if items & {"vpl_unresolved", "insufficient_curve_points", "gate_charge_unit_unresolved"}:
        return "unresolved"
    if "axis_assumed_0_10" in items:
        return "axis_assumed"
    if "axis_inferred_from_regular_grid" in items:
        return "axis_grid_inferred"
    return "low_confidence" if _status_blockers(items) else "ok"


def _y_pending_table(diagnostics, y_grid: dict | None) -> bool:
    """The one blocker a spec-table Qg agreement may lift: a VGS axis bound to
    its rules by count and order whose check is unverified (never failed)."""
    return (
        _gate_status(diagnostics) == "low_confidence"
        and _status_blockers(diagnostics) == {"y_axis_grid_check_unverified"}
        and ((y_grid or {}).get("anchoring") or {}).get("binding") == "ordinal_rules"
    )


def _bounded_ocr_diagnostics(panel: ChartPanel) -> tuple[str, ...]:
    title = re.sub(r"\s+", " ", panel.title.lower()).strip()
    dual = ("axis_ocr_bounded_dual_y",) if title == "dynamic input/output characteristics" else ()
    return ("axis_ocr_bounded", *dual)

def find_vpl_result(
    pdf_path: str | Path,
    *,
    dpi: int = 220,
    finder_dpi: int = 120,
) -> GateChargeResult | None:
    """Return the highest-ranked package-native Vpl result, if one exists.

    The numeric compatibility corpus is accepted. Callers that need provenance
    should still retain the result and inspect ``status`` and ``diagnostics``
    rather than reducing it to a scalar.
    """

    results = digitize_gate_charge(pdf_path, dpi=dpi, finder_dpi=finder_dpi)
    return next(
        (result for result in results if result.status == "ok" and result.vpl is not None),
        None,
    )


def _plot_side_of_axis(
    axis_text_page,
    panel_rect: pymupdf.Rect,
    axis_x: float,
) -> str | None:
    """Return which side of the y-axis column owns an evidenced x-tick run."""

    sides: dict[str, list[tuple[float, float]]] = {}
    for side, rect in (
        ("left", pymupdf.Rect(panel_rect.x0, panel_rect.y0, axis_x - 3.0, panel_rect.y1)),
        ("right", pymupdf.Rect(axis_x + 3.0, panel_rect.y0, panel_rect.x1, panel_rect.y1)),
    ):
        if rect.width < 55.0:
            continue
        axis = _best_x_axis_for_panel(axis_text_page, rect)
        if axis is not None and len(axis[0]) >= 3:
            sides[side] = axis[0]
    if len(sides) != 1:
        return None
    return next(iter(sides))


def _digitize_panel(
    pdf: Path,
    doc: pymupdf.Document,
    panel: ChartPanel,
    dpi: int,
    page_text: PageText | None = None,
) -> GateChargeResult | None:
    page_index = panel.page - 1
    if not 0 <= page_index < len(doc):
        return None
    page = doc[page_index]
    text_page = _PageWordOverride(page, page_text) if page_text is not None else page
    panel_rect = pymupdf.Rect(panel.bbox_pt)
    finder_rect = pymupdf.Rect(panel.bbox_pt)
    panel_rect = refine_oversized_ocr_gate_panel(
        panel_rect, panel, page_text, text_page
    )
    expanded_image_rect = _containing_chart_image(page, panel_rect)
    if expanded_image_rect is not None and panel_rect == finder_rect:
        panel_rect = expanded_image_rect
    axis_text_page = text_page
    panel_axis = _best_y_axis_for_panel(text_page, panel_rect)
    if page_text is not None:
        # OCR can be necessary to discover a panel while the PDF's native text
        # layer still owns a better numeric axis.  Prefer that source-backed
        # axis when present instead of letting page-wide discovery OCR replace
        # it wholesale (SUP90140E: OCR found the caption but mixed tick labels
        # from the stacked charts; native text has the complete 10..0 V run).
        native_panel_axis = _best_y_axis_for_panel(page, panel_rect)
        if native_panel_axis is not None and not page_text.text_source.startswith("tesseract_bounded_gate"):
            panel_axis = native_panel_axis
            axis_text_page = page
    panel_y_ticks, axis_x = panel_axis if panel_axis is not None else ([], None)
    panel_y_ticks = _y_ticks_with_zero(panel_y_ticks, panel_rect)
    panel_x_ticks: list[tuple[float, float]] = []
    if panel_y_ticks:
        tick_ys = [y for _value, y in panel_y_ticks]
        if len(tick_ys) >= 3:
            spacing = float(np.median(np.diff(sorted(tick_ys))))
            pad_y = max(9.0, 0.6 * spacing)
            panel_rect.y0 = max(page.rect.y0, min(tick_ys) - pad_y)
            panel_rect.y1 = min(page.rect.y1, max(tick_ys) + pad_y)
        else:
            panel_rect.y0 = max(page.rect.y0, min(panel_rect.y0, min(tick_ys) - 14.0))
            panel_rect.y1 = min(page.rect.y1, max(panel_rect.y1, max(tick_ys) + 14.0))
        if axis_x is not None:
            # A finder bbox spanning two side-by-side charts puts the owned
            # y-axis column nearer the WRONG edge (IRFP4127PBF: Fig 5+6 in one
            # bbox, ticks at 344 pt closer to x1), so proximity alone binds the
            # plot onto the neighbour. Prefer the side that owns an evidenced
            # x-tick run; fall back to edge proximity when neither side does.
            plot_side = _plot_side_of_axis(axis_text_page, panel_rect, axis_x)
            if plot_side is None:
                distance_to_left = abs(axis_x - panel_rect.x0)
                distance_to_right = abs(axis_x - panel_rect.x1)
                plot_side = (
                    "right" if distance_to_left <= distance_to_right else "left"
                )
            if plot_side == "right":
                panel_rect.x0 = max(panel_rect.x0, axis_x + 3.0)
            else:
                panel_rect.x1 = min(panel_rect.x1, axis_x - 3.0)
    panel_x_axis = _best_x_axis_for_panel(axis_text_page, panel_rect)
    if panel_x_axis is not None:
        panel_x_ticks, _axis_y = panel_x_axis
        # Native text and OCR both omit an edge label on some otherwise regular
        # gate-charge axes.  Recover the evidenced zero before the plot box is
        # bound, or the initial rise and Miller plateau can be cropped away.
        panel_x_ticks = _x_ticks_with_zero(panel_x_ticks, panel_rect)
        tick_xs = sorted(x for _value, x in panel_x_ticks)
        spacing = float(np.median(np.diff(tick_xs)))
        pad_x = max(6.0, 0.45 * spacing)
        if axis_x is None:
            panel_rect.x0 = max(page.rect.x0, tick_xs[0] - pad_x)
        # Some charts replace the final numeric tick with the x-axis unit.
        # When the finder panel contains room for another evidenced arithmetic
        # interval, retain that one interval so the terminal rise is not cut at
        # the last printed number. Do not extend when the final label is already
        # at the panel edge.
        right_room = panel_rect.x1 - tick_xs[-1]
        right_pad = 1.15 * spacing if right_room >= 0.75 * spacing else pad_x
        panel_rect.x1 = min(page.rect.x1, tick_xs[-1] + right_pad)

    crop_rect = (panel_rect + (-46, -38, 42, 52)) & page.rect
    crop_rect = _clip_context_at_foreign_text(
        page,
        panel_rect,
        crop_rect,
        panel.diagram,
        caption_owner_rect=finder_rect,
    )
    panel_cell = _enclosing_panel_cell(page, panel_rect)
    if panel_cell is not None:
        panel_rect &= panel_cell
        crop_rect &= panel_cell
    scale = dpi / 72.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=crop_rect, alpha=False)
    crop = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    trace_crops = [_mask_page_text(crop, page, crop_rect, panel_rect, scale)]
    if page_text is not None:
        trace_crops.append(
            _mask_page_text(crop, text_page, crop_rect, panel_rect, scale)
        )

    bx0, by0 = _pdf_to_px(crop_rect, scale, panel_rect.x0, panel_rect.y0)
    bx1, by1 = _pdf_to_px(crop_rect, scale, panel_rect.x1, panel_rect.y1)
    loose_plot_box = (int(round(bx0)), int(round(by0)), int(round(bx1)), int(round(by1)))
    detected_plot_box = _detect_inner_plot_box(crop, loose_plot_box)
    raster_grid = None
    if not panel_x_ticks and not panel_y_ticks:
        candidate_grid = _detect_regular_grid_box(crop, loose_plot_box)
        if candidate_grid is not None and _regular_grid_matches_panel(
            candidate_grid[0],
            detected_plot_box,
            loose_plot_box,
            allow_neighbor_split=_overlapping_image_count(page, pymupdf.Rect(panel.bbox_pt)) >= 2,
        ):
            raster_grid = candidate_grid
    plot_box = raster_grid[0] if raster_grid is not None else detected_plot_box
    plot_box = _bind_plot_box_to_axes(
        plot_box,
        crop_rect,
        scale,
        panel_x_ticks,
        panel_y_ticks,
        crop.size,
        detector_used_fallback=detected_plot_box == loose_plot_box,
    )
    aligned_frame = _detect_aligned_plot_frame(
        np.asarray(crop.convert("L")), loose_plot_box
    )
    if aligned_frame is not None and _aligned_frame_improves_axis_binding(
        aligned_frame,
        plot_box,
        crop_rect,
        scale,
        panel_x_ticks,
        panel_y_ticks,
    ):
        plot_box = aligned_frame
    plot_rect = pymupdf.Rect(
        crop_rect.x0 + plot_box[0] / scale,
        crop_rect.y0 + plot_box[1] / scale,
        crop_rect.x0 + plot_box[2] / scale,
        crop_rect.y0 + plot_box[3] / scale,
    )
    tight_context = _text_near_rect(text_page, plot_rect, pad=12.0)
    broad_context = _text_near_rect(text_page, plot_rect, pad=60.0)
    local_non_gate_reason = _strong_local_non_gate_reason(tight_context)
    if local_non_gate_reason is not None:
        return _rejected_non_gate_result(
            pdf, panel, dpi, crop_rect, plot_box, panel_y_ticks, local_non_gate_reason
        )
    non_gate_reason = _non_gate_plot_reason(tight_context, broad_context)
    mixed_gate_context = (
        non_gate_reason is not None
        and non_gate_reason != "spec_table"
        and _has_gate_charge_evidence(broad_context)
    )
    if non_gate_reason is not None and not mixed_gate_context:
        return _rejected_non_gate_result(
            pdf, panel, dpi, crop_rect, plot_box, panel_y_ticks, non_gate_reason
        )
    local_y_ticks = _local_y_ticks_for_plot(
        axis_text_page, crop_rect, scale, plot_box
    )
    if len(local_y_ticks) < 2:
        local_y_ticks = panel_y_ticks
    local_y_ticks = _y_ticks_with_zero(local_y_ticks, panel_rect)
    local_y_ticks = _drop_glyph_offset_tick(local_y_ticks)
    # Dual-y charts: the nearer label column can be the VDS axis. Its printed
    # title says so (NTMFS4C020NT1G: "VDS, DRAIN-TO-SOURCE VOLTAGE" beside the
    # 0..18 column read as VGS). The VGS axis is then the column on the other
    # side, taken only when ITS title names the gate; otherwise the chart is
    # never "ok" on a VGS line read off the drain axis.
    y_axis_identity, y_axis_side = _y_axis_side_and_identity(
        axis_text_page, crop_rect, scale, plot_box, local_y_ticks
    )
    y_axis_rebound = False
    if y_axis_identity == "contradicted" and y_axis_side in {"left", "right"}:
        other_side = "right" if y_axis_side == "left" else "left"
        other_ticks = _local_y_ticks_for_plot(
            axis_text_page, crop_rect, scale, plot_box, side=other_side
        )
        if len(other_ticks) >= 2:
            other_identity, _side = _y_axis_side_and_identity(
                axis_text_page, crop_rect, scale, plot_box, other_ticks
            )
            if other_identity == "consistent":
                local_y_ticks = _drop_glyph_offset_tick(
                    _y_ticks_with_zero(other_ticks, panel_rect)
                )
                y_axis_identity, y_axis_rebound = "consistent", True
    y_grid: GateAxisGrid | None = None
    x_grid: GateAxisGrid | None = None
    crop_gray = np.asarray(crop.convert("L"))
    # Both axes: the labels identify values; the lines values are read
    # through are taken from the rules they name, and checked where served.
    y_label_ticks_px = (
        [(float(value), float((y - crop_rect.y0) * scale)) for value, y in local_y_ticks]
        if len(local_y_ticks) >= 2 else []
    )
    x_label_ticks_px = tuple(
        (float(value), float((x - crop_rect.x0) * scale)) for value, x in panel_x_ticks
    ) if len(panel_x_ticks) >= 2 else ()

    def seat_axes(box):
        return (
            seat_gate_y_ticks(crop_gray, y_label_ticks_px, box) if y_label_ticks_px else None,
            seat_gate_x_ticks(crop_gray, list(x_label_ticks_px), box) if x_label_ticks_px else None,
        )

    y_grid, x_grid = seat_axes(plot_box)
    # The served box must agree with the rules the served ticks sit on: a box
    # bound to label glyphs or a neighbouring chart (FDP020N06B-F102 p4) puts
    # every box-relative gate on the wrong frame.
    rebound_box, plot_box_binding = _bind_plot_box_to_rules(
        crop_gray,
        plot_box,
        y_ticks_px=y_grid.ticks_px if y_grid is not None and y_grid.anchored else None,
        x_ticks_px=x_grid.ticks_px if x_grid is not None and x_grid.anchored else None,
    )
    if rebound_box != plot_box:
        plot_box = rebound_box
        y_grid, x_grid = seat_axes(plot_box)
    if y_grid is not None:
        local_y_ticks = [
            (value, crop_rect.y0 + px / scale) for value, px in y_grid.ticks_px
        ]
    axis_grid_inferred = False
    if len(local_y_ticks) < 2 and raster_grid is not None:
        grid_ys = raster_grid[1]
        intervals = len(grid_ys) - 1
        if 2 <= intervals <= 12:
            v_max = float(intervals * (2 if intervals <= 5 else 1))
            local_y_ticks = [
                (v_max * (intervals - index) / intervals, crop_rect.y0 + y / scale)
                for index, y in enumerate(grid_ys)
            ]
            axis_grid_inferred = True
    measured_y_tick_count = len(local_y_ticks)
    axis_assumed = measured_y_tick_count < 2
    if axis_assumed:
        _x0, y0, _x1, y1 = plot_box
        local_y_ticks = [
            (10.0, crop_rect.y0 + y0 / scale),
            (0.0, crop_rect.y0 + y1 / scale),
        ]

    bounded_dual_y_trace = _uses_bounded_dual_y_trace(panel, page_text)
    raster_candidates = [
        _smooth_polyline(_trace_gate_curve(trace_crop, plot_box))
        for trace_crop in trace_crops
    ]
    if bounded_dual_y_trace:
        # Add panel-local light-ink and monotone VGS candidates.
        raster_candidates.extend(
            _smooth_polyline(
                _trace_gate_curve(
                    trace_crop,
                    plot_box,
                    gray_threshold=DUAL_Y_LIGHT_TRACE_THRESHOLD,
                )
            )
            for trace_crop in trace_crops
        )
        raster_candidates.extend(
            _smooth_polyline(_trace_monotone_upper_gate_curve(trace_crop, plot_box))
            for trace_crop in trace_crops
        )
        raster_curve = _select_dual_y_raster_curve(
            raster_candidates, plot_box, crop.height, crop.width
        )
    else:
        raster_curve = max(raster_candidates, key=lambda curve: _score_curve_in_plot(curve, plot_box), default=[])
    vector_curve = _smooth_polyline(
        _trace_vector_gate_curve(page, crop_rect, scale, plot_box), stride=1
    )
    choices = [
        (
            raster_curve,
            "raster",
            _curve_score(raster_curve, crop.height, crop.width),
            _score_curve_in_plot(raster_curve, plot_box),
        ),
        (
            vector_curve,
            "vector",
            _curve_score(vector_curve, crop.height, crop.width),
            _score_curve_in_plot(vector_curve, plot_box),
        ),
    ]
    # Preserve the established raster-vs-vector selection ordering, but judge
    # the selected curve's confidence against the calibrated plot rather than
    # unrelated context padding around it.
    complete_choices = [choice for choice in choices if not _curve_missing_initial_ramp(choice[0], plot_box)]
    curve, trace_source, _selection_score, trace_score = max(complete_choices or choices, key=lambda choice: choice[2])
    if (
        trace_source == "raster"
        and bounded_dual_y_trace
    ):
        curve = _repair_narrow_plateau_branch_excursion(curve, plot_box)
        curve = _trim_dual_y_terminal_branch_switch(curve, plot_box)
        curve = _trim_dual_y_terminal_grid_capture(curve, plot_box)
    curve = _trim_terminal_flat_grid_capture(curve, plot_box)
    curve = _trim_after_upper_axis_reach(curve, plot_box)
    curve = _trim_terminal_branch_hop(curve, plot_box)
    curve, branch_cut_short = cut_at_branch_hop(curve, plot_box)
    trace_gray = np.asarray(trace_crops[0].convert("L"))
    per_vdd_analysis, per_vdd_error = None, None
    legacy_rule = "unchanged"
    traced_curve = curve
    try:
        # Separate the panel's source curves (one per VDD/VDS). A legacy trace
        # that runs between two of them is replaced by the leftmost one
        # (lowest VDD by physics): a real stroke, chosen without a label.
        per_vdd_analysis = _analyse_per_vdd(
            page, crop_rect, scale, plot_box, trace_crops[0], curve,
            lambda c: _trim_like_legacy(c, plot_box), gate_ink_mask,
        )
        if per_vdd_analysis.separated and _legacy_per_vdd_fit(per_vdd_analysis, curve)[1] == "off_curve":
            pre_blend = (
                served_curve_blend(page, crop_rect, scale, plot_box, curve)
                if vector_curve and trace_source == "vector" else None
            )
            if pre_blend is not None and pre_blend.blended:
                legacy_rule = "blend_replaced_by_leftmost_curve"
            elif _per_vdd_plateau_shared(per_vdd_analysis, plot_box):
                # switches strokes after a shared plateau: same Vpl, real curve
                legacy_rule = "switching_trace_replaced_by_leftmost_curve"
            else:
                legacy_rule = "legacy_curve_switches_source_curves"
            if legacy_rule.endswith("leftmost_curve"):
                index = _lowest_per_vdd_curve(per_vdd_analysis)
                curve = per_vdd_analysis.curves[index]
                branch_cut_short = per_vdd_analysis.cut_short[index]
    except Exception as error:  # never lets the new block cost the legacy result
        per_vdd_error = f"per_vdd_error:{type(error).__name__}:{error}"[:200]
    # A switching trace replaced under a shared plateau keeps the plateau it
    # was read on: same plateau, so the served Vpl must not move.
    vpl, vpl_y_px, vpl_from_slope = _estimate_vpl_from_curve(
        traced_curve if legacy_rule.startswith("switching") else curve,
        panel, crop_rect, scale, plot_box, local_y_ticks,
    )
    if vpl is not None and not math.isfinite(vpl):
        vpl = None

    diagnostics: list[str] = []
    if vpl_from_slope:  # also with vpl None: a recalibration re-reads vpl_y_px
        diagnostics.append(VPL_SLOPE_FALLBACK_DIAGNOSTIC)
    # local_y_ticks are page points; curve and vpl_y_px are crop pixels
    vpl_expected_for_source = _vpl_is_plausible(vpl) or _depletion_vpl_is_source_plausible(
        vpl, vpl_y_px, curve, plot_box,
        [(value, (y - crop_rect.y0) * scale) for value, y in local_y_ticks],
    )
    low_trace_confidence = trace_score <= -1e8
    missing_initial_ramp = _curve_missing_initial_ramp(curve, plot_box)
    missing_axis_origin = (
        bounded_dual_y_trace and not _curve_starts_at_axis_origin(curve, plot_box)
    ) or bool(panel_x_ticks and min(value for value, _x in panel_x_ticks) > 0.0)
    # VGS(Qg) never falls, on any gate-charge chart. The coarse check used to
    # run only on the bounded-OCR dual-y path, so an ordinary VGS+VDS chart
    # whose raster trace left the VGS plateau for the falling VDS stroke
    # (STN1NF20 p7: 5.1 V -> 0.15 V after the crossing) was served "ok".
    # Too few points/bins to evaluate is non-monotone here (fail closed).
    non_monotone_gate_curve = not _gate_curve_is_monotone(curve, plot_box)
    # The box ended at an interior rule and cut the served curve (AP80N08D:
    # box top on the 8 V line, frame and stroke continue to 10 V).
    clipped_curve = _curve_clipped_by_plot_box(
        np.asarray(trace_crops[0].convert("L")), curve, plot_box, aligned_frame
    )
    # A trace between two source strokes (the median of a multi-curve vector
    # component) is on neither curve: never served (IPB180N04S4 Figure 15).
    # Applies to traces the vector tracer produced (its per-column median is
    # the blending mechanism). A raster trace is not measured against vector
    # strokes: FDP16AN08A0 draws each thick curve as an outlined shape, and
    # its correct centre-of-band raster trace sits 2-3 px from both outlines.
    blend = (
        served_curve_blend(page, crop_rect, scale, plot_box, curve)
        if vector_curve and trace_source == "vector"
        else None
    )
    blended_trace = blend is not None and blend.blended
    if blended_trace:
        diagnostics.append(BLEND_DIAGNOSTIC)
    if len(curve) < 20:
        diagnostics.append("insufficient_curve_points")
    elif low_trace_confidence:
        diagnostics.append("low_trace_confidence")
    if missing_initial_ramp:
        diagnostics.append("curve_missing_initial_ramp")
    if missing_axis_origin:
        diagnostics.append("curve_missing_axis_origin")
    if non_monotone_gate_curve:
        diagnostics.append("non_monotone_gate_curve")
    if clipped_curve:
        diagnostics.append(CURVE_CLIPPED_DIAGNOSTIC)
    if branch_cut_short:
        diagnostics.append(BRANCH_HOP_DIAGNOSTIC)
    if axis_assumed:
        diagnostics.append("axis_assumed_0_10")
    elif axis_grid_inferred:
        diagnostics.append("axis_inferred_from_regular_grid")
    if vpl is None:
        diagnostics.append("vpl_unresolved")
    elif not vpl_expected_for_source:
        diagnostics.append("vpl_outside_expected_range")
    # A plateau read BELOW the lowest tick or ABOVE the highest is not measured, it is
    # extrapolated off the end of the calibration. SUP90140E is the case: two ticks
    # (2 V, 20 V) spanning 48% of a 1471 px plot box, plateau pixel 318 px past the
    # lower anchor, answer 28.6 V for a part whose gate never leaves +-20 V.
    extrapolated_vpl = _vpl_extrapolated_beyond_ticks(
        vpl_y_px, local_y_ticks, crop_rect, scale
    )
    if extrapolated_vpl:
        diagnostics.append("vpl_extrapolated_beyond_ticks")
    # Checked even when vpl is None: a frame bound across stacked panels is wrong
    # whether or not a plateau came out of it, and saying so is how the finder defect
    # becomes visible instead of being inferred from a strange number.
    implausible_box = _plot_box_aspect_implausible(plot_box)
    if implausible_box:
        diagnostics.append("plot_box_aspect_implausible")
    # Unevaluable is not a pass: a VGS line that misses its rules, or that
    # could not be checked against them, does not make an "ok" Vpl.
    if y_grid is not None and y_grid.check.status != "verified":
        diagnostics.append(f"y_axis_grid_check_{y_grid.check.status}")
    if y_axis_identity == "contradicted":
        diagnostics.append("y_axis_title_names_drain_not_gate")
    elif y_axis_identity != "consistent" and _numeric_label_columns_on_both_sides(
        axis_text_page, crop_rect, scale, plot_box
    ):
        # Dual-y: the nearer column wins, and a VDS column can be the nearer
        # one. Without a gate title beside it, which column is VGS is unknown.
        diagnostics.append(DUAL_Y_IDENTITY_DIAGNOSTIC)
    if y_axis_rebound:
        diagnostics.append("y_axis_rebound_to_gate_titled_column")

    score = trace_score + min(4.0, 0.45 * measured_y_tick_count)
    score += _title_score(panel)
    if vpl is None:
        score -= 30.0
    elif not _vpl_is_plausible(vpl):
        score -= 12.0

    # A status is a provenance claim: every computed finding that blocks "ok"
    # (SUP90140E: 28.6 V "ok" next to vpl_outside_expected_range) is in
    # LOW_CONFIDENCE_DIAGNOSTICS, and one function maps them to the status.
    status = _gate_status(diagnostics)
    y_pending_table = _y_pending_table(diagnostics, None if y_grid is None else y_grid.payload())
    x_tick_unit = _gate_charge_unit(broad_context)
    if x_tick_unit is None:
        diagnostics.append("gate_charge_unit_unresolved")
        status = _gate_status(diagnostics)
    # An axis seated on its rules is served at those rules. Only an axis with
    # no rule binding keeps the legacy label run stretched onto the box edges
    # (RJK1001DPP-A0#T2: that stretch put the Qg origin 16.6 px off its rule),
    # and the served-axis check then reports it unverified.
    if x_grid is not None and x_grid.anchored:
        x_ticks_px = tuple(x_grid.ticks_px)
    else:
        x_ticks_px = _snap_tick_coordinates_to_plot(
            tuple(
            (float(value), float((x - crop_rect.x0) * scale)) for value, x in panel_x_ticks
            ),
            plot_box[0],
            plot_box[2],
        )
    if y_grid is not None and y_grid.anchored and not (axis_assumed or axis_grid_inferred):
        y_ticks_px = tuple(y_grid.ticks_px)
    else:
        y_ticks_px = _snap_tick_coordinates_to_plot(
            tuple(
            (float(value), float((y - crop_rect.y0) * scale)) for value, y in local_y_ticks
            ),
            plot_box[1],
            plot_box[3],
        )
    result = GateChargeResult(
        pdf=str(pdf),
        panel=panel,
        vpl=vpl,
        status=status,
        score=round(score, 6),
        trace_source=trace_source,
        dpi=dpi,
        crop_box_pt=tuple(float(value) for value in crop_rect),
        plot_box_px=plot_box,
        curve_px=tuple(curve),
        vpl_y_px=vpl_y_px,
        y_tick_count=measured_y_tick_count,
        diagnostics=tuple(diagnostics),
        x_ticks_px=x_ticks_px,
        y_ticks_px=y_ticks_px,
        x_tick_unit=x_tick_unit,
        y_grid=None if y_grid is None else y_grid.payload(),
        x_grid=None if x_grid is None else x_grid.payload(),
        x_label_ticks_px=tuple(x_label_ticks_px),
        plot_box_binding=plot_box_binding,
        y_pending_table=y_pending_table,
        per_vdd=_build_per_vdd(
            per_vdd_analysis, per_vdd_error, legacy_curve=curve, legacy_vpl_y_px=vpl_y_px,
            legacy_rule=legacy_rule, text_page=text_page, rect=crop_rect, scale=scale,
            plot_box=plot_box, gates=lambda c, cut: _per_vdd_curve_gates(
                c, cut, plot_box=plot_box, gray=trace_gray, frame=aligned_frame,
                monotone=_gate_curve_is_monotone, missing_ramp=_curve_missing_initial_ramp,
                clipped=_curve_clipped_by_plot_box,
            ),
        ),
    )
    if non_gate_reason is not None and mixed_gate_context and (
        low_trace_confidence or not _vpl_is_plausible(vpl)
    ):
        return replace(
            result,
            vpl=None,
            status="unresolved",
            score=round(score - 30.0, 6),
            vpl_y_px=None,
            diagnostics=tuple(
                dict.fromkeys(
                    (*diagnostics, f"ambiguous_neighbor:{non_gate_reason}", "vpl_unresolved")
                )
            ),
        )
    return result


def _check_served_qg_axis(
    page: pymupdf.Page, result: GateChargeResult, spec_rows=None, split_rows=None,
) -> GateChargeResult:
    """Check the FINAL served Qg ticks on their rules, and against the spec table.

    Grid check (tri-state, never a pass by default): no unit, fewer than two
    served ticks, no label evidence, or no rule binding are ``unverified``; a
    served tick off its rule beyond tolerance is ``failed``. It replaces the
    verdict computed while the panel was seated: a retry may have replaced or
    carried the ticks since.

    Table check (``gate_charge_table_check``): the curve drawn for the table's
    VDD/VDS, read at the table's VGS through the served axes, against the
    table's Qg typ. It is the deciding evidence ONLY for an axis bound to its
    rules by count and order (``ordinal_rules``, when the labels do not
    register on one grid) whose check is unverified: agreement verifies it
    (both axes it read through). A failed check (a served tick off its rule)
    is never lifted. On an axis the grid check verified it
    is recorded, not applied: on Fab's verified charts the table and the
    printed curve disagree by more than the tolerance on ~11 % of charts
    (up to 19 %, FDPF55N06), so it cannot overrule the rules.

    Plateau check (``gate_charge_table_check.plateau_check``): run only for an
    ordinal axis whose Qg check is unverified. The plateau's start and length
    on the same curve against the table's Qgs / Qgd; agreement verifies the
    axis when the Qg typ is unevaluable or off by at most
    ``PLATEAU_MAX_QG_REL`` (an ordinal binding fails in whole steps, far
    beyond that; the residue is the datasheet's typ vs its own curve).
    """
    if not isinstance(result, GateChargeResult) or result.status == "rejected_non_gate":
        return result
    previous = dict(result.x_grid or {})
    if result.x_tick_unit is None:
        check = GridCheck("unverified", "Qg: gate-charge unit unresolved", None, ())
    elif len(result.x_ticks_px) < 2 or len(result.x_label_ticks_px) < 2:
        check = GridCheck("unverified", "Qg: fewer than 2 labelled Qg ticks", None, ())
    else:
        try:
            gray = _result_crop_luma(page, result)
        except Exception as exc:  # unevaluable is not a pass
            check = GridCheck("unverified", f"Qg: crop not renderable: {exc}"[:200], None, ())
        else:
            check = check_gate_x_on_grid(
                gray, result.x_ticks_px, result.x_label_ticks_px, result.plot_box_px
            )
    try:
        rows = spec_rows() if callable(spec_rows) else _parse_qg_spec_rows(result.pdf)
    except Exception as exc:  # unevaluable is not a pass
        table = _TableCheck("not_evaluable", f"spec table unreadable: {type(exc).__name__}: {exc}"[:200])
    else:
        table = _table_check(
            rows, per_vdd=result.per_vdd, legacy_curve=result.curve_px,
            x_ticks=result.x_ticks_px, y_ticks=result.y_ticks_px,
        ) if result.x_tick_unit is not None else _TableCheck("not_evaluable", "Qg unit unresolved")
    # only an unverified check may be lifted: a failed one is a Qg rule missed
    x_pending_table = (
        (previous.get("anchoring") or {}).get("binding") == "ordinal_rules"
        and check.status == "unverified"
    )
    grid_payload = check.payload()
    plateau = None
    if x_pending_table and table.status != "agrees":
        try:
            qg_rows = spec_rows() if callable(spec_rows) else _parse_qg_spec_rows(result.pdf)
            splits = split_rows() if callable(split_rows) else _parse_charge_split_rows(result.pdf)
        except Exception as exc:  # unevaluable is not a pass
            plateau = _PlateauCheck("not_evaluable", f"spec table unreadable: {type(exc).__name__}: {exc}"[:200])
        else:
            plateau = _plateau_check(
                splits, qg_rows, table, per_vdd=result.per_vdd, legacy_curve=result.curve_px,
                x_ticks=result.x_ticks_px, y_ticks=result.y_ticks_px,
            )
    qg_within_band = table.status == "not_evaluable" or (
        table.status == "contradicts" and table.delta_rel is not None
        and abs(table.delta_rel) <= _PLATEAU_MAX_QG_REL
    )
    plateau_confirms = plateau is not None and plateau.status == "agrees" and qg_within_band
    if x_pending_table:
        if plateau_confirms:
            grid_payload = {
                **grid_payload,
                "status": "verified",
                "reason": "Qg: labels bound in order to their rules "
                f"({(previous.get('anchoring') or {}).get('note')}); confirmed by the spec "
                f"table's Qgs/Qgd: {plateau.reason}; Qg {table.status}: {table.reason}",
                "method": "ordinal_rules+table_qgs_qgd",
            }
        elif table.status == "agrees":
            grid_payload = {
                **grid_payload,
                "status": "verified",
                "reason": "Qg: labels bound in order to their rules "
                f"({(previous.get('anchoring') or {}).get('note')}); confirmed by the spec "
                f"table: {table.reason}",
                "method": "ordinal_rules+table_qg",
            }
        else:
            plateau_note = "" if plateau is None else (
                f"; Qgs/Qgd {plateau.status}: {plateau.reason}"
                + ("" if plateau.status != "agrees" or qg_within_band
                   else f" (Qg off by more than {_PLATEAU_MAX_QG_REL:.0%})")
            )
            grid_payload = {
                **grid_payload,
                "reason": f"{grid_payload.get('reason')}; ordinal rule binding not confirmed "
                f"by the spec table ({table.status}: {table.reason}){plateau_note}",
            }
    x_grid = {
        "anchoring": previous.get("anchoring"),
        "anchor_attempt": previous.get("anchor_attempt"),
        "anchor_error": previous.get("anchor_error"),
        "grid_check": grid_payload,
    }
    diagnostics = tuple(
        d for d in result.diagnostics
        if not d.startswith(("x_axis_grid_check_", "qg_table_check_", "qgs_qgd_check_"))
    )
    if grid_payload["status"] != "verified":
        diagnostics = (*diagnostics, f"x_axis_grid_check_{grid_payload['status']}")
    diagnostics = (*diagnostics, f"qg_table_check_{table.status}")
    changes = {"x_grid": x_grid, "diagnostics": diagnostics, "qg_table_check": table.payload()}
    if plateau is not None:
        changes["diagnostics"] = (*changes["diagnostics"], f"qgs_qgd_check_{plateau.status}")
        changes["qgs_qgd_check"] = plateau.payload()
    # A VGS axis bound by rule order is verified by the same table agreement
    # (the reading went through it); if that was the only blocker, the chart
    # is served.
    y_grid = dict(result.y_grid or {})
    y_check = dict(y_grid.get("grid_check") or {})
    # an unverified check only: a failed one is a VGS line off its rules
    if (
        result.y_pending_table and y_check.get("status") == "unverified"
        and (table.status == "agrees" or plateau_confirms) and grid_payload["status"] == "verified"
    ):
        y_check.update(
            status="verified",
            method="ordinal_rules+table_qg" if table.status == "agrees" else "ordinal_rules+table_qgs_qgd",
            reason="VGS: labels bound in order to their rules; confirmed by the spec table: "
            + (table.reason if table.status == "agrees" else plateau.reason),
        )
        y_grid["grid_check"] = y_check
        changes["y_grid"] = y_grid
        changes["diagnostics"] = tuple(
            d for d in changes["diagnostics"] if d != "y_axis_grid_check_unverified"
        )
        if result.status == "low_confidence":
            changes["status"] = "ok"
    return replace(result, **changes)


def _recover_missing_axis_labels(pdf, page: pymupdf.Page, result, *, ocr=None):
    """Bounded-OCR axes: add printed labels the column read missed (see
    ``gate_axis_label_recovery``). Only an axis already verified on its rules
    is touched, and the augmented axis replaces it only if it seats on its
    rules and verifies again with every previously served value kept.
    """
    if (
        not isinstance(result, GateChargeResult)
        or result.status == "rejected_non_gate"
        or "axis_ocr_bounded" not in result.diagnostics
    ):
        return result
    try:
        gray = _result_crop_luma(page, result)
    except Exception:  # unevaluable: leave the axes as served
        return result
    reader = ocr or page_label_ocr(pdf, result.panel.page)
    changes: dict[str, object] = {}
    for orientation in ("y", "x"):
        grid = (result.y_grid if orientation == "y" else result.x_grid) or {}
        check = grid.get("grid_check") or {}
        served = tuple(result.y_ticks_px if orientation == "y" else result.x_ticks_px)
        if check.get("status") != "verified" or len(served) < 2:
            continue
        labels = [(float(t["value"]), float(t["label_px"]) + 0.5) for t in check.get("ticks") or ()]
        if orientation == "y" and (
            result.vpl is None or result.vpl_y_px is None
            or abs(served_value(served, float(result.vpl_y_px)) - float(result.vpl)) > 1e-6
        ):
            continue  # Vpl not read through these ticks: do not move them
        try:
            recovery = recover_axis_labels(
                gray, orientation=orientation, served_px=served, label_px=labels,
                plot_box=result.plot_box_px, crop_box_pt=result.crop_box_pt,
                scale=result.dpi / 72.0, tol_px=float(check.get("tolerance_px") or 1.5), ocr=reader,
            )
        except (OSError, RuntimeError, ValueError):
            continue  # an OCR failure recovers nothing
        if recovery is None or not recovery.labels_px:
            continue
        augmented = sorted([*labels, *recovery.labels_px], key=lambda t: t[1])
        seat = seat_gate_y_ticks if orientation == "y" else seat_gate_x_ticks
        seated = seat(gray, augmented, result.plot_box_px)
        wanted = {round(v, 9) for v, _ in served} | {round(v, 9) for v, _ in recovery.labels_px}
        if not (
            seated.anchored and seated.check.status == "verified"
            and {round(v, 9) for v, _ in seated.ticks_px} == wanted
        ):
            continue
        payload = seated.payload()
        payload["anchoring"] = {**(payload["anchoring"] or {}), "recovered_labels": recovery.record}
        ticks = tuple(sorted(seated.ticks_px, key=lambda t: t[1]))
        if orientation == "y":
            changes.update(
                y_ticks_px=ticks, y_grid=payload, y_tick_count=len(ticks),
                vpl=served_value(ticks, float(result.vpl_y_px)),
            )
        else:
            changes.update(
                x_ticks_px=tuple(sorted(seated.ticks_px)), x_grid=payload,
                x_label_ticks_px=tuple(sorted(augmented)),
            )
    return replace(result, **changes) if changes else result


def _trim_like_legacy(curve, plot_box):
    """The legacy trace's trim chain, for one separated source curve."""
    curve = _trim_terminal_flat_grid_capture(curve, plot_box)
    curve = _trim_after_upper_axis_reach(curve, plot_box)
    curve = _trim_terminal_branch_hop(curve, plot_box)
    return cut_at_branch_hop(curve, plot_box)


def _result_crop_gray(page: pymupdf.Page, result: GateChargeResult) -> np.ndarray:
    """The result's crop, re-rendered exactly as _digitize_panel rendered it."""
    scale = result.dpi / 72.0
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), clip=pymupdf.Rect(result.crop_box_pt), alpha=False
    )
    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    return rgb[:, :, :3].mean(axis=2).astype(np.uint8)


def _result_crop_luma(page: pymupdf.Page, result: GateChargeResult) -> np.ndarray:
    """The result's crop in the SAME grey the panel was seated on (PIL "L").

    ``_result_crop_gray`` averages RGB; on an anti-aliased hairline that moves
    a rule centre by ~0.1 px, enough to flip a check seated at 1.4 px to a
    1.6 px fail (NVTFS4C08NTWG p4, the 18 nC rule).
    """
    scale = result.dpi / 72.0
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), clip=pymupdf.Rect(result.crop_box_pt), alpha=False
    )
    return np.asarray(Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L"))


def _strong_local_non_gate_reason(tight_context: str) -> str | None:
    """Return a terminal local plot identity that a remote gate caption cannot override."""

    tight = re.sub(r"\s+", " ", tight_context.lower())
    if "power dissipation" in tight and (
        "case temperature" in tight or "safe operating area" in tight
    ):
        return "power_dissipation"
    if "safe operating area" in tight and (
        "drain current" in tight or "drain-source voltage" in tight
    ):
        return "safe_operating_area"
    if "gate charge waveform" in tight and re.search(r"\b(?:qgd|qgs)\b|test circuit|switching time", tight):
        return "gate_charge_definition"
    return None


def _rejected_non_gate_result(
    pdf: Path,
    panel: ChartPanel,
    dpi: int,
    crop_rect: pymupdf.Rect,
    plot_box: tuple[int, int, int, int],
    panel_y_ticks: list[tuple[float, float]],
    reason: str,
) -> GateChargeResult:
    return GateChargeResult(
        pdf=str(pdf),
        panel=panel,
        vpl=None,
        status="rejected_non_gate",
        score=-1e9,
        trace_source="none",
        dpi=dpi,
        crop_box_pt=tuple(float(value) for value in crop_rect),
        plot_box_px=plot_box,
        curve_px=(),
        vpl_y_px=None,
        y_tick_count=len(panel_y_ticks),
        diagnostics=(f"non_gate_plot:{reason}",),
    )


def _gate_charge_unit(context: str) -> str | None:
    """Return the locally evidenced charge unit without assuming nC."""

    return gate_charge_unit(context)


def _score_curve_in_plot(
    curve: list[tuple[int, int]], plot_box: tuple[int, int, int, int]
) -> float:
    """Score crop-coordinate points against the calibrated plot, not context padding."""

    x0, y0, x1, y1 = plot_box
    local = [(x - x0, y - y0) for x, y in curve]
    return _curve_score(local, max(1, y1 - y0 + 1), max(1, x1 - x0 + 1))


def _curve_missing_initial_ramp(
    curve: list[tuple[int, int]], plot_box: tuple[int, int, int, int]
) -> bool:
    """Refuse a gate-charge trace whose first source point starts too far inboard."""

    if not curve:
        return True
    x0, _y0, x1, _y1 = plot_box
    width = max(1, x1 - x0)
    return curve[0][0] - x0 > MAX_CURVE_LEFT_GAP_FRACTION * width






def _uses_bounded_dual_y_trace(
    panel: ChartPanel, page_text: PageText | None
) -> bool:
    """Limit the light-stroke trace path to the owned Toshiba OCR retry."""

    return (
        page_text is not None
        and page_text.text_source.startswith("tesseract")
        and panel.diagram < 900
        and re.sub(r"\s+", " ", panel.title.lower()).strip()
        == "dynamic input/output characteristics"
    )






def _curve_starts_at_axis_origin(
    curve: list[tuple[int, int]], plot_box: tuple[int, int, int, int]
) -> bool:
    """Require Qg=0 to meet the right-axis VGS=0 origin."""

    if not curve:
        return False
    x0, _y0, x1, y1 = plot_box
    width = max(1, x1 - x0)
    height = max(1, y1 - _y0)
    start_x, start_y = curve[0]
    return (
        start_x - x0 <= MAX_CURVE_LEFT_GAP_FRACTION * width
        and y1 - start_y <= 0.04 * height
    )


def _select_dual_y_raster_curve(
    curves: list[list[tuple[int, int]]],
    plot_box: tuple[int, int, int, int],
    height: int,
    width: int,
) -> list[tuple[int, int]]:
    """Prefer the source-owned VGS branch proven to start at Qg=VGS=0."""

    owned = [curve for curve in curves if _curve_starts_at_axis_origin(curve, plot_box)]
    candidates = [
        curve for curve in owned if _gate_curve_is_monotone(curve, plot_box)
    ] or owned or curves
    # A candidate with a wide interior x gap has no ink evidence across it, and
    # the Vpl estimator would read the plateau off the straight line bridging
    # the gap. TJ40S04M3L p6 Fig 8.10: the monotone-upper trace skips the whole
    # Miller plateau (crop x 334..418 of a 468 px plot) and served -3.82 V from
    # that bridge. It only won after the branch follower (cbe5da9) correctly
    # ended the ordinary trace at its own VDD branch's top (x 702, not the
    # neighbour's 735), which cost that trace 0.45 in span score. Prefer
    # candidates whose ink is continuous; the score ranks within them.
    max_gap = 0.08 * max(1, plot_box[2] - plot_box[0])
    continuous = [
        curve
        for curve in candidates
        if len(curve) >= 2
        and float(np.max(np.diff(sorted(x for x, _y in curve)))) <= max_gap
    ]
    candidates = continuous or candidates
    best_score = max((_score_curve_in_plot(curve, plot_box) for curve in candidates), default=-1e9)
    evidenced = [curve for curve in candidates if _score_curve_in_plot(curve, plot_box) >= best_score - 0.5]
    return max(evidenced, key=lambda curve: (len(curve), _score_curve_in_plot(curve, plot_box)), default=[])


def _select_raster_curve(
    curves: list[list[tuple[int, int]]], height: int, width: int
) -> list[tuple[int, int]]:
    """Choose between native- and OCR-text masking with the normal trace score."""

    return max(curves, key=lambda curve: _curve_score(curve, height, width), default=[])


def _bind_plot_box_to_axes(
    detected: tuple[int, int, int, int],
    crop_rect: pymupdf.Rect,
    scale: float,
    x_ticks: list[tuple[float, float]],
    y_ticks: list[tuple[float, float]],
    crop_size: tuple[int, int],
    *,
    detector_used_fallback: bool = False,
) -> tuple[int, int, int, int]:
    """Bind detected plot edges to calibrated tick spans when available."""

    x0, y0, x1, y1 = detected
    if len(x_ticks) >= 3:
        tick_xs = [x for _value, x in x_ticks]
        tick_x0 = int(round((min(tick_xs) - crop_rect.x0) * scale))
        tick_x1 = int(round((max(tick_xs) - crop_rect.x0) * scale))
        if detector_used_fallback:
            x0, x1 = tick_x0, tick_x1
        elif tick_x0 <= x0 + 4:
            x0 = tick_x0
        if not detector_used_fallback and tick_x1 > x1 + 4:
            x1 = tick_x1
    if len(y_ticks) >= 3:
        tick_ys = [y for _value, y in y_ticks]
        tick_y0 = int(round((min(tick_ys) - crop_rect.y0) * scale))
        tick_y1 = int(round((max(tick_ys) - crop_rect.y0) * scale))
        if detector_used_fallback:
            y0, y1 = tick_y0, tick_y1
        elif tick_y0 <= y0 + 4:
            y0 = tick_y0
        if not detector_used_fallback and tick_y1 > y1 + 4:
            y1 = tick_y1
    width, height = crop_size
    x0 = min(max(0, x0), width - 2)
    x1 = min(max(x0 + 1, x1), width - 1)
    y0 = min(max(0, y0), height - 2)
    y1 = min(max(y0 + 1, y1), height - 1)
    return x0, y0, x1, y1


def _aligned_frame_improves_axis_binding(
    frame: tuple[int, int, int, int],
    current: tuple[int, int, int, int],
    crop_rect: pymupdf.Rect,
    scale: float,
    x_ticks: list[tuple[float, float]],
    y_ticks: list[tuple[float, float]],
) -> bool:
    """Accept a closed frame only when both calibrated axes corroborate it."""

    def axis_edge_errors(
        start: int,
        end: int,
        coordinates: list[float],
        origin: float,
    ) -> tuple[float, float] | None:
        ordered = sorted((coordinate - origin) * scale for coordinate in coordinates)
        if len(ordered) < 2:
            return None
        spacing = float(np.median(np.diff(ordered)))
        if not math.isfinite(spacing) or spacing <= 1.0:
            return None
        # A real frame may sit one unlabeled interval beyond an extreme tick.
        # Compare against both evidenced possibilities, but never against two
        # or more guessed intervals.
        start_error = min(abs(start - ordered[0]), abs(start - (ordered[0] - spacing))) / spacing
        end_error = min(abs(end - ordered[-1]), abs(end - (ordered[-1] + spacing))) / spacing
        return start_error, end_error

    def fit_errors(box: tuple[int, int, int, int]) -> tuple[float, ...] | None:
        x_errors = axis_edge_errors(
            box[0], box[2], [x for _value, x in x_ticks], crop_rect.x0
        )
        y_errors = axis_edge_errors(
            box[1], box[3], [y for _value, y in y_ticks], crop_rect.y0
        )
        if x_errors is None or y_errors is None:
            return None
        return (*x_errors, *y_errors)

    frame_errors = fit_errors(frame)
    current_errors = fit_errors(current)
    if frame_errors is None or current_errors is None:
        return False
    if max(frame_errors) > 0.18:
        return False
    if sum(frame_errors) + 0.10 < sum(current_errors):
        return True

    # Axis geometry alone cannot choose between a frame at the final labeled
    # tick and one exactly one unlabeled interval beyond it: both have zero edge
    # error by construction.  In that tie, accept direct closed-frame evidence
    # only when it CONSTRICTS the current loose box.  This closes side-by-side
    # neighbor capture (2N7002K/AGM056N10C) and dead-whitespace overshoot
    # (FDB120N10) without relaxing the existing evidence requirement for any
    # outward expansion.  Genuine unlabeled terminal intervals still use the
    # original strict-improvement path above (DI110N15PQ/HY1001D/IXFB/IXTH).
    edge_tolerance_px = 2.0
    frame_is_contained = (
        frame[0] >= current[0] - edge_tolerance_px
        and frame[1] >= current[1] - edge_tolerance_px
        and frame[2] <= current[2] + edge_tolerance_px
        and frame[3] <= current[3] + edge_tolerance_px
    )
    frame_constricts = (
        frame[0] > current[0] + edge_tolerance_px
        or frame[1] > current[1] + edge_tolerance_px
        or frame[2] < current[2] - edge_tolerance_px
        or frame[3] < current[3] - edge_tolerance_px
    )
    return (
        frame_is_contained
        and frame_constricts
        and sum(frame_errors) <= sum(current_errors) + 0.05
    )


def _snap_tick_coordinates_to_plot(
    ticks: tuple[tuple[float, float], ...], start: int, end: int
) -> tuple[tuple[float, float], ...]:
    """Map a full linear tick run onto evidenced plot edges."""

    if len(ticks) < 2 or end <= start:
        return ticks
    ordered = sorted(ticks, key=lambda item: item[1])
    tolerance = EDGE_TICK_SNAP_MAX_FRACTION * (end - start)
    start_matches = abs(ordered[0][1] - start) <= tolerance
    end_matches = abs(ordered[-1][1] - end) <= tolerance
    if not start_matches and not end_matches:
        return ticks
    if not (start_matches and end_matches):
        snapped_edges = dict(ordered)
        if start_matches:
            snapped_edges[ordered[0][0]] = float(start)
        if end_matches:
            snapped_edges[ordered[-1][0]] = float(end)
        return tuple((value, snapped_edges[value]) for value, _coordinate in ticks)
    first_value, last_value = ordered[0][0], ordered[-1][0]
    if first_value == last_value:
        return ticks
    value_steps = np.diff([value for value, _coordinate in ordered])
    if not (np.all(value_steps > 0) or np.all(value_steps < 0)):
        return ticks
    return tuple(
        (
            value,
            start + (value - first_value) / (last_value - first_value) * (end - start),
        )
        for value, _coordinate in ticks
    )


def _regular_grid_matches_panel(
    grid_box: tuple[int, int, int, int],
    detected_box: tuple[int, int, int, int],
    loose_box: tuple[int, int, int, int],
    *,
    allow_neighbor_split: bool = False,
) -> bool:
    """Reject partial neighboring grids before using their interval scale."""

    gx0, gy0, gx1, gy1 = grid_box
    dx0, dy0, dx1, dy1 = detected_box
    fx0, fy0, fx1, fy1 = loose_box
    grid_width = max(1, gx1 - gx0)
    grid_height = max(1, gy1 - gy0)
    detected_width = max(1, dx1 - dx0)
    detected_height = max(1, dy1 - dy0)
    loose_width = max(1, fx1 - fx0)
    loose_height = max(1, fy1 - fy0)
    if grid_width >= 0.9 * detected_width and grid_height >= 0.9 * detected_height:
        return True
    return (
        allow_neighbor_split
        and gx0 - fx0 >= 0.2 * loose_width
        and grid_width >= 0.4 * loose_width
        and grid_height >= 0.5 * loose_height
    )


def _overlapping_image_count(page: pymupdf.Page, panel_rect: pymupdf.Rect) -> int:
    """Count raster panels that materially intersect a finder rectangle."""

    count = 0
    placements: set[tuple[float, float, float, float]] = set()
    try:
        images = page.get_images(full=True)
    except Exception:
        return 0
    for image in images:
        try:
            rects = page.get_image_rects(image[0])
        except Exception:
            continue
        for raw_rect in rects:
            rect = pymupdf.Rect(raw_rect)
            placement = tuple(round(float(value), 3) for value in rect)
            if placement in placements:
                continue
            placements.add(placement)
            intersection = rect & panel_rect
            if intersection.is_empty:
                continue
            if intersection.get_area() >= 0.05 * panel_rect.get_area():
                count += 1
    return count


def _containing_chart_image(
    page: pymupdf.Page, panel_rect: pymupdf.Rect
) -> pymupdf.Rect | None:
    """Expand a severely clipped finder box to its containing chart image."""

    panel_area = panel_rect.get_area()
    if panel_area <= 0:
        return None
    candidates: list[pymupdf.Rect] = []
    try:
        images = page.get_images(full=True)
    except Exception:
        return None
    for image in images:
        try:
            rects = page.get_image_rects(image[0])
        except Exception:
            continue
        for raw_rect in rects:
            rect = pymupdf.Rect(raw_rect)
            if rect.get_area() >= 0.5 * page.rect.get_area():
                continue
            intersection = rect & panel_rect
            if intersection.get_area() < 0.8 * panel_area:
                continue
            if rect.get_area() < 2.0 * panel_area:
                continue
            candidates.append(rect)
    return min(candidates, key=lambda rect: rect.get_area()) if candidates else None


def _enclosing_panel_cell(
    page: pymupdf.Page, panel_rect: pymupdf.Rect
) -> pymupdf.Rect | None:
    """Return a positively closed table cell around one chart panel.

    Some datasheets place two plots in bordered cells.  The gate digitizer's
    review-context padding must stop at those source-owned rails: otherwise it
    can repaint a neighbouring axis or a title from the row above even though
    the selected gate curve is correct.  A pair of matching horizontals is not
    enough; require both full-height side rails to close the same rectangle.
    """

    horizontals: list[tuple[float, float, float]] = []
    verticals: list[tuple[float, float, float]] = []
    for drawing in page.get_drawings():
        for item in drawing.get("items", []):
            if item[0] != "l":
                continue
            start, end = item[1], item[2]
            x0, x1 = sorted((float(start.x), float(end.x)))
            y0, y1 = sorted((float(start.y), float(end.y)))
            if y1 - y0 <= 0.5 and x1 - x0 >= 0.70 * panel_rect.width:
                horizontals.append((0.5 * (y0 + y1), x0, x1))
            if x1 - x0 <= 0.5 and y1 - y0 >= 0.70 * panel_rect.height:
                verticals.append((0.5 * (x0 + x1), y0, y1))

    alignment = PANEL_CELL_ALIGNMENT_TOLERANCE_PT
    containment = PANEL_CELL_CONTAINMENT_TOLERANCE_PT
    candidates: list[pymupdf.Rect] = []
    for top, top_x0, top_x1 in horizontals:
        for bottom, bottom_x0, bottom_x1 in horizontals:
            if bottom <= top:
                continue
            if abs(top_x0 - bottom_x0) > alignment:
                continue
            if abs(top_x1 - bottom_x1) > alignment:
                continue
            x0 = 0.5 * (top_x0 + bottom_x0)
            x1 = 0.5 * (top_x1 + bottom_x1)
            cell = pymupdf.Rect(x0, top, x1, bottom)
            if cell.get_area() > PANEL_CELL_MAX_AREA_MULTIPLIER * panel_rect.get_area():
                continue
            if (
                cell.x0 > panel_rect.x0 + containment
                or cell.y0 > panel_rect.y0 + containment
                or cell.x1 < panel_rect.x1 - containment
                or cell.y1 < panel_rect.y1 - containment
            ):
                continue
            sides = [
                x
                for x, y0, y1 in verticals
                if y0 <= top + alignment and y1 >= bottom - alignment
            ]
            if not any(abs(x - cell.x0) <= alignment for x in sides):
                continue
            if not any(abs(x - cell.x1) <= alignment for x in sides):
                continue
            candidates.append(cell)
    return min(candidates, key=lambda rect: rect.get_area()) if candidates else None


def _clip_context_at_foreign_text(
    page: pymupdf.Page,
    panel_rect: pymupdf.Rect,
    crop_rect: pymupdf.Rect,
    diagram: int,
    *,
    caption_owner_rect: pymupdf.Rect | None = None,
) -> pymupdf.Rect:
    """Stop gate review padding at positively identified neighbour content."""

    words = list(visible_text.words(page))
    lines: dict[tuple[int, int], list[tuple[object, ...]]] = {}
    for word in words:
        if len(word) >= 7:
            lines.setdefault((int(word[5]), int(word[6])), []).append(word)
    clipped = pymupdf.Rect(crop_rect)
    caption_rect = caption_owner_rect or panel_rect
    for line_words in lines.values():
        ordered = sorted(line_words, key=lambda word: float(word[0]))
        text = " ".join(str(word[4]) for word in ordered)
        match = re.search(r"\bFigure\s+(\d+)\b", text, re.I)
        if match is None or int(match.group(1)) == diagram:
            continue
        x0 = min(float(word[0]) for word in ordered)
        y1 = max(float(word[3]) for word in ordered)
        x1 = max(float(word[2]) for word in ordered)
        overlap = max(0.0, min(x1, caption_rect.x1) - max(x0, caption_rect.x0))
        if overlap < 0.20 * min(x1 - x0, caption_rect.width):
            continue
        if y1 <= caption_rect.y0 + 2.0 and caption_rect.y0 - y1 <= 0.50 * caption_rect.height:
            clipped.y0 = max(clipped.y0, y1 + 1.0)

    foreign_axis_words = [
        word
        for word in words
        if str(word[4]).lower() in {"capacitance", "breakdown", "normalized"}
        and float(word[1]) <= panel_rect.y1
        and float(word[3]) >= panel_rect.y0
    ]
    right = [float(word[0]) for word in foreign_axis_words if float(word[0]) > panel_rect.x1]
    left = [float(word[2]) for word in foreign_axis_words if float(word[2]) < panel_rect.x0]
    if right:
        clipped.x1 = min(clipped.x1, 0.5 * (panel_rect.x1 + min(right)))
    if left:
        clipped.x0 = max(clipped.x0, 0.5 * (panel_rect.x0 + max(left)))
    return clipped


def _title_score(panel: ChartPanel) -> float:
    title = re.sub(r"\s+", " ", panel.title.lower())
    penalty = 0.0
    if "test circuit" in title or "waveform definition" in title:
        penalty -= 35.0
    elif "waveform" in title and "versus" not in title and " vs" not in title:
        penalty -= 18.0
    if "behavior" in title:
        penalty -= 12.0
    if "characteristic" in title or " vs" in title or "versus" in title:
        penalty += 4.0
    if panel.diagram >= 950:
        penalty -= 1.0
    return penalty


def _result_sort_key(result: GateChargeResult) -> tuple[int, float, int, int]:
    finite = result.vpl is not None
    plausible = finite and _vpl_is_plausible(result.vpl)
    return (0 if plausible else 1 if finite else 2, -result.score, result.panel.page, result.panel.diagram)
