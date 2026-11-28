# datasheet-chart-digitizer

Standalone datasheet chart digitizer.

The `dsdig annotate` workflow currently detects and overlays these MOSFET chart
families:

1. Capacitance plots (`Ciss`, `Coss`, and `Crss` versus `VDS`).
2. Gate-charge plots for Miller plateau voltage (`Vpl`) extraction.
3. Diode reverse-recovery panels (`Qrr`/`Irm`/`trr`/`S` versus `IF` or
   `di/dt` at 25/125 °C, Alpha & Omega layout — filled outline curves, dual
   linear y axes, and spec-table + cross-panel scale verification in
   `reverse_recovery_validation.py`).
4. Breakdown-voltage plots (`V(BR)DSS` versus `Tj`, Infineon Diagram-15 layout
   and the older numbered-caption layout — one stroked vector line on
   linear/linear axes with negative-`Tj` ticks; plot frame from the vector
   uniform-pitch gridline family with raster fallback, a clipping warning when
   the curve touches the frame, and a fitted `V(25 °C)`/slope summary plus a
   tri-state spec-table anchor verdict that verifies the chart's min-anchored
   interpretation instead of assuming it).
5. Saturation transfer plots (`Id` versus `Vgs` at multiple junction
   temperatures), with optional anchor-based temperature-coefficient fitting
   whose output requires human review before curation or use.
6. Body-diode forward-voltage plots (`Is` versus `Vsd`).
7. On-resistance plots: absolute `RDS(on)` versus drain current and normalized
   `RDS(on)` versus junction temperature.
8. On-resistance versus gate-source voltage, `RDS(on)(VGS)` at one or more Tj/ID
   (unvalidated class: samples await human overlay review before batch use).

The core pieces are kept generic so other datasheet chart types can be added
as plugins.

## What It Does

- Finds chart panels in PDF datasheets and writes `charts.json`.
- Emits chart crops for visual inspection.
- Records each crop's effective PDF region as `crop_box_pt`; digitizers use a
  shared PDF-point/crop-pixel transform so vector geometry, raster traces, and
  position-based calibration stay aligned. Legacy indexes fall back to the
  historical two-point crop margin.
- Digitizes vector PDF traces first, with raster fallback.
- Calibrates axes from tick labels/gridlines.
- Reads PDF text (tick labels, axis titles, units, spec tables) only as a reader
  sees it (`visible_text`): text in render mode 3, with zero alpha, or white on a
  white background is dropped from the PyMuPDF and `pdftotext` word lists. Kept:
  invisible text over an image (the OCR layer of a scan), white text on a dark
  fill, text used as a clip path.
- Writes calibrated point CSVs plus overlays.
- For MOSFET capacitance charts, validates `Coss(V)` against datasheet `Qoss`,
  `Co(tr)`, and `Co(er)` where available.
- Scores candidate `Ciss`/`Coss`/`Crss` assignments against datasheet table
  anchors and records per-anchor log/relative residuals in the manifest. Anchor
  evidence can relabel vector or raster traces only when multiple anchors agree;
  graph/table inconsistencies remain diagnostics rather than forced fits.

## Install

```bash
python3 -m pip install -e .
```

The command-line tools require `pdftotext` and `pdftoppm` from Poppler.

## Tests

Full suite: `scripts/test-remote.sh`; local runs are limited to `-n 2`.

```bash
scripts/test-remote.sh                       # full suite on vup.fabi.me, up to 12 workers
scripts/test-remote.sh -m "not slow"         # fast subset there
scripts/test-remote.sh tests/test_x.py -k y  # any pytest arguments
pytest                                       # locally: fast subset, 2 workers (pyproject addopts)
pytest -m "" tests/test_x.py                 # locally, slow tests included
```

`scripts/test-remote.sh` syncs the current worktree (any `git worktree`) to the same absolute path
on the host, keeps a Linux venv there keyed on `pyproject.toml` + `uv.lock` (rebuilt when either
changes) and the datasheet-corpus subset the tests name (`scripts/remote_corpus.py`), queues for
CPU slots with `offload hold`, streams pytest's output and exits with its code. See the script header
for its environment variables and the host prerequisites.

Slow tests are deselected by the default `-m "not slow"`; `-m ""` runs everything. Slow are: tests
listed `slow` in `tests/test_durations.txt` (2 s or more in a cold-cache run), every RDS(VGS) test
that digitizes a datasheet (they share one cached digitization per PDF, so any of them may pay for
it), every test of a `setUpClass` class that has a slow test, and `@pytest.mark.slow`. Each test
file keeps at least one fast test. Regenerate
the list from a cold-cache full run: `scripts/test-remote.sh --junitxml=/tmp/j.xml`, copy the report
back, `scripts/update_test_durations.py j.xml`. The same file orders the run longest-first.

Test caches (`out/test-cache/`, or `DSDIG_TEST_CACHE_DIR`; `DSDIG_TEST_CACHE=0` turns all off): the
RDS(VGS) digitize cache (`tests/rds_digitize_cache.py`), the tesseract memo
(`DSDIG_OCR_CACHE`, `src/datasheet_chart_digitizer/tesseract_memo.py`) and the pdftoppm render memo
(`DSDIG_RENDER_CACHE`, `tests/render_memo.py`). Each is keyed on its full input and the installation
that produces it, so a hit is always what a live run would return.

## Usage

```bash
dsdig find /path/to/datasheets/*.pdf --out work/charts
dsdig digitize-capacitance work/charts/charts.json --out work/charts
dsdig export-coss-spice work/charts/points/crops/PART/pNN_diagram_MM.points.csv --out work/spice --name PART
dsdig export-coss-spice work/charts/capacitance_digitization.json --out work/spice-batch
dsdig digitize-output-charge work/charts/charts.json --out work/charts
dsdig export-coss-dslib work/charts/capacitance_digitization.json --out work/dslib-coss
dsdig digitize-vpl /path/to/datasheet.pdf --out work/vpl
dsdig digitize-reverse-recovery /path/to/AOT414.pdf --out work/rr
dsdig digitize-breakdown-voltage work/charts/charts.json --out work/bv
dsdig digitize-transfer work/charts/charts.json --out work/transfer
dsdig digitize-rds-vgs work/charts/charts.json --out work/rds-vgs
dsdig digitize-rds-vgs --pdf /path/to/datasheet.pdf --out work/rds-vgs
dsdig digitize-paper-lines /path/to/paper.pdf --page 4 --out work/paper-lines
dsdig annotate /path/to/datasheet.pdf --out /path/to/datasheet-with-curves.pdf
datasheet-layout-cluster /path/to/datasheets --out work/layouts
```

`annotate` is the single-PDF review workflow: it detects every currently supported chart,
runs the corresponding digitizer, writes all crops/overlays plus
`annotated_pdf_manifest.json` under a sibling `*-artifacts` directory, and places accepted
digitized curves back inside a copy of the original PDF. Use `--work-dir` to choose a different
artifact directory and `--dpi 220` (the default) to control render resolution. Panels that an
extractor refuses remain explicit in the manifest and are not painted into the output PDF.
Only explicit accepted statuses (`ok`, `pass`, and `verified`) are painted by default. Add
`--include-review-required` when preparing a human-review sheet that should also show overlays
marked `overlay-review-required`; fail-closed statuses still remain excluded.

`digitize-paper-lines` reads vector line-with-marker plots from scientific papers
(MATLAB "box off" style: left and bottom axis lines only, inward tick marks, light
gridlines, an in-plot legend). Each tick label is bound to its tick mark (`10` with a
superscript exponent reads as a power of ten; a numeric label of mixed glyph sizes that
is not one refuses the axis), a series binds to the legend entry with the same colour and
marker shape, and the served points are the polyline vertices that carry the series
marker (the plotted samples), one JSON per page plus a CSV and an overlay per panel. A
curve is `ok` only when bound, both axes are verified and no vertex was withheld, else
`unverified`; `unbound` paths serve no values and appear on the overlay only. Every CSV
row carries its `curve_status` and `chart_status`. Validated on one paper only (Keil et
al. 2016, MATLAB export; Fig. 2c approved 2026-11-24), so every panel is at best
`unverified`, never `ok`: check the overlay.

`digitize-powder-dc-bias` is `ok` only when `--printed` rows were given and every curve binds to
its own row; without them it is `unverified`. `digitize-core-loss` writes a `status`: `ok` only
when every curve is within ±10 % of the printed law at the reference flux, else (or with
`--law none`) `unverified`. Reverse-leakage current and RDS(on)-vs-I_D ohm units come from the
Y-axis title the plot frame owns; without one, the panel text must name exactly one unit, else
the chart refuses. A body-diode curve that runs on past the served plot box keeps the chart
`unverified`; a log frame past the last labelled decade is served when its rule and the minor
lines before it sit on the axis's k·10^n ladder. A linear frame past the last label is served
when the labels are uniform (fit residual ≤ 1.5 px), the frame is one or two whole label steps
out and the full-span rules up to it repeat the subdivision of the last labelled interval
(each within 2 px, none missing or extra), and only on an axis whose served-grid check is
verified; any other frame keeps the chart `unverified`.

`digitize-vpl` is standalone and uses the package's generic chart finder. Its
package-owned experimental `GateChargeResult` records the selected panel, Vpl
estimate, status, trace source, score, curve points, axis evidence, and
diagnostics. Callers must retain the result metadata; there is intentionally no
package scalar `find_vpl()` API because the result status and diagnostics are
part of the experimental compatibility contract.
Relative PDF arguments are resolved under `--datasheet-root/datasheets`.

#### Gate charge: what each output field depends on

Both axes are served from the rules their labels name (`gate_charge_grid_anchor`): the VGS
ticks on the horizontal rules, the Qg ticks on the vertical rules or bottom-frame tick marks.
`y_grid` and `x_grid` carry the anchoring and the tri-state served-axis check
(`grid_check.status`: `verified`, `failed`, `unverified`). The Qg check runs on the FINAL
`x_ticks_px`, after every OCR retry or carried tick.

| output | reads through | served when |
|---|---|---|
| `vpl`, `vpl_y_px`, `per_vdd.plateau.vpl`, a curve's own `vpl` | VGS | `status == "ok"` (which already requires the VGS check `verified`) |
| `curve_px`, `per_vdd.curves[].curve_px`, `shared_curve_px` | Qg and VGS | as above **and** `qg_axis_status == "verified"` |
| `per_vdd.curves[].plateau_qg` | Qg | as above **and** `qg_axis_status == "verified"` |

`to_manifest()` adds `qg_axis_status` and `curve_physical_output_available`; each per-VDD
curve gets `points_available`. A Qg axis that failed or could not be checked withholds the
points, never the Vpl.

Vpl is the median of a flat window between two rises. When the curve has no such window,
or that window is not flat and a 3-line fit's middle segment sits elsewhere, Vpl is the mean of
that middle segment (`vpl_from_slope_fallback`): a rising stretch, not a measured plateau (a
label over the plateau, a sloped SiC plateau, a soft knee). Such a chart is never `ok`.

**Definition captions (`gate_charge_definition`).** A panel whose caption names a waveform or a
definition ("Gate charge waveforms", "see figure 16 for gate charge parameter definition") is
`rejected_non_gate` when its plot box and another gate chart's frame on the page overlap by at
least half of the larger one (`definition_caption_sibling_frame`), when text covers at least 12 %
of it, as in a spec table (`definition_caption_text_region`), or when it has Qgs/Qgd/Qsw labels
and no numeric VGS ladder (`definition_caption_sketch`). The caption alone never rejects: it also
titles measured Qg charts. In `digitize_gate_charge_fail_closed` a check that raises drops the
result with an error instead of serving it.

The served `plot_box_px` agrees with the served rules (`gate_charge_plot_box`): an edge across
a seated axis is bound to its outermost served rule, unless a full-span rule continuous with
the frame lies further out (an unlabelled terminal interval: within one pitch, or up to three
pitches on the label lattice). `plot_box_binding` records the input box and each edge's rule.
An axis that was not seated leaves its edges unchanged.

**Spec-table Qg cross-check (`qg_table_check`).** `gate_charge_spec_table` reads the Total Gate
Charge rows (typ in an owned Typ column, nC, VGS drive, VDD/VDS, ID) from the datasheet's own
table; `gate_charge_table_check` reads the curve drawn for that VDD/VDS (bound per-VDD curve, by
elimination, or the chart's only curve) at the table VGS through the served axes and compares
it with typ (tolerance 3 % of typ + half the printed resolution). Tri-state: `agrees`,
`contradicts`, `not_evaluable` (no row / no matching curve / curve short of the VGS).

When the labels do not register on one grid (a raster grid off a straight line by a pixel or
two; a label run printed at a different pitch from its grid), the axis is bound to its rules
by **count and order** (`anchoring.binding = "ordinal_rules"`: exactly one solid rule per label,
uniform rules and labels, pitches within 10 %). Such an axis whose check is `unverified` becomes
`verified` only when the table check `agrees` (`grid_check.method = "ordinal_rules+table_qg"`), or
when the plateau on the same curve agrees with the table's Qgs and Qgd and the Qg typ is
unevaluable or within 10 % (`ordinal_rules+table_qgs_qgd`); otherwise it stays unverified. A
`failed` check (a served tick off its rule) is never lifted, on either axis. On an axis the grid check verified, the table check is recorded only: on the
human-verified charts table and printed curve disagree beyond the tolerance on ~7 % of charts.

**Dual-y charts.** When the nearer VGS label column's title names the drain (VDS), the column on
the other side is used if its title names the gate (`y_axis_rebound_to_gate_titled_column`);
otherwise the chart is `low_confidence` (`y_axis_title_names_drain_not_gate`).

#### Gate charge with several VDD/VDS curves (`per_vdd`)

The legacy fields are unchanged in meaning: `status`, `vpl`, `vpl_y_px` and one
`curve_px` (served only when `status == "ok"` and the Qg axis is verified). On a chart with several VDD
curves the legacy curve is:

1. the curve the class has always selected, when it lies on a source curve
   (most charts: no change). That includes a trace on strokes that coincide
   where it runs (diagnostic `legacy_curve_on_coincident_source_curves`);
2. otherwise, when it lies on no single source curve, the **leftmost separated
   curve above the plateau** (the lowest VDD by physics; the branch the vector
   tracer already follows on terminal bundles). This applies when the old
   selection was a vector blend of two strokes
   (`served_trace_blends_source_strokes`), or when it switched strokes after a
   plateau all curves share. In the switching case Vpl is still read from the
   original trace's plateau, so the served Vpl does not move;
3. kept as it was, with `per_vdd.legacy_curve.rule =
   "legacy_curve_switches_source_curves"`, when it switches strokes and the
   plateaus differ per curve (replacing it would move a served Vpl).

The choice needs no label, so it holds when identity is refused. A served
legacy curve that lies on no stroke is still never `ok` (blend guard).

`per_vdd` (also in `to_manifest()`) adds one entry per source curve:

| field | meaning |
|---|---|
| `method` | `vector_paths` (endpoint-graph paths), `vector_pen_strokes` (each curve one pen stroke), `raster_tracks`, `legacy_single` (one curve), or `null` (not separated) |
| `curve_count` | separated curves, `null` when separation was refused |
| `binding` | `single_curve`, `all_bound`, `partly_bound`, `refused`, `unseparated` |
| `physics` | `consistent`, `contradicted` (every binding refused) or `not_evaluable` |
| `labels[]` | `text`, `vdd_v`, `bbox_px`, `curve` (index or `null`), `rule` (`leader`, `legend`, `outer_side_left/right`, `sole_label`) or `reason` (why it was refused) |
| `plateau` | `shared` (`true`/`false`/`null` = unverified), `vpl`, `vpl_y_px`, `status`: the legacy status when shared, else `not_shared` / `unverified`. Served even when identity is refused |
| `shared_curve_px` | the rise/plateau every curve shares (identity-free) |
| `curves[]` | `index` (left to right above the plateau), `vdd_v`, `label`, `binding_rule`, `status`, `curve_px`, `vpl`, `vpl_y_px`, `plateau_x_px`, `plateau_qg`, `gates` (failed curve gates), `x_at_common_level_px` |
| `legacy_curve` | `index` of the separated curve the legacy curve lies on, and `rule` |

A curve's `status` is `ok` only when the chart is `ok`, its own curve gates
pass (enough points, initial ramp, monotone, not clipped, not cut short) and
its VDD is bound; `unbound` when only the identity is missing; `low_confidence`
when a gate fails; `withheld` when the chart is not `ok`. Only `ok` curves
serialize `vpl`, and only `ok` curves with `points_available` (Qg axis verified)
serialize `curve_px` and `plateau_qg`. With a shared plateau every curve's `vpl` is
the chart's Vpl; otherwise it is read at that curve's own plateau.

Binding evidence (never guessed): a leader line or arrow from the label to the
curve its tip lands on (a curve the shaft only crosses is skipped); a legend
sample's stroke style (dash pattern, colour, width) matching exactly one curve;
a label wholly left or right of the bundle on a row above every plateau, bound
to the outermost curve on that side. A label with a leader never falls back to
proximity. Physics cross-checks every chart: a higher VDD lies further right,
and when each curve has exactly one printed value, each bound value's rank must
equal its curve index. Two labels on one curve, one value on two curves or a
contradicted order refuses every binding on that chart.

The Vpl digitizer can use an installed `tesseract` executable in two bounded
fallback cases. If normal discovery finds no gate-charge panel, per-page OCR can
supply words to a second discovery pass. If a normally discovered panel produces
only an assumed or grid-inferred axis, OCR can retry that panel's axis
extraction before the result is accepted or refused. OCR words are mapped back
to PDF-point coordinates and recorded with `text_source=tesseract_fallback`.
Missing, failed, or timed-out Tesseract runs leave the native result unchanged;
they do not replace the normal finder path.

`datasheet-layout-cluster` is an offline corpus-indexing tool for choosing
representative regression samples. It emits page-level chart/table/mixed
clusters and whole-document layout clusters from normalized geometry, text
occupancy, image placement, caption families, frames, and ruling lines. Vendor
and part-number text do not participate in similarity, so layouts may cluster
across series or vendors. Files named like `PART.pdf.r600.pdf`,
`PART.pdf.gs.pdf`, `PART.pdf.cups.pdf`, or `PART.pdf.sips.pdf` are excluded from
clustering and recorded separately in `generated-pdf-variants.json`. Layout
clusters are never runtime detector authority.

`digitize-rds-vgs` scans the PDFs named in a `charts.json` (or given with `--pdf`) with its
own caption/frame locator, because the shared finder misses most RDS(on)-versus-VGS panels.
A panel is owned only when its x-axis title names VGS and not a drain current. It serves
per-curve `(VGS [V], RDS(on) [mOhm])` points with the curve's temperature *as printed*
(`temperature_c` plus `temperature_kind`: Tj, Tc, Ta, or unspecified) and ID when a label
binds to it (legend swatch, leader line, proximity, or elimination -- otherwise `None`).
Readouts at 2.5/3.3/4.5 V are interpolated along the curve and always labelled "typical
curve, not a guaranteed value". Outputs: `rdson_gate_voltage.json`, `crops/`,
`overlays/PART/*.rds_vgs_overlay.png`, `points/PART/*.rds_vgs_points.csv`, OCR scratch
under `work/`.

Status rules (RDS(on)-vs-VGS):

- `refused`: nothing is served -- axes not calibrated, RDS unit unreadable, no curve
  traced, a curve rising with VGS, a non-linear x axis, or tick scatter too large.
- `ok`: every gate passed with no reason at all, and the table check is `verified`. In
  particular an `ok` panel has no curve with a gap, no partial raster trace, no curve
  marked `usable: false`, no unbound curve parameter, and no readout in the states below
  other than `read` / `not_on_chart`.
- `review_required`: anything else; every cause is listed in `reasons`.

Readout states: `read`; `not_on_chart` (outside the source curve's plotted span -- only
claimed where the trace is known to be complete there: vector paths, or raster ends on the
frame); `not_in_extracted_trace` (outside or inside a gap of a raster trace that stopped
inside the plot -- the source may have the curve there); `curve_not_usable`. Nothing is
extrapolated and nothing is interpolated across an unread stretch. Unread stretches are
listed per curve (`gaps`, with their kind in `gap_kinds`) and drawn as breaks in the
overlay: `gap` (no curve ink traced there), `untraced_section` (the ink is continuous but
the column tracker did not sample it, e.g. a near-vertical stretch), `annotation_contact`
(points pulled off the curve by a touching arrow or label were removed; a removed point
always opens an interval between its surviving neighbours, however close they are, and
its VGS is listed in `annotation_contact_removed_vgs_v`). Readouts and the overlay use the
same list of intervals. Only columns hidden under a vertical grid rule the tracker itself
erased are bridged (`columns_interpolated_across_erased_grid_rules`); a projection peak
is erased as a rule only if it is dark over >= 90 % of the plot height, or >= 75 % and on
the tick lattice (`raster_grid_rules_px` lists erased and refused peaks). A 1-2 point end
cut off from a raster track by a real gap is dropped before the track is admitted as a
curve, and every dropped point is listed (`dropped_end_stub_points`, with a reason). `temperature_kind` is null only when
`temperature_c` is null, and every curve without a temperature carries a
`curve_N_temperature_c_unknown` reason. The overlay header lists every reason, word-wrapped
to the image width and never clipped; the legend shows each readout's state (`n/c`,
`not traced`, `unusable`). A raster fragment spanning under 30 % of the VGS axis whose
ink, followed from BOTH ends, does not run on to the frame (`trace_complete.*_ink_reaches_frame`)
is `usable: false` with a `not_usable_reason`, gets no readouts, and is never validated.

Calibration provenance: `tick_source` names where the used tick labels came from
(`text_layer`, `page_ocr` for an image-only page, `panel_ocr` for a raster panel on a text
page, `crop_ocr`, `axis_band_ocr`), and `tick_origins` gives it per tick. When the used
ticks stop more than half a step short of a frame edge, crop and axis-band OCR are added
and the axes refitted (`tick_completion` says what happened). `used_tick_span` records
each axis's used range. A served reading beyond it carries `calibration_span:
outside_anchored` if the frame edge sits within 1 px of the fitted tick lattice, and
otherwise `outside_unanchored` plus a `curve_N_readout_outside_calibrated_span` reason,
which keeps the panel off `ok`. Two curves drawn on top of each other are listed in
`coincident_with` on both, with a reason. A usable curve read above a table maximum at the
table's VGS, which no anchor judged, is recorded in `validation.diagnostics` together with
what is unknown about its bindings, without a verdict. The overlay marks every used tick
with blue "+" markers and values on the plot (the v3 style), draws traces in an Okabe-Ito
palette (no dark colours) on white halos with nested widths (c0 widest, each later curve
narrower on top, all solid), labels each curve directly, and gives each curve a legend
row with a swatch.

Raster curve structure: a steep head is traced row by row up to the frame across grid
rules (`row_traced_points_px`); a head still short of the frame while its ink runs on
gets `curve_N_head_not_traced_to_frame`. Exactly the printed curves are served: a branch
that merges into a tail takes the tail over (`shared_tail`), the tail is never a curve of
its own, and two lines printed side by side as one band are split into their halves;
shared stretches are `coincident_with`. Label arrows and leader lines are followed
straight to their tip, across the curves they cross (`raster_leaders_px`); a label the
plot OCR missed is read at the arrow's tail; a tip in ink shared by two touching lines
names neither (`leader_tip_between_touching_curves`).

Table check: `verified` needs a consistent anchor at the table's own drain current (within
2 %); consistent anchors only at a nearby current (within the 0.75-1.34 ratio used for
evaluation) give `consistent_at_approximate_conditions`; any inconsistent anchor gives
`inconsistent`; otherwise `not_evaluable`. Each anchor states the temperature kind on
both sides and any equivalence it assumed (e.g. chart Tc taken as table Ta), and an
unreadable table cell (e.g. a max printed "12..8") is reported and not checked.

Key capacitance-pipeline outputs:

- `charts.json`: chart panel index.
- `crops/...png`: cropped chart panels.
- `overlays/...overlay.png`: digitized traces overlaid on the chart.
- `points/...points.csv`: pixel and calibrated data-space trace points.
- `capacitance_digitization.json`: diagnostics and validation manifest.

Spec-table anchors (C(V)) are read by cell position: the min/typ/max cells directly left
of the pF unit cell, typ only. A row in another unit, a min/typ/max row with an empty
typ, or an unrecognised row gives no anchor. An anchor whose value appears only in the
row's test condition (e.g. `VDS=50V`) is rejected.

Table check (C(V)): each capacitance result, and its record in the annotate manifest,
carries `table_check`. For Ciss, Coss and Crss it lists the table value (`table_pf`) at
its `vds_v`, the served curve's value there (`served_pf`), `log10_ratio` and a verdict:
`consistent` when |log10(served/table)| <= log10(1.25) (0.8-1.25x, the 25 % of the Qoss
and Co(er) checks, symmetric on the log axis), else `inconsistent`; `not_evaluable` with
a reason when there is no anchor, the anchor was rejected, the axis is untrusted, the
anchor is below a linear axis's resolution, or it falls outside or in a gap of the curve.
Overall: `inconsistent` if any anchor is, else `consistent` if any is, else
`not_evaluable`. `inconsistent` adds the status reason `table_check_inconsistent` but does
not change the status, so a C(V) chart can be `ok` with that reason: chart and table may
legitimately differ (e.g. measured at 100 kHz vs 1 MHz), so check the overlay, which
labels each anchor `[agrees]`, `[MISMATCH]` or `[unchecked]`.

A curve whose path a geometric repair changed (e.g. Coss split off a crossed Ciss/Coss
merge) carries `diagnostics[<trace>]["repair"]`; the annotate record lists them under
`repairs` and the overlay labels the curve `<name> (repaired)`. A repair does not change
the status.

One exception gates: when the served Y axis has no verified gridline check and every
evaluated anchor (at least two) is `inconsistent` on the same side, the worst by a decade
or more, the axis is treated as mis-scaled. The chart is served untrusted
(`axis_calibration_untrusted`, `axis_scale_contradicted_by_table`, no physical columns).
A grid-verified axis is never overruled by the table.

The grid tier (`axis_calibration.source = "grid_text"`, used when the tick-label position
fit refuses) takes its decades from the chart text and binds them to major gridlines by
count. Its axes are served only after the gridline check: each consumed tick needs one
visible printed label in the label band (hidden text is never read, see `visible_text`), and the
served mapping must put it on the line it names. A missed line refuses the tier; a label
not found leaves the axis `unverified` and untrusted. A served axis with no gridline check
at all is untrusted.

## Coss SPICE Export

For compact storage, keep Coss as adaptive log-space knots rather than a global
polynomial capacitance fit. For simulator use, integrate those knots to charge:

```text
digitized Coss(V) -> adaptive log-space Coss knots -> Qoss(V) table -> simulator-specific model
```

`export-coss-spice` reads the calibrated `Coss` rows from a `.points.csv` file,
from a `capacitance_digitization.json` manifest, or from a digitizer output
directory. It stores compact adaptive knots in `log10(Coss)` versus
`log1p(VDS/Vscale)`, then integrates that model to a monotone `Qoss(V)` table.
For each exported curve it writes:

- `<name>.coss_model.json`: adaptive Coss knots plus the derived table.
- `<name>.qoss_table.csv`: `VDS`, `Coss`, `Qoss`, and `Eoss` samples.
- `<name>.qoss_table.cir`: a QSPICE-oriented behavioral current-source snippet
  using `I = ddt(Qoss(VDS))`.

When the input is a manifest or directory, all discovered `.points.csv` files
are exported and `coss_export_manifest.json` records the generated paths plus
fit error and effective-capacitance summary values.

The `.cir` snippet uses QSPICE/LTspice-style `table()` syntax, but it is not an
LTspice switching-loss validation artifact. In the dcdc-tools loss harness,
LTspice over-counted switching loss with behavioral charge models during fast
Coss rings; QSPICE handled the same charge formulation correctly. Treat the
JSON/CSV outputs as the portable source of truth and build simulator-specific
primitive or fitted models from them when needed.

## Downstream Consumers

The package emits chart-native artifacts—calibrated point CSVs and validation
manifests—plus explicit, file-based export formats. `export-coss-spice` writes
portable Coss/Qoss model artifacts, while `export-coss-dslib` converts only
validation-gated capacitance manifests into dslib-style `(VDS, Coss, Crss)`
knots and optional `(VDS, Ciss)` pairs. When `digitize-output-charge` has run in
the same directory, it also exports `coss_eff_curve`: large-signal `(VDS,
dQoss/dV)` knots from a printed Qoss(VDS) diagram. The knots start at 0 V (the first
slope is held below the first traced point), and their linear integral from 0 V must
match the diagram at every knot and the table Qoss at its Vds. Each knot is the
derivative resolved at its fit window (`coss_eff_half_window_v`): the narrowest
window, from ±1.5% to ±10% of the span, whose uncertainty is within tolerance.
Structure narrower than that window is averaged; it is not a pointwise capacitance.
Local fits alone do not conserve charge or energy, so the curve is gated on what a
consumer integrates: Q(V) and E(V) = ∫v·C dv from 0 V, at every traced sample, must
match the diagram within 5% of the local value plus 1% of full scale. The diagram's
E(V) comes from V·Q(V) − ∫Q dV, so no derivative is involved
(`coss_eff_consumed_integrals`). On the five OptiMOS 8 parts the worst case uses 0.17
of that tolerance. Each knot reports `coss_eff_rel_uncertainty`: the fit's half-pixel
error in charge and voltage, plus the full slope difference against a fit two degrees
higher. It is a worst case only if the trace is locally linear within half a pixel,
which a drawn curve is. It must stay within 10%, or 25% for knots whose fit window is
cut by the trace ends. At 180 DPI the first knot of some
OptiMOS 8 diagrams lands just above 25% and the panel is refused, so digitize these
diagrams at 360 DPI (`find --dpi 360`). The exporter does not trust the stored
verdict. It requires the diagram and the C(V) row to have recorded the same PDF
sha256 and the digitizer code to be unchanged. An evidence digest binds the traced
points to the recorded pixel quanta, axis calibration and trace method. The exporter
re-reads the points (resolved relative to the output-charge manifest, so a moved
directory stays valid) and recomputes the verdict, the knots and the anchor against
the row's own table Qoss. The stored curve must equal the recomputed one.
This catches stale, mixed or partly edited artifacts; it is an integrity check, not
authentication. `coss_curve` remains the small-signal
chart. The intended use is `coss_curve` for ring tanks and `coss_eff_curve` for
Qoss/Eoss; no downstream loss model has validated `coss_eff_curve` yet. They can disagree on the same sheet: on OptiMOS 8,
the 1 MHz Coss integrates to about 0.39x the Qoss that the diagram and the table
agree on (issue #17). `qoss_check.status == "source_contradiction"` records that
case. The latter records pass/rejection
reasons in per-chart JSON files and `dslib_coss_manifest.json`; it does not
modify a downstream parts database. Database persistence, curation, and other
consumer-specific integration remain the consumer repository's responsibility.

## Local Regression Corpus

Maintainers with access to the local regression corpora should run the combined
regression after trace, calibration, or validation changes:

```bash
DSDIG_DATASHEET_ROOT=/path/to/datasheet-corpus \
  python tools/regression/run_local_regression.py
```

This runs the C(V) corpus and the Vpl gate-charge full-curve verifier against
the 15 human-checked Vpl samples. It also runs a 66-sample Vpl finder-parity
guard that compares packaged chart discovery against the current `dslib.viz`
baseline. The packaged finder currently matches every legacy-available sample;
legacy-unavailable samples remain explicit while the standalone finder is
consolidated. Pages whose Poppler text is visibly glyph-corrupted can use a
conservative PyMuPDF text fallback, recorded as `text_source` in chart metadata.
For C(V)-only work, use:

```bash
python tools/regression/run_capacitance_regression.py
```

The C(V) harness regenerates outputs in a temporary directory and fails on
trace semantic regressions, unexpected untrusted axis calibration, or unexpected
Qoss validation statuses. It includes the focused Coss/Ciss label-overlap
repairs, the dashed-line case, and the 35-chart random-manufacturer C(V) sample.
The Vpl harness runs the packaged `datasheet_chart_digitizer.gate_charge_vpl`
module against the 15 human-reviewed gate-charge overlays in explicit
`--reference-assisted` audit mode. Normal `digitize-vpl` runs do not use human
reference values to choose the reported estimate. Finder parity measures chart
discovery only; numerical Vpl acceptance is checked separately. The current
dslib reference-corpus gate passes all 63 entries: 63 estimates within ±0.5 V,
0 outside tolerance, 0 unresolved, and 0 missing PDFs. Downstream cutover from
the legacy estimator remains a separate consumer change.

## Axis calibration anchoring

Every class serves the value→pixel mapping from the rules the tick labels name: gridlines,
or tick marks where a chart has no solid grid. It never uses the label glyph centres, which sit
up to several pixels off their rule. Measured before the fix: 6.9 px (0.9 % of span) on
reverse leakage, and up to 0.46 % on capacitance, gate charge and reverse recovery.

`gridline_anchor.check_served_on_grid` checks the served mapping at every labelled tick. It
returns verified, failed or unverified. An axis it cannot evaluate is `unverified`, never OK.
Gate charge checks both axes since 2026-10-05; before, its Qg axis was served from label glyphs
stretched onto the plot box with no check (RJK1001DPP-A0#T2: up to 17 px, status `ok`).
It was calibrated on known-bad fits: a label-centre fit fails, and a shift of any size up to
three grid pitches never flips back to verified.

Known open issue: on 7 Infineon IPS-verified charts, the y axis registers one grid pitch off
(see `docs/model-benchmark-2026-09.md`).

## A/B regression over human-verified charts

`tools/review_ab/` re-runs a branch and its base over the human-verified sets and compares
served status, served curve values and Vpl. A part or chart present on only one side is
reported as INCOMPLETE and exits 2; missing evidence is never a pass. Run it before merging
any trace or calibration change. The acceptance rule used so far: no status regressions,
and no served value moving by more than 0.5 % of span without a PDF-render review.

```bash
python tools/review_ab/hv_ab.py <src-tree> <label> capacitance <hv-key> 8   # one side
python tools/review_ab/hv_cmp.py <tree-A> <tree-B> out.json                # compare
```

See `tools/review_ab/README.md`.

## Synthetic chart generator

`tools/synth_charts/` renders seeded datasheet-style charts: vector PDF pages plus PNG
crops, 12 chart classes, and four difficulty tiers. The ground truth is exact: vector p95
≤ 0.0002 % of span. Style and degradation factors are recorded per case (grid density, tick
formats, label offsets, stroke width, legends vs leaders, raster damage, path structure), so
dsdig accuracy can be broken down by factor. `python -m tools.synth_charts.baseline` runs
dsdig on every page and writes a per-class and per-factor report. See
`tools/synth_charts/README.md`.

Result on set1 (400 charts) after the fixes merged with it: dsdig serves 50 of the 295
charts in its classes, 1 of them wrong. Served charts are accurate: capacitance p95 0.11 %,
body diode 0.22 %, gate charge 0.31 % of span. Most unserved charts are explicit refusals.

## Agent skill

`skills/chart-digitization/` is the agent skill for reading values off datasheet charts:
dsdig first, what its statuses mean, the hand-then-multi-model fallback, and review rules.
`IMPROVING.md` there covers changing and benchmarking dsdig. It is symlinked into
`~/.claude/skills/chart-digitization`, so it versions with the code.

## Benchmark and model comparison

`docs/model-benchmark-2026-09.md` compares dsdig with vision-language models on four sets:
- human-verified charts
- vendor-data ground truth (Infineon IPS, Taiyo Yuden, Murata)
- the RDS(on)-vs-VGS goldens
- the synthetic hard subset

The harness lives in `out/vlm-chart2table/` (gitignored, local).
`docs/chart-digitisation-landscape-2026-09.md` and `docs/chart-digitisation-benchmarks-2026-09.md`
survey the literature, tools, benchmarks and reference-data sources.

## Scope

The repository name is intentionally generic. Planned plugins include Qoss(VDS),
SOA, thermal-impedance, efficiency, and magnetics curves. Body-diode forward
voltage and both supported `RDS(on)` chart families are included in the
single-PDF `annotate` workflow.
The existing MOSFET capacitance digitizer is the first production-quality
plugin and acts as the reference implementation for extraction, calibration,
overlays, and validation status reporting. The Vpl digitizer is a
self-contained package component with a result-oriented Python API and
regression checks against locally stored, human-reviewed datasheet samples.
