"""Pure chart-family classification shared by finder paths."""

from __future__ import annotations

import re

from .text_dashes import normalize_dashes


CAPACITANCE_WORDS = {"ciss", "coss", "crss", "capacitance", "capacitances"}


def _normalized_chart_text(text: str) -> str:
    normalized = normalize_dashes(text.lower())
    normalized = re.sub(r"[-_/]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def is_rdson_chart_title(title: str) -> bool:
    """Recognize RDS(on) chart titles without substring-matching ordinary words."""
    normalized = _normalized_chart_text(title)
    compact = re.sub(r"[^a-z0-9]+", "", normalized)
    return (
        "drainsourceonresistance" in compact
        or "drainsourceonstateresistance" in compact
        or "onstateresistance" in compact
        or "onresistance" in compact
        or re.search(r"\br\s*d\s*s\s*(?:\(\s*on\s*\)|on)(?=\W|$)", normalized) is not None
    )


def rdson_formula_direction(title: str) -> str | None:
    """Return the axis named by a compact ``RDS(on)-X`` or ``RDS(on) vs. X`` title."""
    compact = re.sub(r"[^a-z0-9]+", "", _normalized_chart_text(title))
    if re.fullmatch(r"rds(?:on)?(?:vs|versus)?i(?:d|ds)", compact):
        return "current"
    if re.fullmatch(r"rds(?:on)?(?:vs|versus)?t(?:a|j|c)", compact):
        return "temperature"
    return None


def compact_formula_chart_kind(title: str) -> str | None:
    """Classify an exact quantity-versus-quantity caption formula."""
    compact = re.sub(r"[^a-z0-9]+", "", _normalized_chart_text(title))
    if re.fullmatch(r"i(?:d|ds)vgs", compact):
        return "transfer"
    if rdson_formula_direction(title) is not None:
        return "rds_on"
    if re.fullmatch(r"i(?:dr|s)v(?:ds|sd)", compact):
        return "body_diode"
    if re.fullmatch(r"(?:normalized)?vbrdsst(?:a|j|c|ch)", compact):
        return "breakdown_voltage"
    if re.fullmatch(r"(?:normalized)?v(?:th|gsth)t(?:a|j|c|ch)", compact):
        return "threshold_voltage"
    return None


def _is_body_diode_chart_text(text: str) -> bool:
    if "recovery" in text or "test circuit" in text:
        return False
    has_context = "diode" in text or "source drain" in text or "drain source" in text
    return has_context and (
        "forward characteristics" in text
        or "diode forward" in text
        or "diodes forward" in text
        or "forward voltage" in text
        or "body diode characteristics" in text
        or "body diode transfer characteristics" in text
        or "reverse drain source characteristics" in text
        or "reverse source drain characteristics" in text
    )


def _is_reverse_leakage_chart_text(text: str) -> bool:
    """Recognize a diode reverse-leakage family: Ir versus Vr at several Tj.

    Deliberately narrow. The decisive evidence is BOTH axes naming the reverse
    quantities -- reverse current against reverse voltage -- because "reverse
    current" alone also appears on recovery panels and in MOSFET body-diode
    captions, which are owned by other families.

    ``drain``/``source`` disqualify: a MOSFET body diode plotted in its third
    quadrant is ``body_diode``, whose curves DO cross, and which therefore must
    not reach a digitizer whose safety gate assumes they cannot.

    ``recovery`` and ``test circuit`` disqualify for the reason the body-diode
    predicate above already gives: a recovery waveform and a measurement
    schematic are not a measured Ir(Vr) family, however similar the words.
    """
    if "recovery" in text or "test circuit" in text:
        return False
    if "drain" in text or "source" in text:
        return False
    return "reverse current" in text and "reverse voltage" in text


# Semiconductor capacitance identity: device capacitances or a drain / gate /
# collector voltage axis.  Any of these keeps a chart a MOSFET/IGBT family.
_SEMICONDUCTOR_CAPACITANCE_RE = re.compile(
    r"\b(?:ciss|coss|crss|cies|coes|cres|cgs|cgd|cds|qoss|eoss)\b"
    r"|\b[cq]\s?(?:iss|oss|rss|ies|oes|res)\b"
    r"|input capacitance|output capacitance|reverse transfer capacitance"
    r"|\bdrain\b|\bgate\b|\bcollector\b|\bv\s?ds\b|\bv\s?ce\b|\bv\s?r\b"
    r"|reverse voltage|junction capacitance"
)
# Passive-capacitor (MLCC) chart vocabulary: capacitance against frequency,
# temperature, DC/AC bias, or a capacitance-change percentage axis.
_MLCC_CAPACITANCE_RE = re.compile(
    r"\bfreq\b|\bfrequency\b|\btemp\b|\bdc bias\b|\bac voltage\b|\bbias\b"
    r"|\bdc\s?c\b|capacitance change|\bimpedance\b|\besr\b"
    r"|capacitance\s*\[\s*(?:u|µ|μ)f\s*\]"
)


def is_mlcc_capacitance_text(normalized: str) -> bool:
    """A passive capacitor's capacitance chart, not a MOSFET capacitance panel.

    Taiyo Yuden MLCC sheets title their charts "Capacitance Freq." and
    "Capacitance Temp." (axes "Capacitance[uF]", "dC/C[%]"); the generic
    capacitance-word test filed all of them as MOSFET ``capacitances``.  Both
    conditions are required, so a MOSFET chart that names a device
    capacitance or a drain/gate voltage is never re-filed.
    """
    return (
        _MLCC_CAPACITANCE_RE.search(normalized) is not None
        and _SEMICONDUCTOR_CAPACITANCE_RE.search(normalized) is None
    )


def strong_noncapacitance_panel_kind(text: str) -> str | None:
    """Return a contradictory owned family only from decisive panel semantics."""
    normalized = _normalized_chart_text(text)
    compact = re.sub(r"[^a-z0-9]+", "", normalized)
    has_cap_identity = any(
        marker in compact
        for marker in (
            "ciss", "coss", "crss", "inputcapacitanceiss",
            "outputcapacitanceoss", "reversetransfercapacitancerss",
        )
    )
    has_cap_axis = re.search(
        r"(?:capacitances?.{0,16}\b[pnum]?f\b|\b[pnum]?f\b.{0,16}capacitances?)",
        normalized,
    ) is not None
    if has_cap_identity or has_cap_axis:
        return None
    if "safe operation area" in normalized or "safe operating area" in normalized:
        return "safe_operating_area"
    # Checked BEFORE body_diode: the generic "reverse + current + voltage" test
    # below would otherwise swallow a small-signal diode leakage family into a
    # MOSFET family whose crossing assumption is the opposite of this one's.
    if _is_reverse_leakage_chart_text(normalized):
        return "reverse_leakage"
    if _is_body_diode_chart_text(normalized) or all(
        word in normalized for word in ("reverse", "drain", "current", "voltage")
    ):
        return "body_diode"
    return None


def is_spaced_figure_start(tokens: list[str], index: int) -> bool:
    """Recognize OCR-split ``Fi g u r e N`` caption starts."""
    return [token.lower().strip(".") for token in tokens[index:index + 5]] == ["fi", "g", "u", "r", "e"]


def repair_spaced_caption_text(text: str) -> str:
    """Repair the narrow OCR spelling used by some two-column captions."""
    return re.sub(
        r"(?i)^Fi\s+g\s+u\s+r\s+e\s+(\d+)\s+\.?G\s+a\s+te\b",
        r"Figure \1. Gate",
        text,
    )


def is_spec_table_header_title(title: str) -> bool:
    """Reject chart captions contaminated by a specification-table header."""
    normalized = _normalized_chart_text(title)
    markers = (
        r"\bsymbol\b",
        r"\btest conditions?\b",
        r"\bmin(?:imum)?\b",
        r"\btyp(?:ical)?\b",
        r"\bmax(?:imum)?\b",
        r"\bunits?\b",
    )
    return sum(re.search(marker, normalized) is not None for marker in markers) >= 3


def is_marketing_feature_title(title: str) -> bool:
    """Reject numbered feature-list prose that happens to name chart terms."""
    normalized = _normalized_chart_text(title)
    return (
        len(normalized.split()) >= 5
        and re.search(r"\b(?:to|for)\b", normalized) is not None
        and re.search(r"\b(?:loss(?:es)?|efficien\w*|faster)\b", normalized) is not None
    )


def paired_gate_charge_waveform_is_definition(
    title: str,
    number: int,
    siblings: list[tuple[int, str]],
    panel_text: str,
    page_text: str = "",
) -> bool:
    """Identify a non-numeric waveform paired with its measurement circuit."""
    normalized = _normalized_chart_text(title)
    if "gate charge" not in normalized or "waveform" not in normalized:
        return False
    if sum(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", token.strip("(),;:")) is not None for token in panel_text.split()) >= 2:
        return False
    paired_title = any(
        other_number // 10 == number // 10
        and abs(other_number - number) == 1
        and re.search(r"\bgate charge (?:test|measurement) circuit\b", _normalized_chart_text(other_title))
        for other_number, other_title in siblings
    )
    compact_page = re.sub(r"[^a-z0-9]+", "", _normalized_chart_text(page_text))
    previous = number - 1
    paired_page = any(
        f"{prefix}{previous}gatecharge{kind}circuit" in compact_page
        for prefix in ("fig", "figure", "diagram")
        for kind in ("test", "measurement")
    )
    return paired_title or paired_page


def classify_chart(title: str, text: str) -> str:
    normalized_title = _normalized_chart_text(title)
    if "test circuit" in normalized_title or "measurement circuit" in normalized_title:
        return "chart"
    if "gate charge waveform definitions" in normalized_title:
        return "chart"
    formula_kind = compact_formula_chart_kind(title)
    if formula_kind is not None:
        return formula_kind
    # Checked on the TITLE as well as on panel text, because the caption finder
    # classifies with ``text=""``: a side-by-side caption line is segmented into
    # per-figure titles before any panel text exists to consult. Ordered ahead
    # of body_diode for the same reason as in the text path below.
    if _is_reverse_leakage_chart_text(normalized_title):
        return "reverse_leakage"
    if _is_body_diode_chart_text(normalized_title):
        return "body_diode"
    if (
        ("coss" in normalized_title or "output capacitance" in normalized_title)
        and "energy" in normalized_title
    ):
        return "coss_energy"

    owned_noncapacitance = strong_noncapacitance_panel_kind(text)
    if owned_noncapacitance is not None:
        return owned_noncapacitance
    haystack = _normalized_chart_text(f"{title} {text}")
    if any(word in haystack for word in CAPACITANCE_WORDS):
        if is_mlcc_capacitance_text(haystack):
            return "mlcc_capacitance"
        return "capacitances"
    if "gate charge" in haystack or "dynamic input output" in haystack:
        return "gate_charge"
    if "safe operating" in haystack:
        return "safe_operating_area"
    if "thermal impedance" in haystack or "zth" in haystack:
        return "thermal_impedance"
    if _is_reverse_leakage_chart_text(haystack):
        return "reverse_leakage"
    if _is_body_diode_chart_text(haystack):
        return "body_diode"
    compact = re.sub(r"[^a-z0-9]+", "", haystack)
    if (
        "breakdown voltage" in haystack
        or (
            "drain source breakdown" in haystack
            and "temperature" in haystack
        )
        or (
        "vbrdss" in compact and "temperature" in haystack
        )
    ):
        return "breakdown_voltage"
    if "threshold voltage" in haystack and "temperature" in haystack:
        return "threshold_voltage"
    if "transfer characteristics" in haystack:
        return "transfer"
    if "output characteristics" in haystack:
        return "output"
    if is_rdson_chart_title(haystack):
        return "rds_on"
    return "chart"


def title_owns_chart_kind(
    title: str, number: int, panel_text: str = ""
) -> str | None:
    """Return an explicit caption's family when adjacent text cannot override it."""
    kind = classify_chart(title, "")
    if kind == "capacitances":
        owned_noncapacitance = strong_noncapacitance_panel_kind(panel_text)
        if owned_noncapacitance is not None:
            return owned_noncapacitance
    if kind == "chart":
        return None
    if number < 900 or "characteristics" in title.lower():
        return kind
    return None
