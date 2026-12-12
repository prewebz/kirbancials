"""Month-over-month burn for personal and business spending.

FINANCE_CF2_CSV_GZ is base64(gzip(text)) and wins when both are set.
FINANCE_CF2_CSV is the same text plain. Then /etc/secrets/cf2.csv,
then sample_data/cf2.csv.

The file is several CSV tables. Each one starts with a marker row
``CF2_TABLE,<name>``. Required tables are ``meta``, ``month_status``, and
``mom_summary``. The other tables may be absent or empty.

Core burn is fixed plus variable. One-offs stay out of that total.
Trailing averages and closed-month comparisons use months whose status is
``complete``. ``low_coverage`` is understated because the feed history is
partial. ``partial_mtd`` is the open month. Neither enters an average.
Showing them on the chart or in a table does not change that.

The gzip text should stay under 60 KB of base64. Do not commit a live file.
"""

from __future__ import annotations

import io
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from kirbancials.activity import decode_gzip_csv
from kirbancials.data import FinanceDataError
from kirbancials.formatting import format_money, format_signed_money, show_money_table

CF2_ENV = "FINANCE_CF2_CSV"
CF2_ENV_GZ = "FINANCE_CF2_CSV_GZ"
MARKER = "CF2_TABLE"
CF2_PAGE = "views/cf2.py"

RENDER_CF2_CSV = Path("/etc/secrets/cf2.csv")
SAMPLE_CF2 = Path(__file__).resolve().parent.parent / "sample_data" / "cf2.csv"

COMPLETE = "complete"
LOW_COVERAGE = "low_coverage"
PARTIAL_MTD = "partial_mtd"
STATUSES = (COMPLETE, LOW_COVERAGE, PARTIAL_MTD)

SIDE_PERSONAL = "Personal"
SIDE_BUSINESS = "Business"
SIDES = (SIDE_PERSONAL, SIDE_BUSINESS)

LAYER_FIXED = "Fixed"
LAYER_VARIABLE = "Variable"
LAYER_ONE_OFF = "One-Off"
LAYERS = (LAYER_FIXED, LAYER_VARIABLE, LAYER_ONE_OFF)
CORE_LAYERS = (LAYER_FIXED, LAYER_VARIABLE)
LAYER_ALL = "All"

AVG_COLUMN = "3-mo avg"
DELTA_COLUMN = "vs 3-mo avg"
# Streamlit draws a metric's delta description at caption size (0.875rem) and
# 60% opacity. The comparison line uses its own row under the figure so this
# larger type still fits the card.
KPI_COMPARISON_STYLE = """
<style>
  .st-key-cf_kpis [data-testid="stColumn"] {
    display: flex;
    flex-direction: column;
  }
  .st-key-cf_kpis [data-testid="stColumn"] > [data-testid="stVerticalBlock"],
  .st-key-cf_kpis [data-testid="stColumn"] [data-testid="stElementContainer"] {
    flex: 1 1 auto;
    display: flex;
    flex-direction: column;
  }
  .st-key-cf_kpis [data-testid="stMetric"] {
    flex: 1 1 auto;
  }
  .st-key-cf_kpis div:has(> [data-testid="stMetricDeltaDescription"]) {
    flex-wrap: wrap;
    align-items: center;
    row-gap: 0.35rem;
  }
  .st-key-cf_kpis [data-testid="stMetricDeltaDescription"] {
    flex: 1 0 100%;
    min-width: 0;
  }
  .st-key-cf_kpis [data-testid="stMetricDeltaDescription"] [data-testid="stCaptionContainer"] {
    font-size: 1.125rem;
    font-weight: 500;
    line-height: 1.35;
    opacity: 0.92;
  }
</style>
"""
MOM_COLUMN = "MoM"
LINE_COLUMN = "Line"

TRAILING_MONTHS = 3

NO_CF2 = "No CF2 data is configured. Set FINANCE_CF2_CSV_GZ to load this page."
SAMPLE_BANNER = "Showing bundled sample data. These are synthetic figures, not your accounts."
PAGE_CAPTION = (
    "Month-over-month spending, split into personal and business and into "
    "fixed, variable, and one-offs."
)
CORE_CAPTION = "Core monthly burn is fixed plus variable. One-offs stay out of that total."
AVERAGE_CAPTION = (
    "The 3-month average is the mean of the three complete months before the latest "
    "complete month. Low-coverage months are understated and stay out of that average. "
    "The open month is month-to-date and stays out too."
)
CHART_CAPTION = (
    "Each month has a personal stack and a business stack. Fixed is the base and "
    "variable sits on top. Click a name in the legend to focus that series."
)
SCORECARD_CAPTION = (
    "Personal and business sit on the same months. Core is fixed plus variable. "
    "The last column is the latest complete month minus the 3-month average."
)
CATEGORY_CAPTION = (
    "MoM is the latest complete month minus the prior complete month. "
    "The 3-month average still uses complete months only."
)
MOVER_CAPTION = (
    "Biggest category increases and decreases versus the average of the three "
    "complete months before the latest complete month."
)
SANDBOX_CAPTION = (
    "The slider starts at the 3-month average of variable spend. Savings are the "
    "latest complete month minus the target. Fixed costs stay as they are. One-offs stay out."
)
CHECKING_CAPTION = (
    "Included rows are checking outflows. Rows marked [excluded] are transfers and "
    "card payments, and they are not part of burn."
)
COVERAGE_CAPTION = (
    "Complete months are closed and feed the averages. Low coverage means the feed "
    "history is partial, so the month is understated. Month to date is still open."
)
LOW_COVERAGE_ON = (
    "Low-coverage months are on screen and understated. They are still excluded from "
    "the 3-month average."
)
MTD_ON = (
    "The month-to-date column is the open month. It is excluded from the 3-month "
    "average and from closed-month comparisons."
)
ONE_OFF_CHART = "One-offs are stacked on top of core burn here. The scorecard still keeps them separate."

STATUS_LABEL = {
    COMPLETE: "Complete",
    LOW_COVERAGE: "Low coverage (understated)",
    PARTIAL_MTD: "Month to date (partial)",
}

SERIES_PERSONAL_FIXED = "Personal Fixed"
SERIES_PERSONAL_VARIABLE = "Personal Variable"
SERIES_PERSONAL_ONE_OFF = "Personal One-Off"
SERIES_BUSINESS_FIXED = "Business Fixed"
SERIES_BUSINESS_VARIABLE = "Business Variable"
SERIES_BUSINESS_ONE_OFF = "Business One-Off"

SERIES_COLORS = {
    SERIES_PERSONAL_FIXED: "#1565c0",
    SERIES_PERSONAL_VARIABLE: "#90caf9",
    SERIES_PERSONAL_ONE_OFF: "#ef6c00",
    SERIES_BUSINESS_FIXED: "#00695c",
    SERIES_BUSINESS_VARIABLE: "#80cbc4",
    SERIES_BUSINESS_ONE_OFF: "#ffcc80",
}
CORE_SERIES = (
    (SIDE_PERSONAL, LAYER_FIXED, SERIES_PERSONAL_FIXED),
    (SIDE_PERSONAL, LAYER_VARIABLE, SERIES_PERSONAL_VARIABLE),
    (SIDE_BUSINESS, LAYER_FIXED, SERIES_BUSINESS_FIXED),
    (SIDE_BUSINESS, LAYER_VARIABLE, SERIES_BUSINESS_VARIABLE),
)
ONE_OFF_SERIES = (
    (SIDE_PERSONAL, LAYER_ONE_OFF, SERIES_PERSONAL_ONE_OFF),
    (SIDE_BUSINESS, LAYER_ONE_OFF, SERIES_BUSINESS_ONE_OFF),
)

SCORECARD_LINES = (
    ("Personal · Fixed", SIDE_PERSONAL, LAYER_FIXED),
    ("Personal · Variable", SIDE_PERSONAL, LAYER_VARIABLE),
    ("Personal · Core", SIDE_PERSONAL, "Core"),
    ("Personal · One-offs", SIDE_PERSONAL, LAYER_ONE_OFF),
    ("Business · Fixed", SIDE_BUSINESS, LAYER_FIXED),
    ("Business · Variable", SIDE_BUSINESS, LAYER_VARIABLE),
    ("Business · Core", SIDE_BUSINESS, "Core"),
    ("Business · One-offs", SIDE_BUSINESS, LAYER_ONE_OFF),
    ("Combined · Core", None, "Core"),
)
ENTITY_LINES = (
    ("Fixed", LAYER_FIXED),
    ("Variable", LAYER_VARIABLE),
    ("Core", "Core"),
    ("One-offs", LAYER_ONE_OFF),
)

META_COLUMNS = ("key", "value")
STATUS_COLUMNS = ("month", "status", "note")
SUMMARY_COLUMNS = ("month", "side", "entity", "layer", "amount", "txn_count")
CATEGORY_COLUMNS = ("month", "side", "entity", "layer", "category", "amount", "txn_count")
MOVER_COLUMNS = (
    "side",
    "entity",
    "layer",
    "category",
    "latest_month",
    "latest_amount",
    "avg_3m",
    "diff_vs_3m",
    "pct_vs_3m",
)
RECURRING_COLUMNS = (
    "side",
    "entity",
    "category",
    "merchant",
    "months_seen",
    "monthly_avg",
    "latest_month_amount",
    "annualized_est",
)
ONEOFF_COLUMNS = ("month", "date", "side", "entity", "category", "merchant", "amount", "notes")
CHECKING_COLUMNS = ("month", "category", "amount", "txn_count", "notes")

_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LAYER_RANK = {LAYER_FIXED: 0, LAYER_VARIABLE: 1, LAYER_ONE_OFF: 2}

_MISSING_COLUMN = "The CF2 file is missing a required column in the "
_UNPARSED = "The CF2 file could not be parsed."
_UNREADABLE = "The CF2 file could not be read."
_FILE_PROBLEMS = (
    "missing a required table",
    "missing a required column",
    "could not be parsed",
    "could not be decoded",
    "could not be read",
)

_CORE_STYLE = "background-color: rgba(21, 101, 192, 0.12); font-weight: 650"
_ONE_OFF_STYLE = "background-color: rgba(239, 108, 0, 0.12)"


@dataclass
class CF2Data:
    """Parsed tables, where they came from, and a warning that quotes no cells."""

    meta: dict[str, str]
    month_status: pd.DataFrame
    mom_summary: pd.DataFrame
    category_mom: pd.DataFrame
    top_movers: pd.DataFrame
    recurring_audit: pd.DataFrame
    oneoffs_log: pd.DataFrame
    checking_summary: pd.DataFrame
    source_label: str
    is_sample: bool
    warning: str | None


@dataclass(frozen=True)
class BurnWindow:
    """Which months are closed, which are on screen, and which feed the average."""

    latest: str | None
    previous: str | None
    trailing: tuple[str, ...]
    visible: tuple[str, ...]
    status: dict[str, str]


@dataclass(frozen=True)
class CoreKpis:
    """Latest complete month against the prior complete-month average."""

    latest_month: str | None
    trailing_months: tuple[str, ...]
    personal: float
    personal_average: float
    business: float
    business_average: float
    combined: float
    combined_average: float
    one_offs: float

    def personal_delta(self) -> float:
        return self.personal - self.personal_average

    def business_delta(self) -> float:
        return self.business - self.business_average

    def combined_delta(self) -> float:
        return self.combined - self.combined_average


@dataclass(frozen=True)
class SliderSpec:
    """Bounds for a variable-spend target. Default is the rounded 3-month average."""

    minimum: float
    maximum: float
    default: float
    step: float


def empty_cf2(label: str, is_sample: bool, warning: str | None) -> CF2Data:
    return CF2Data(
        {},
        _empty(STATUS_COLUMNS, (), ("month",)),
        _empty(SUMMARY_COLUMNS, ("amount",), ("txn_count",)),
        _empty(CATEGORY_COLUMNS, ("amount",), ("txn_count",)),
        _empty(MOVER_COLUMNS, ("latest_amount", "avg_3m", "diff_vs_3m", "pct_vs_3m"), ()),
        _empty(RECURRING_COLUMNS, ("monthly_avg", "latest_month_amount", "annualized_est"), ("months_seen",)),
        _empty(ONEOFF_COLUMNS, ("amount",), ()),
        _empty(CHECKING_COLUMNS, ("amount",), ("txn_count",)),
        label,
        is_sample,
        warning,
    )


def resolve_cf2(
    environ: Mapping[str, str] | None = None,
    *,
    secret_path: Path | None = None,
    sample_file: Path | None = None,
) -> CF2Data:
    """Load CF2. Gzip wins, then plain text, then the secret file, then the sample.

    A missing source is an empty load whose warning is the not-configured note.
    A file that cannot be used is an empty load with a warning. The warning
    names headers when those are missing and otherwise counts bad rows.
    It does not include cell text.
    """
    env = os.environ if environ is None else environ
    secret = RENDER_CF2_CSV if secret_path is None else secret_path
    sample = SAMPLE_CF2 if sample_file is None else sample_file

    gzip_payload = env.get(CF2_ENV_GZ)
    if gzip_payload is not None and str(gzip_payload).strip() != "":
        label = f"environment variable {CF2_ENV_GZ}"
        try:
            text = decode_gzip_csv(str(gzip_payload), CF2_ENV_GZ)
        except FinanceDataError as exc:
            return empty_cf2(label, False, str(exc))
        return _from_text(text, label, False)

    raw = env.get(CF2_ENV)
    if raw is not None and str(raw).strip() != "":
        return _from_text(str(raw), f"environment variable {CF2_ENV}", False)

    if secret.is_file() and secret.stat().st_size > 0:
        label = "Render secret file cf2.csv"
        try:
            text = _read_file(secret)
        except FinanceDataError as exc:
            return empty_cf2(label, False, str(exc))
        return _from_text(text, label, False)

    if sample.is_file() and sample.stat().st_size > 0:
        label = "bundled sample data"
        try:
            text = _read_file(sample)
        except FinanceDataError as exc:
            return empty_cf2(label, True, str(exc))
        return _from_text(text, label, True)

    return empty_cf2("none", False, NO_CF2)


def parse_cf2(text: str) -> CF2Data:
    """Parse CF2 text. The cache key is the raw text.

    The caller receives copies, so a later edit cannot change the cache.
    """
    parsed = _parse_cf2_cached(text)
    return CF2Data(
        dict(parsed[0]),
        parsed[1].copy(),
        parsed[2].copy(),
        parsed[3].copy(),
        parsed[4].copy(),
        parsed[5].copy(),
        parsed[6].copy(),
        parsed[7].copy(),
        "text",
        False,
        parsed[8],
    )


def burn_window(
    month_status: pd.DataFrame,
    *,
    show_low_coverage: bool = False,
    show_partial_mtd: bool = False,
) -> BurnWindow:
    """Latest complete month, the complete months before it, and the months on screen.

    Averages use ``trailing`` only. ``visible`` adds low-coverage or month-to-date
    rows when those toggles are on, and those rows still stay out of ``trailing``.
    """
    if month_status.empty or "month" not in month_status.columns:
        return BurnWindow(None, None, (), (), {})
    frame = month_status.sort_values("month", kind="mergesort")
    status = {str(row.month): str(row.status) for row in frame.itertuples(index=False)}
    complete = [month for month, kind in status.items() if kind == COMPLETE]
    latest = complete[-1] if complete else None
    before = [month for month in complete if latest is not None and month < latest]
    trailing = tuple(before[-TRAILING_MONTHS:])
    previous = before[-1] if before else None
    visible: list[str] = []
    for month, kind in status.items():
        if kind == COMPLETE:
            visible.append(month)
        elif kind == LOW_COVERAGE and show_low_coverage:
            visible.append(month)
        elif kind == PARTIAL_MTD and show_partial_mtd:
            visible.append(month)
    return BurnWindow(latest, previous, trailing, tuple(visible), status)


def month_heading(month: str, status: str) -> str:
    """Axis and column label. Incomplete months say why they are incomplete."""
    if status == LOW_COVERAGE:
        return f"{month} · low coverage"
    if status == PARTIAL_MTD:
        return f"{month} · month to date"
    return month


def month_phrase(month: str) -> str:
    """``2026-11`` becomes ``Nov 2026``."""
    if not _MONTH.fullmatch(month):
        return month
    return f"{_MONTH_NAMES[int(month[5:7]) - 1]} {int(month[:4])}"


def layer_total(
    summary: pd.DataFrame,
    month: str,
    side: str,
    layer: str,
    entity: str | None = None,
) -> float:
    """Sum one layer for a month. A missing row is zero, so a quiet month stays in the average."""
    return _sum_amount(summary, month, side, (layer,), entity)


def side_core(
    summary: pd.DataFrame,
    month: str,
    side: str,
    entity: str | None = None,
) -> float:
    """Fixed plus variable. One-offs are not included."""
    return _sum_amount(summary, month, side, CORE_LAYERS, entity)


def combined_core(summary: pd.DataFrame, month: str) -> float:
    return side_core(summary, month, SIDE_PERSONAL) + side_core(summary, month, SIDE_BUSINESS)


def mean_months(amounts: list[float]) -> float:
    """Arithmetic mean. An empty list is missing, not zero."""
    if not amounts:
        return float("nan")
    return float(sum(amounts) / len(amounts))


def core_kpis(data: CF2Data) -> CoreKpis:
    """Personal, business, and combined core burn for the latest complete month."""
    window = burn_window(data.month_status)
    latest = window.latest
    if latest is None:
        missing = float("nan")
        return CoreKpis(None, (), missing, missing, missing, missing, missing, missing, missing)
    personal = side_core(data.mom_summary, latest, SIDE_PERSONAL)
    business = side_core(data.mom_summary, latest, SIDE_BUSINESS)
    personal_avg = _average_line(data.mom_summary, window.trailing, SIDE_PERSONAL, "Core")
    business_avg = _average_line(data.mom_summary, window.trailing, SIDE_BUSINESS, "Core")
    one_offs = layer_total(data.mom_summary, latest, SIDE_PERSONAL, LAYER_ONE_OFF) + layer_total(
        data.mom_summary, latest, SIDE_BUSINESS, LAYER_ONE_OFF
    )
    return CoreKpis(
        latest,
        window.trailing,
        personal,
        personal_avg,
        business,
        business_avg,
        personal + business,
        _add(personal_avg, business_avg),
        one_offs,
    )


def variable_baseline(data: CF2Data, side: str) -> tuple[float, float]:
    """Latest complete variable spend and its prior 3-month average."""
    window = burn_window(data.month_status)
    if window.latest is None:
        return float("nan"), float("nan")
    latest = layer_total(data.mom_summary, window.latest, side, LAYER_VARIABLE)
    average = _average_line(data.mom_summary, window.trailing, side, LAYER_VARIABLE)
    return latest, average


def slider_spec(latest: float, average: float) -> SliderSpec:
    """Target slider. The default is the 3-month average, rounded to the nearest dollar."""
    latest_value = 0.0 if _is_nan(latest) else max(0.0, latest)
    average_value = latest_value if _is_nan(average) else max(0.0, average)
    step = 1.0
    peak = max(latest_value, average_value)
    high = step if peak <= 0 else max(step, math.ceil((peak - 1e-9) / step) * step)
    default = min(high, max(0.0, float(round(average_value))))
    return SliderSpec(0.0, float(high), float(default), step)


def savings_from_target(latest: float, target: float) -> tuple[float, float]:
    """Monthly and annualized savings of trimming the latest month to ``target``.

    A negative result means the target is above the latest month.
    """
    if _is_nan(latest) or _is_nan(target):
        return float("nan"), float("nan")
    monthly = latest - target
    return monthly, monthly * 12


def scorecard(
    data: CF2Data,
    *,
    show_low_coverage: bool = False,
    show_partial_mtd: bool = False,
) -> pd.DataFrame:
    """Personal and business lines across the months on screen, plus the closed-month variance."""
    window = burn_window(
        data.month_status,
        show_low_coverage=show_low_coverage,
        show_partial_mtd=show_partial_mtd,
    )
    columns = [LINE_COLUMN, *[month_heading(month, window.status.get(month, "")) for month in window.visible]]
    columns.extend([AVG_COLUMN, DELTA_COLUMN])
    rows: list[dict[str, object]] = []
    for label, side, kind in SCORECARD_LINES:
        row: dict[str, object] = {LINE_COLUMN: label}
        for month in window.visible:
            row[month_heading(month, window.status.get(month, ""))] = _line_amount(
                data.mom_summary, month, side, kind
            )
        average = _average_line(data.mom_summary, window.trailing, side, kind)
        latest = (
            _line_amount(data.mom_summary, window.latest, side, kind)
            if window.latest is not None
            else float("nan")
        )
        row[AVG_COLUMN] = average
        row[DELTA_COLUMN] = latest - average if window.latest is not None else float("nan")
        rows.append(row)
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns)


def entity_scorecard(
    data: CF2Data,
    side: str,
    *,
    show_low_coverage: bool = False,
    show_partial_mtd: bool = False,
) -> pd.DataFrame:
    """One block of fixed, variable, core, and one-offs per entity."""
    window = burn_window(
        data.month_status,
        show_low_coverage=show_low_coverage,
        show_partial_mtd=show_partial_mtd,
    )
    headings = [month_heading(month, window.status.get(month, "")) for month in window.visible]
    columns = ["Entity", LINE_COLUMN, *headings, AVG_COLUMN, DELTA_COLUMN]
    entities = _entities(data.mom_summary, side)
    rows: list[dict[str, object]] = []
    blocks = [(entity, entity) for entity in entities]
    if len(entities) > 1:
        blocks.append(("All entities", None))
    for entity_label, entity in blocks:
        for line, kind in ENTITY_LINES:
            row: dict[str, object] = {"Entity": entity_label, LINE_COLUMN: line}
            for month, heading in zip(window.visible, headings, strict=True):
                row[heading] = _entity_line(data.mom_summary, month, side, entity, kind)
            average = _entity_average(data.mom_summary, window.trailing, side, entity, kind)
            latest = (
                _entity_line(data.mom_summary, window.latest, side, entity, kind)
                if window.latest is not None
                else float("nan")
            )
            row[AVG_COLUMN] = average
            row[DELTA_COLUMN] = latest - average if window.latest is not None else float("nan")
            rows.append(row)
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns)


def category_scorecard(
    data: CF2Data,
    side: str,
    *,
    layer: str = LAYER_ALL,
    entity: str | None = None,
    show_low_coverage: bool = False,
    show_partial_mtd: bool = False,
) -> pd.DataFrame:
    """Category rows for one side, with a 3-month average and a closed-month MoM delta."""
    window = burn_window(
        data.month_status,
        show_low_coverage=show_low_coverage,
        show_partial_mtd=show_partial_mtd,
    )
    headings = [month_heading(month, window.status.get(month, "")) for month in window.visible]
    show_entity = side == SIDE_BUSINESS
    show_layer = layer == LAYER_ALL
    lead = ["Category"]
    if show_entity:
        lead.append("Entity")
    if show_layer:
        lead.append("Layer")
    columns = [*lead, *headings, AVG_COLUMN, MOM_COLUMN, DELTA_COLUMN]
    groups = _category_groups(data.category_mom, side, layer, entity)
    rows: list[dict[str, object]] = []
    for key in groups:
        amounts = {
            month: _category_amount(data.category_mom, month, side, key)
            for month in (*window.visible, *window.trailing, window.latest, window.previous)
            if month
        }
        row: dict[str, object] = {"Category": key[2]}
        if show_entity:
            row["Entity"] = key[0]
        if show_layer:
            row["Layer"] = key[1]
        for month, heading in zip(window.visible, headings, strict=True):
            row[heading] = amounts.get(month, 0.0)
        trailing_amounts = [amounts.get(month, 0.0) for month in window.trailing]
        average = mean_months(trailing_amounts)
        latest_amount = amounts.get(window.latest, 0.0) if window.latest is not None else float("nan")
        previous_amount = amounts.get(window.previous, 0.0) if window.previous is not None else float("nan")
        row[AVG_COLUMN] = average
        row[MOM_COLUMN] = (
            latest_amount - previous_amount
            if window.latest is not None and window.previous is not None
            else float("nan")
        )
        row[DELTA_COLUMN] = latest_amount - average if window.latest is not None else float("nan")
        row["_sort"] = latest_amount if window.latest is not None else 0.0
        rows.append(row)
    if not rows:
        return pd.DataFrame(columns=columns)
    frame = pd.DataFrame(rows)
    frame = frame.sort_values(["_sort", "Category"], ascending=[False, True], kind="mergesort")
    return frame.drop(columns=["_sort"]).loc[:, columns].reset_index(drop=True)


def burn_frame(
    data: CF2Data,
    *,
    show_low_coverage: bool = False,
    show_partial_mtd: bool = False,
    include_one_offs: bool = False,
) -> pd.DataFrame:
    """Long frame for the burn chart. One row per visible month and series."""
    window = burn_window(
        data.month_status,
        show_low_coverage=show_low_coverage,
        show_partial_mtd=show_partial_mtd,
    )
    series = list(CORE_SERIES)
    if include_one_offs:
        series.extend(ONE_OFF_SERIES)
    rows: list[dict[str, object]] = []
    for month in window.visible:
        kind = window.status.get(month, "")
        for side, layer, name in series:
            rows.append(
                {
                    "Month": month,
                    "MonthLabel": month_heading(month, kind),
                    "Status": STATUS_LABEL.get(kind, kind),
                    "Side": side,
                    "Layer": layer,
                    "Series": name,
                    "LayerRank": _LAYER_RANK[layer],
                    "Amount": layer_total(data.mom_summary, month, side, layer),
                }
            )
    columns = ["Month", "MonthLabel", "Status", "Side", "Layer", "Series", "LayerRank", "Amount"]
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns)


def burn_chart(frame: pd.DataFrame) -> alt.Chart | None:
    """Stacked personal and business bars. The legend click isolates a series."""
    if frame.empty:
        return None
    labels = list(dict.fromkeys(frame["MonthLabel"].tolist()))
    present = [name for name in SERIES_COLORS if name in set(frame["Series"])]
    colors = [SERIES_COLORS[name] for name in present]
    pick = alt.selection_point(fields=["Series"], bind="legend")
    tooltip = [
        alt.Tooltip("MonthLabel:N", title="Month"),
        alt.Tooltip("Status:N", title="Status"),
        alt.Tooltip("Series:N", title=""),
        alt.Tooltip("Amount:Q", title="Amount", format="$,.2f"),
    ]
    chart = (
        alt.Chart(frame)
        .mark_bar()
        .encode(
            x=alt.X("MonthLabel:N", sort=labels, title=None, axis=alt.Axis(labelAngle=-40)),
            y=alt.Y("Amount:Q", title="Monthly burn", stack="zero"),
            color=alt.Color(
                "Series:N",
                title=None,
                scale=alt.Scale(domain=present, range=colors),
                sort=present,
            ),
            xOffset=alt.XOffset("Side:N", sort=[SIDE_PERSONAL, SIDE_BUSINESS]),
            order=alt.Order("LayerRank:Q", sort="ascending"),
            opacity=alt.condition(pick, alt.value(1), alt.value(0.18)),
            tooltip=tooltip,
        )
        .add_params(pick)
        .properties(height=320)
    )
    return chart


def mover_tables(top_movers: pd.DataFrame, side: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Increases and decreases for one side, from the published top-movers table."""
    columns = ["Entity", "Layer", "Category", "Latest", AVG_COLUMN, "Difference", "Vs 3-mo"]
    if top_movers.empty:
        empty = pd.DataFrame(columns=columns)
        return empty, empty.copy()
    work = top_movers.loc[top_movers["side"].eq(side)].copy()
    if work.empty:
        empty = pd.DataFrame(columns=columns)
        return empty, empty.copy()
    view = pd.DataFrame(
        {
            "Entity": work["entity"].map(_text).to_numpy(),
            "Layer": work["layer"].map(_text).to_numpy(),
            "Category": work["category"].map(_text).to_numpy(),
            "Latest": pd.to_numeric(work["latest_amount"], errors="coerce").to_numpy(dtype=float),
            AVG_COLUMN: pd.to_numeric(work["avg_3m"], errors="coerce").to_numpy(dtype=float),
            "Difference": pd.to_numeric(work["diff_vs_3m"], errors="coerce").to_numpy(dtype=float),
            "Vs 3-mo": pd.to_numeric(work["pct_vs_3m"], errors="coerce").mul(100).to_numpy(dtype=float),
        }
    )
    increases = view.loc[view["Difference"] >= 0].sort_values(
        "Difference", ascending=False, kind="mergesort"
    )
    decreases = view.loc[view["Difference"] < 0].sort_values(
        "Difference", ascending=True, kind="mergesort"
    )
    return (
        increases.loc[:, columns].reset_index(drop=True),
        decreases.loc[:, columns].reset_index(drop=True),
    )


def recurring_view(audit: pd.DataFrame, side: str | None = None) -> pd.DataFrame:
    """Recurring rows, largest annualized cost first. ``None`` or ``All`` keeps every side."""
    columns = [
        "Side",
        "Entity",
        "Category",
        "Merchant",
        "Months",
        "Monthly average",
        "Latest month",
        "Annualized",
    ]
    if audit.empty:
        return pd.DataFrame(columns=columns)
    work = audit
    if side in SIDES:
        work = audit.loc[audit["side"].eq(side)]
    if work.empty:
        return pd.DataFrame(columns=columns)
    view = pd.DataFrame(
        {
            "Side": work["side"].map(_text).to_numpy(),
            "Entity": work["entity"].map(_text).to_numpy(),
            "Category": work["category"].map(_text).to_numpy(),
            "Merchant": work["merchant"].map(_text).to_numpy(),
            "Months": pd.to_numeric(work["months_seen"], errors="coerce").to_numpy(dtype=float),
            "Monthly average": pd.to_numeric(work["monthly_avg"], errors="coerce").to_numpy(dtype=float),
            "Latest month": pd.to_numeric(work["latest_month_amount"], errors="coerce").to_numpy(dtype=float),
            "Annualized": pd.to_numeric(work["annualized_est"], errors="coerce").to_numpy(dtype=float),
        }
    )
    view = view.sort_values(["Annualized", "Merchant"], ascending=[False, True], kind="mergesort")
    return view.loc[:, columns].reset_index(drop=True)


def split_checking(checking: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Included outflows, then rows whose category is marked ``[excluded]``."""
    if checking.empty:
        return checking.copy(), checking.copy()
    excluded = checking["category"].map(_is_excluded)
    return (
        checking.loc[~excluded].reset_index(drop=True),
        checking.loc[excluded].reset_index(drop=True),
    )


def oneoffs_view(log: pd.DataFrame) -> pd.DataFrame:
    """One-offs newest first."""
    columns = ["Month", "Date", "Side", "Entity", "Category", "Merchant", "Amount", "Notes"]
    if log.empty:
        return pd.DataFrame(columns=columns)
    view = pd.DataFrame(
        {
            "Month": log["month"].map(_text).to_numpy(),
            "Date": pd.to_datetime(log["date"], errors="coerce"),
            "Side": log["side"].map(_text).to_numpy(),
            "Entity": log["entity"].map(_text).to_numpy(),
            "Category": log["category"].map(_text).to_numpy(),
            "Merchant": log["merchant"].map(_text).to_numpy(),
            "Amount": pd.to_numeric(log["amount"], errors="coerce").to_numpy(dtype=float),
            "Notes": log["notes"].map(_text).to_numpy(),
        }
    )
    view = view.sort_values(["Date", "Amount"], ascending=[False, False], kind="mergesort")
    return view.loc[:, columns].reset_index(drop=True)


def status_view(month_status: pd.DataFrame) -> pd.DataFrame:
    """Month status with the words the page uses for incomplete months."""
    columns = ["Month", "Status", "Note"]
    if month_status.empty:
        return pd.DataFrame(columns=columns)
    frame = month_status.sort_values("month", kind="mergesort")
    return pd.DataFrame(
        {
            "Month": frame["month"].map(_text).to_numpy(),
            "Status": frame["status"].map(lambda value: STATUS_LABEL.get(_text(value), _text(value))).to_numpy(),
            "Note": frame["note"].map(_text).to_numpy(),
        },
        columns=columns,
    ).reset_index(drop=True)


def meta_view(meta: Mapping[str, str]) -> pd.DataFrame:
    return pd.DataFrame({"Key": list(meta.keys()), "Value": [meta[key] for key in meta]})


def render_cf2() -> None:
    """Draw the CF2 page. Login has already run in the entrypoint."""
    load = resolve_cf2()
    if load.source_label == "none":
        st.info(NO_CF2)
        return
    if load.warning:
        st.warning(load.warning)
    if load.is_sample:
        st.warning(SAMPLE_BANNER)
    if _unusable(load):
        return

    st.caption(PAGE_CAPTION)
    st.caption(CORE_CAPTION)
    as_of = _text(load.meta.get("as_of", ""))
    if as_of:
        st.caption(f"As of {as_of}.")
    _render_kpis(core_kpis(load))
    show_low, show_mtd, show_one_offs = _controls()
    if show_low:
        st.caption(LOW_COVERAGE_ON)
    if show_mtd:
        st.caption(MTD_ON)
    _render_trend(load, show_low=show_low, show_mtd=show_mtd, show_one_offs=show_one_offs)
    _render_scorecard(load, show_low=show_low, show_mtd=show_mtd)
    _render_breakout(load, show_low=show_low, show_mtd=show_mtd)
    _render_movers(load.top_movers)
    _render_sandbox(load)
    _render_audits(load)
    st.caption(f"Source: {load.source_label}.")


def _render_kpis(kpis: CoreKpis) -> None:
    if kpis.latest_month is None:
        st.info("No complete month is on file, so burn averages are blank.")
        return
    phrase = month_phrase(kpis.latest_month)
    trailing = ", ".join(month_phrase(month) for month in kpis.trailing_months)
    st.html(KPI_COMPARISON_STYLE)
    with st.container(key="cf_kpis"):
        personal, business, combined, one_offs = st.columns(4)
        _core_metric(
            personal,
            "Personal core burn",
            kpis.personal,
            kpis.personal_delta(),
            f"Fixed plus variable in {phrase}.",
        )
        _core_metric(
            business,
            "Business core burn",
            kpis.business,
            kpis.business_delta(),
            f"Fixed plus variable in {phrase}, across entities.",
        )
        _core_metric(
            combined,
            "Combined core burn",
            kpis.combined,
            kpis.combined_delta(),
            f"Personal plus business in {phrase}.",
        )
        one_offs.metric(
            "One-offs",
            format_money(kpis.one_offs),
            delta="Kept out of core burn",
            delta_color="off",
            delta_arrow="off",
            border=True,
            help=f"One-offs in {phrase}. They are not part of core burn.",
        )
    if trailing:
        st.caption(f"Latest complete month is {phrase}. The average behind the arrows is {trailing}.")
    else:
        st.caption(f"Latest complete month is {phrase}. There is no earlier complete month to average.")
    st.caption(AVERAGE_CAPTION)


def _core_metric(column, label: str, value: float, delta: float, help_text: str) -> None:
    kwargs: dict[str, object] = {"border": True, "help": help_text}
    if not _is_nan(delta):
        kwargs["delta"] = format_money(delta)
        kwargs["delta_description"] = DELTA_COLUMN
        if abs(delta) < 0.005:
            kwargs["delta_color"] = "off"
            kwargs["delta_arrow"] = "off"
        else:
            kwargs["delta_color"] = "inverse"
    column.metric(label, format_money(value), **kwargs)


def _controls() -> tuple[bool, bool, bool]:
    left, middle, right = st.columns(3)
    if "cf2_show_low_coverage" not in st.session_state:
        st.session_state["cf2_show_low_coverage"] = False
    if "cf2_show_mtd" not in st.session_state:
        st.session_state["cf2_show_mtd"] = False
    if "cf2_show_oneoffs" not in st.session_state:
        st.session_state["cf2_show_oneoffs"] = False
    with left:
        show_low = st.toggle("Show low-coverage months", key="cf2_show_low_coverage")
    with middle:
        show_mtd = st.toggle("Show month-to-date", key="cf2_show_mtd")
    with right:
        show_one_offs = st.toggle("Include one-offs in the chart", key="cf2_show_oneoffs")
    return bool(show_low), bool(show_mtd), bool(show_one_offs)


def _render_trend(
    data: CF2Data,
    *,
    show_low: bool,
    show_mtd: bool,
    show_one_offs: bool,
) -> None:
    st.subheader("Month-over-month burn")
    st.caption(CHART_CAPTION)
    if show_one_offs:
        st.caption(ONE_OFF_CHART)
    frame = burn_frame(
        data,
        show_low_coverage=show_low,
        show_partial_mtd=show_mtd,
        include_one_offs=show_one_offs,
    )
    chart = burn_chart(frame)
    if chart is None:
        st.caption("No months to chart.")
        return
    st.altair_chart(chart, width="stretch")


def _render_scorecard(data: CF2Data, *, show_low: bool, show_mtd: bool) -> None:
    st.subheader("Burn scorecard")
    st.caption(SCORECARD_CAPTION)
    view = scorecard(data, show_low_coverage=show_low, show_partial_mtd=show_mtd)
    if view.empty:
        st.caption("No months to score.")
        return
    money = [column for column in view.columns if column != LINE_COLUMN]
    show_money_table(view, money, row_styles=_line_styles(view[LINE_COLUMN]), bold_columns=(LINE_COLUMN,))


def _render_breakout(data: CF2Data, *, show_low: bool, show_mtd: bool) -> None:
    st.subheader("Personal and business")
    personal, business = st.tabs(["Personal", "Business"])
    with personal:
        st.caption("Personal spending. Core is fixed plus variable.")
        _category_block(data, SIDE_PERSONAL, show_low=show_low, show_mtd=show_mtd)
    with business:
        st.caption("Business spending by entity. Core is fixed plus variable.")
        entities = entity_scorecard(
            data,
            SIDE_BUSINESS,
            show_low_coverage=show_low,
            show_partial_mtd=show_mtd,
        )
        if entities.empty:
            st.caption("No business entities on file.")
        else:
            money = [column for column in entities.columns if column not in {"Entity", LINE_COLUMN}]
            show_money_table(
                entities,
                money,
                row_styles=_line_styles(entities[LINE_COLUMN]),
                bold_columns=("Entity", LINE_COLUMN),
            )
        _category_block(data, SIDE_BUSINESS, show_low=show_low, show_mtd=show_mtd)


def _category_block(data: CF2Data, side: str, *, show_low: bool, show_mtd: bool) -> None:
    layer_key = f"cf2_layer_{side.casefold()}"
    if layer_key not in st.session_state:
        st.session_state[layer_key] = LAYER_ALL
    layer = st.radio(
        "Layer",
        [LAYER_FIXED, LAYER_VARIABLE, LAYER_ALL],
        horizontal=True,
        key=layer_key,
    )
    entity: str | None = None
    if side == SIDE_BUSINESS:
        names = _entities(data.mom_summary, side)
        entity_key = "cf2_business_entity"
        options = ["All entities", *names]
        if entity_key not in st.session_state or st.session_state[entity_key] not in options:
            st.session_state[entity_key] = "All entities"
        picked = st.selectbox("Entity", options, key=entity_key)
        if picked != "All entities":
            entity = str(picked)
    st.caption(CATEGORY_CAPTION)
    view = category_scorecard(
        data,
        side,
        layer=str(layer),
        entity=entity,
        show_low_coverage=show_low,
        show_partial_mtd=show_mtd,
    )
    if view.empty:
        st.caption("No categories in this filter.")
        return
    money = [column for column in view.columns if column not in {"Category", "Entity", "Layer"}]
    show_money_table(view, money)


def _render_movers(top_movers: pd.DataFrame) -> None:
    st.subheader("Top movers")
    st.caption(MOVER_CAPTION)
    personal, business = st.columns(2)
    with personal:
        st.markdown("**Personal**")
        _mover_column(top_movers, SIDE_PERSONAL)
    with business:
        st.markdown("**Business**")
        _mover_column(top_movers, SIDE_BUSINESS)


def _mover_column(top_movers: pd.DataFrame, side: str) -> None:
    increases, decreases = mover_tables(top_movers, side)
    st.caption("Increases")
    _mover_table(increases, "No increases versus the 3-month average.")
    st.caption("Decreases")
    _mover_table(decreases, "No decreases versus the 3-month average.")


def _mover_table(view: pd.DataFrame, empty: str) -> None:
    if view.empty:
        st.caption(empty)
        return
    show_money_table(view, ["Latest", AVG_COLUMN, "Difference"], percent_columns=("Vs 3-mo",), percent_format="%.1f%%")


def _render_sandbox(data: CF2Data) -> None:
    st.subheader("Variable spend target")
    st.caption(SANDBOX_CAPTION)
    window = burn_window(data.month_status)
    if window.latest is None:
        st.caption("No complete month is available for a target.")
        return
    phrase = month_phrase(window.latest)
    left, right = st.columns(2)
    personal_latest, personal_average = variable_baseline(data, SIDE_PERSONAL)
    business_latest, business_average = variable_baseline(data, SIDE_BUSINESS)
    with left:
        personal_target = _target_slider(SIDE_PERSONAL, personal_latest, personal_average, phrase)
    with right:
        business_target = _target_slider(SIDE_BUSINESS, business_latest, business_average, phrase)
    personal_monthly, _ = savings_from_target(personal_latest, personal_target)
    business_monthly, _ = savings_from_target(business_latest, business_target)
    combined_monthly = _add(personal_monthly, business_monthly)
    combined_annual = combined_monthly * 12 if not _is_nan(combined_monthly) else float("nan")
    total_left, total_right = st.columns(2)
    total_left.metric("Combined monthly savings", format_signed_money(combined_monthly), border=True)
    total_right.metric("Combined annualized savings", format_signed_money(combined_annual), border=True)
    st.caption("A negative savings figure means the target is above the latest complete month.")


def _target_slider(side: str, latest: float, average: float, phrase: str) -> float:
    st.markdown(f"**{side} variable**")
    average_text = format_money(average)
    st.caption(f"{phrase} variable spend is {format_money(latest)}. The 3-month average is {average_text}.")
    spec = slider_spec(latest, average)
    key = f"cf2_target_{side.casefold()}"
    if key not in st.session_state:
        st.session_state[key] = spec.default
    else:
        stored = float(st.session_state[key])
        if stored < spec.minimum or stored > spec.maximum:
            st.session_state[key] = spec.default
    target = st.slider(
        f"{side} variable target",
        min_value=spec.minimum,
        max_value=spec.maximum,
        step=spec.step,
        key=key,
    )
    monthly, annual = savings_from_target(latest, float(target))
    st.metric("Monthly savings", format_signed_money(monthly), border=True)
    st.metric("Annualized", format_signed_money(annual), border=True)
    return float(target)


def _render_audits(data: CF2Data) -> None:
    _render_recurring(data.recurring_audit)
    _render_checking(data.checking_summary)
    _render_oneoffs(data.oneoffs_log)
    _render_coverage(data)


def _render_recurring(audit: pd.DataFrame) -> None:
    with st.expander("Recurring cost audit", expanded=False):
        st.caption("Sorted by annualized cost. This is the run rate of merchants that keep showing up.")
        if "cf2_recurring_side" not in st.session_state:
            st.session_state["cf2_recurring_side"] = "All"
        side = st.radio(
            "Side",
            ["All", SIDE_PERSONAL, SIDE_BUSINESS],
            horizontal=True,
            key="cf2_recurring_side",
        )
        picked = None if side == "All" else str(side)
        view = recurring_view(audit, picked)
        if view.empty:
            st.caption("No recurring rows in this filter.")
            return
        show_money_table(view, ["Monthly average", "Latest month", "Annualized"])


def _render_checking(checking: pd.DataFrame) -> None:
    with st.expander("Checking Outflows (BOA 9554)", expanded=False):
        st.caption(CHECKING_CAPTION)
        included, excluded = split_checking(checking)
        st.markdown("**Included**")
        _checking_table(included, "No included checking outflows.")
        st.markdown("**Excluded**")
        _checking_table(excluded, "No excluded transfers or payments.")


def _checking_table(frame: pd.DataFrame, empty: str) -> None:
    if frame.empty:
        st.caption(empty)
        return
    view = pd.DataFrame(
        {
            "Month": frame["month"].map(_text).to_numpy(),
            "Category": frame["category"].map(_text).to_numpy(),
            "Amount": pd.to_numeric(frame["amount"], errors="coerce").to_numpy(dtype=float),
            "Transactions": pd.to_numeric(frame["txn_count"], errors="coerce").to_numpy(dtype=float),
            "Notes": frame["notes"].map(_text).to_numpy(),
        }
    )
    show_money_table(view, ["Amount"])


def _render_oneoffs(log: pd.DataFrame) -> None:
    with st.expander("One-offs excluded from core burn", expanded=False):
        st.caption("These rows are real spend, and they are kept out of core burn so a one-time cost does not reset the run rate.")
        view = oneoffs_view(log)
        if view.empty:
            st.caption("No one-offs on file.")
            return
        show_money_table(view, ["Amount"])


def _render_coverage(data: CF2Data) -> None:
    with st.expander("Data coverage and notes", expanded=False):
        st.caption(COVERAGE_CAPTION)
        status = status_view(data.month_status)
        if status.empty:
            st.caption("No month status on file.")
        else:
            st.dataframe(status, width="stretch", hide_index=True)
        meta = meta_view(data.meta)
        if meta.empty:
            st.caption("No notes on file.")
        else:
            st.dataframe(meta, width="stretch", hide_index=True)


def _from_text(text: str, label: str, is_sample: bool) -> CF2Data:
    try:
        parsed = parse_cf2(text)
    except FinanceDataError as exc:
        return empty_cf2(label, is_sample, str(exc))
    except Exception:
        return empty_cf2(label, is_sample, _UNREADABLE)
    parsed.source_label = label
    parsed.is_sample = is_sample
    return parsed


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise FinanceDataError(_UNREADABLE) from exc


@st.cache_data(show_spinner=False)
def _parse_cf2_cached(text: str) -> tuple:
    return _parse_cf2(text)


def _parse_cf2(text: str) -> tuple:
    blocks = _split_tables(text)
    missing = [name for name in ("meta", "month_status", "mom_summary") if name not in blocks]
    if missing:
        raise FinanceDataError("The CF2 file is missing a required table: " + ", ".join(missing) + ".")
    meta = _parse_meta(blocks["meta"])
    month_status, status_warning = _parse_status(blocks["month_status"])
    summary, summary_warning = _parse_summary(blocks["mom_summary"])
    categories, category_warning = _parse_optional(
        blocks.get("category_mom"), _parse_categories, lambda: _empty(CATEGORY_COLUMNS, ("amount",), ("txn_count",))
    )
    movers, mover_warning = _parse_optional(
        blocks.get("top_movers"),
        _parse_movers,
        lambda: _empty(MOVER_COLUMNS, ("latest_amount", "avg_3m", "diff_vs_3m", "pct_vs_3m"), ()),
    )
    recurring, recurring_warning = _parse_optional(
        blocks.get("recurring_audit"),
        _parse_recurring,
        lambda: _empty(RECURRING_COLUMNS, ("monthly_avg", "latest_month_amount", "annualized_est"), ("months_seen",)),
    )
    oneoffs, oneoff_warning = _parse_optional(
        blocks.get("oneoffs_log"), _parse_oneoffs, lambda: _empty(ONEOFF_COLUMNS, ("amount",), ())
    )
    checking, checking_warning = _parse_optional(
        blocks.get("checking_summary"),
        _parse_checking,
        lambda: _empty(CHECKING_COLUMNS, ("amount",), ("txn_count",)),
    )
    warning = _join(
        status_warning,
        summary_warning,
        category_warning,
        mover_warning,
        recurring_warning,
        oneoff_warning,
        checking_warning,
    )
    return meta, month_status, summary, categories, movers, recurring, oneoffs, checking, warning


def _split_tables(text: str) -> dict[str, str]:
    """Split on marker rows. A repeated name keeps the later block."""
    tables: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.lstrip("\ufeff").splitlines():
        name = _marker_name(line)
        if name is not None:
            current = name
            tables[current] = []
            continue
        if current is None or line.strip() == "":
            continue
        tables[current].append(line)
    return {name: "\n".join(lines) for name, lines in tables.items()}


def _marker_name(line: str) -> str | None:
    stripped = line.strip()
    prefix = MARKER + ","
    if not stripped.startswith(prefix):
        return None
    name = stripped[len(prefix) :].strip()
    return name or None


def _parse_optional(text: str | None, parser, empty):
    if text is None:
        return empty(), None
    try:
        return parser(text)
    except FinanceDataError as exc:
        return empty(), str(exc)


def _parse_meta(text: str) -> dict[str, str]:
    frame = _read_block(text)
    missing = [column for column in META_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + "meta table: " + ", ".join(missing) + ".")
    meta: dict[str, str] = {}
    if frame.empty:
        return meta
    for _, row in frame.iterrows():
        key = _text(row["key"])
        if key == "":
            continue
        meta[key] = _text(row["value"])
    return meta


def _parse_status(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, STATUS_COLUMNS, "month status")
    if frame is None:
        return _empty(STATUS_COLUMNS, (), ()), None
    months = frame["month"].map(_month_text)
    kinds = frame["status"].map(_status_text)
    bad_month = ~months.map(lambda value: _MONTH.fullmatch(value) is not None)
    bad_status = kinds.eq("")
    keep = ~(bad_month | bad_status)
    kept = pd.DataFrame(
        {
            "month": months.loc[keep].astype("string"),
            "status": kinds.loc[keep].astype("string"),
            "note": frame.loc[keep, "note"].map(_text).astype("string"),
        }
    )
    dupes = int(kept["month"].duplicated().sum()) if not kept.empty else 0
    if not kept.empty:
        kept = kept.drop_duplicates("month", keep="first")
        kept = kept.sort_values("month", kind="mergesort").reset_index(drop=True)
    warning = _join(
        _drop_sentence(int(bad_month.sum()), "the month could not be read"),
        _drop_sentence(int((bad_status & ~bad_month).sum()), "the status could not be read"),
        _drop_sentence(dupes, "it repeated a month"),
    )
    if kept.empty:
        return _empty(STATUS_COLUMNS, (), ()), warning
    return kept, warning


def _parse_summary(text: str) -> tuple[pd.DataFrame, str | None]:
    return _parse_flow(text, SUMMARY_COLUMNS, "summary", with_category=False)


def _parse_categories(text: str) -> tuple[pd.DataFrame, str | None]:
    return _parse_flow(text, CATEGORY_COLUMNS, "category", with_category=True)


def _parse_flow(
    text: str,
    columns: tuple[str, ...],
    table: str,
    *,
    with_category: bool,
) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, columns, table)
    if frame is None:
        return _empty(columns, ("amount",), ("txn_count",)), None
    months = frame["month"].map(_month_text)
    sides = frame["side"].map(_side_text)
    layers = frame["layer"].map(_layer_text)
    amounts = frame["amount"].map(_number)
    counts, bad_counts = _counts(frame["txn_count"])
    entities = frame["entity"].map(_text)
    bad_month = ~months.map(lambda value: _MONTH.fullmatch(value) is not None)
    bad_side = sides.eq("")
    bad_layer = layers.eq("")
    bad_entity = entities.eq("")
    bad_amount = amounts.map(_is_nan)
    bad_category = frame["category"].map(_text).eq("") if with_category else pd.Series(False, index=frame.index)
    keep = ~(bad_month | bad_side | bad_layer | bad_entity | bad_amount | bad_category)
    kept = pd.DataFrame(
        {
            "month": months.loc[keep].to_numpy(),
            "side": sides.loc[keep].to_numpy(),
            "entity": entities.loc[keep].to_numpy(),
            "layer": layers.loc[keep].to_numpy(),
            "amount": amounts.loc[keep].astype(float).to_numpy(),
            "txn_count": counts.loc[keep].astype(int).to_numpy(),
        },
        index=frame.index[keep],
    )
    if with_category:
        kept.insert(4, "category", frame.loc[keep, "category"].map(_text).to_numpy())
    keys = ["month", "side", "entity", "layer", *(["category"] if with_category else [])]
    dupes = int(kept.duplicated(keys).sum()) if not kept.empty else 0
    if not kept.empty:
        kept = kept.drop_duplicates(keys, keep="first").reset_index(drop=True)
        for column in ("month", "side", "entity", "layer"):
            kept[column] = kept[column].astype("string")
        if with_category:
            kept["category"] = kept["category"].astype("string")
    warning = _join(
        _drop_sentence(int((bad_month | bad_side | bad_layer | bad_entity | bad_category).sum()), "a label could not be read"),
        _drop_sentence(int((bad_amount & ~(bad_month | bad_side | bad_layer | bad_entity | bad_category)).sum()), "an amount could not be read"),
        _issue_sentence(bad_counts, "transaction count"),
        _drop_sentence(dupes, "it repeated a row"),
    )
    if kept.empty:
        return _empty(columns, ("amount",), ("txn_count",)), warning
    return kept.loc[:, list(columns)].reset_index(drop=True), warning


def _parse_movers(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, MOVER_COLUMNS, "top movers")
    if frame is None:
        return _empty(MOVER_COLUMNS, ("latest_amount", "avg_3m", "diff_vs_3m", "pct_vs_3m"), ()), None
    sides = frame["side"].map(_side_text)
    layers = frame["layer"].map(_layer_text)
    latest_amount = frame["latest_amount"].map(_number)
    average = frame["avg_3m"].map(_number)
    difference = frame["diff_vs_3m"].map(_number)
    percent = frame["pct_vs_3m"].map(_optional_number)
    bad = sides.eq("") | layers.eq("") | frame["entity"].map(_text).eq("") | frame["category"].map(_text).eq("")
    bad = bad | latest_amount.map(_is_nan) | average.map(_is_nan) | ~frame["latest_month"].map(_month_text).map(
        lambda value: _MONTH.fullmatch(value) is not None
    )
    keep = ~bad
    diff_values = difference.loc[keep].astype(float)
    missing_diff = diff_values.map(_is_nan)
    diff_values = diff_values.where(~missing_diff, latest_amount.loc[keep] - average.loc[keep])
    kept = pd.DataFrame(
        {
            "side": sides.loc[keep].astype("string").to_numpy(),
            "entity": frame.loc[keep, "entity"].map(_text).astype("string").to_numpy(),
            "layer": layers.loc[keep].astype("string").to_numpy(),
            "category": frame.loc[keep, "category"].map(_text).astype("string").to_numpy(),
            "latest_month": frame.loc[keep, "latest_month"].map(_month_text).astype("string").to_numpy(),
            "latest_amount": latest_amount.loc[keep].astype(float).to_numpy(),
            "avg_3m": average.loc[keep].astype(float).to_numpy(),
            "diff_vs_3m": diff_values.astype(float).to_numpy(),
            "pct_vs_3m": percent.loc[keep].astype(float).to_numpy(),
        }
    )
    warning = _drop_sentence(int(bad.sum()), "a mover row could not be read")
    if kept.empty:
        return _empty(MOVER_COLUMNS, ("latest_amount", "avg_3m", "diff_vs_3m", "pct_vs_3m"), ()), warning
    return kept.reset_index(drop=True), warning


def _parse_recurring(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, RECURRING_COLUMNS, "recurring audit")
    if frame is None:
        return _empty(RECURRING_COLUMNS, ("monthly_avg", "latest_month_amount", "annualized_est"), ("months_seen",)), None
    sides = frame["side"].map(_side_text)
    monthly = frame["monthly_avg"].map(_number)
    latest = frame["latest_month_amount"].map(_number)
    annual = frame["annualized_est"].map(_number)
    counts, bad_counts = _counts(frame["months_seen"])
    bad = (
        sides.eq("")
        | frame["entity"].map(_text).eq("")
        | frame["category"].map(_text).eq("")
        | monthly.map(_is_nan)
        | latest.map(_is_nan)
        | annual.map(_is_nan)
    )
    keep = ~bad
    kept = pd.DataFrame(
        {
            "side": sides.loc[keep].astype("string").to_numpy(),
            "entity": frame.loc[keep, "entity"].map(_text).astype("string").to_numpy(),
            "category": frame.loc[keep, "category"].map(_text).astype("string").to_numpy(),
            "merchant": frame.loc[keep, "merchant"].map(_text).astype("string").to_numpy(),
            "months_seen": counts.loc[keep].astype(int).to_numpy(),
            "monthly_avg": monthly.loc[keep].astype(float).to_numpy(),
            "latest_month_amount": latest.loc[keep].astype(float).to_numpy(),
            "annualized_est": annual.loc[keep].astype(float).to_numpy(),
        }
    )
    warning = _join(
        _drop_sentence(int(bad.sum()), "a recurring row could not be read"),
        _issue_sentence(bad_counts, "months-seen count"),
    )
    if kept.empty:
        return _empty(RECURRING_COLUMNS, ("monthly_avg", "latest_month_amount", "annualized_est"), ("months_seen",)), warning
    return kept.reset_index(drop=True), warning


def _parse_oneoffs(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, ONEOFF_COLUMNS, "one-offs")
    if frame is None:
        return _empty(ONEOFF_COLUMNS, ("amount",), ()), None
    months = frame["month"].map(_month_text)
    sides = frame["side"].map(_side_text)
    amounts = frame["amount"].map(_number)
    bad_month = ~months.map(lambda value: _MONTH.fullmatch(value) is not None)
    bad = bad_month | sides.eq("") | amounts.map(_is_nan) | frame["category"].map(_text).eq("")
    keep = ~bad
    kept = pd.DataFrame(
        {
            "month": months.loc[keep].astype("string").to_numpy(),
            "date": frame.loc[keep, "date"].map(_text).astype("string").to_numpy(),
            "side": sides.loc[keep].astype("string").to_numpy(),
            "entity": frame.loc[keep, "entity"].map(_text).astype("string").to_numpy(),
            "category": frame.loc[keep, "category"].map(_text).astype("string").to_numpy(),
            "merchant": frame.loc[keep, "merchant"].map(_text).astype("string").to_numpy(),
            "amount": amounts.loc[keep].astype(float).to_numpy(),
            "notes": frame.loc[keep, "notes"].map(_text).astype("string").to_numpy(),
        }
    )
    warning = _drop_sentence(int(bad.sum()), "a one-off row could not be read")
    if kept.empty:
        return _empty(ONEOFF_COLUMNS, ("amount",), ()), warning
    return kept.reset_index(drop=True), warning


def _parse_checking(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, CHECKING_COLUMNS, "checking")
    if frame is None:
        return _empty(CHECKING_COLUMNS, ("amount",), ("txn_count",)), None
    months = frame["month"].map(_month_text)
    amounts = frame["amount"].map(_number)
    counts, bad_counts = _counts(frame["txn_count"])
    bad_month = ~months.map(lambda value: _MONTH.fullmatch(value) is not None)
    bad_category = frame["category"].map(_text).eq("")
    bad_amount = amounts.map(_is_nan)
    keep = ~(bad_month | bad_category | bad_amount)
    kept = pd.DataFrame(
        {
            "month": months.loc[keep].astype("string").to_numpy(),
            "category": frame.loc[keep, "category"].map(_text).astype("string").to_numpy(),
            "amount": amounts.loc[keep].astype(float).to_numpy(),
            "txn_count": counts.loc[keep].astype(int).to_numpy(),
            "notes": frame.loc[keep, "notes"].map(_text).astype("string").to_numpy(),
        }
    )
    warning = _join(
        _drop_sentence(int((bad_month | bad_category | bad_amount).sum()), "a checking row could not be read"),
        _issue_sentence(bad_counts, "transaction count"),
    )
    if kept.empty:
        return _empty(CHECKING_COLUMNS, ("amount",), ("txn_count",)), warning
    return kept.reset_index(drop=True), warning


def _prepare(text: str, columns: tuple[str, ...], table: str) -> pd.DataFrame | None:
    frame = _read_block(text)
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + table + " table: " + ", ".join(missing) + ".")
    if frame.empty:
        return None
    work = frame.apply(lambda column: column.map(_text))
    work = work.loc[~work.eq("").all(axis=1)].copy()
    if work.empty:
        return None
    return work


def _read_block(text: str) -> pd.DataFrame:
    stripped = text.strip()
    if stripped == "":
        return pd.DataFrame()
    try:
        frame = pd.read_csv(io.StringIO(stripped), dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        raise FinanceDataError(_UNPARSED) from exc
    except pd.errors.ParserError as exc:
        raise FinanceDataError(_UNPARSED) from exc
    frame.columns = [_header(column) for column in frame.columns]
    return frame


def _empty(columns: tuple[str, ...], amounts: tuple[str, ...], counts: tuple[str, ...]) -> pd.DataFrame:
    data: dict[str, pd.Series] = {}
    for column in columns:
        if column in amounts:
            data[column] = pd.Series(dtype="float64")
        elif column in counts:
            data[column] = pd.Series(dtype="int64")
        else:
            data[column] = pd.Series(dtype="string")
    return pd.DataFrame(data)


def _sum_amount(
    summary: pd.DataFrame,
    month: str,
    side: str,
    layers: tuple[str, ...],
    entity: str | None,
) -> float:
    if summary.empty:
        return 0.0
    work = summary.loc[
        summary["month"].eq(month) & summary["side"].eq(side) & summary["layer"].isin(layers)
    ]
    if entity is not None:
        work = work.loc[work["entity"].eq(entity)]
    if work.empty:
        return 0.0
    return float(pd.to_numeric(work["amount"], errors="coerce").fillna(0).sum())


def _line_amount(summary: pd.DataFrame, month: str, side: str | None, kind: str) -> float:
    if side is None:
        return combined_core(summary, month)
    if kind == "Core":
        return side_core(summary, month, side)
    return layer_total(summary, month, side, kind)


def _average_line(
    summary: pd.DataFrame,
    months: tuple[str, ...],
    side: str | None,
    kind: str,
) -> float:
    return mean_months([_line_amount(summary, month, side, kind) for month in months])


def _entity_line(
    summary: pd.DataFrame,
    month: str,
    side: str,
    entity: str | None,
    kind: str,
) -> float:
    if kind == "Core":
        return side_core(summary, month, side, entity)
    return layer_total(summary, month, side, kind, entity)


def _entity_average(
    summary: pd.DataFrame,
    months: tuple[str, ...],
    side: str,
    entity: str | None,
    kind: str,
) -> float:
    return mean_months([_entity_line(summary, month, side, entity, kind) for month in months])


def _entities(summary: pd.DataFrame, side: str) -> list[str]:
    if summary.empty:
        return []
    names = summary.loc[summary["side"].eq(side), "entity"].map(_text)
    return sorted({name for name in names if name})


def _category_groups(
    categories: pd.DataFrame,
    side: str,
    layer: str,
    entity: str | None,
) -> list[tuple[str, str, str]]:
    if categories.empty:
        return []
    work = categories.loc[categories["side"].eq(side)]
    if layer in LAYERS:
        work = work.loc[work["layer"].eq(layer)]
    if entity is not None:
        work = work.loc[work["entity"].eq(entity)]
    if work.empty:
        return []
    keys = {
        (_text(row.entity), _text(row.layer), _text(row.category))
        for row in work.itertuples(index=False)
        if _text(row.category)
    }
    return sorted(keys, key=lambda item: (item[2], item[0], item[1]))


def _category_amount(
    categories: pd.DataFrame,
    month: str,
    side: str,
    key: tuple[str, str, str],
) -> float:
    entity, layer, category = key
    work = categories.loc[
        categories["month"].eq(month)
        & categories["side"].eq(side)
        & categories["entity"].eq(entity)
        & categories["layer"].eq(layer)
        & categories["category"].eq(category)
    ]
    if work.empty:
        return 0.0
    return float(pd.to_numeric(work["amount"], errors="coerce").fillna(0).sum())


def _line_styles(lines: pd.Series) -> list[str]:
    styles: list[str] = []
    for line in lines:
        text = _text(line)
        if text.endswith("Core"):
            styles.append(_CORE_STYLE)
        elif "One-off" in text:
            styles.append(_ONE_OFF_STYLE)
        else:
            styles.append("")
    return styles


def _unusable(load: CF2Data) -> bool:
    if not load.mom_summary.empty or not load.warning:
        return False
    return any(piece in load.warning for piece in _FILE_PROBLEMS)


def _add(left: float, right: float) -> float:
    if _is_nan(left) or _is_nan(right):
        return float("nan")
    return left + right


def _counts(series: pd.Series) -> tuple[pd.Series, int]:
    parsed = series.map(_count)
    bad = int(sum(value is None and _text(raw) != "" for value, raw in zip(parsed, series, strict=True)))
    values = [0 if value is None else value for value in parsed]
    return pd.Series(values, index=series.index, dtype="int64"), bad


def _header(value: object) -> str:
    return re.sub(r"[\s-]+", "_", _text(value).lower())


def _month_text(value: object) -> str:
    return _text(value)[:7]


def _side_text(value: object) -> str:
    key = _text(value).casefold()
    if key == "personal":
        return SIDE_PERSONAL
    if key == "business":
        return SIDE_BUSINESS
    return ""


def _layer_text(value: object) -> str:
    key = _text(value).casefold().replace("_", "-").replace(" ", "-")
    if key == "fixed":
        return LAYER_FIXED
    if key == "variable":
        return LAYER_VARIABLE
    if key in {"one-off", "one-offs", "oneoff", "oneoffs"}:
        return LAYER_ONE_OFF
    return ""


def _status_text(value: object) -> str:
    key = _text(value).casefold().replace(" ", "_").replace("-", "_")
    if key in {"complete", "closed"}:
        return COMPLETE
    if key in {"low_coverage", "lowcoverage"}:
        return LOW_COVERAGE
    if key in {"partial_mtd", "partialmtd", "mtd"}:
        return PARTIAL_MTD
    return ""


def _is_excluded(value: object) -> bool:
    return _text(value).casefold().startswith("[excluded]")


def _optional_number(value: object) -> float:
    if _text(value) == "":
        return float("nan")
    return _number(value)


def _count(value: object) -> int | None:
    number = _number(value) if _text(value) != "" else 0.0
    if _is_nan(number):
        return None
    return int(number)


def _number(value: object) -> float:
    if isinstance(value, bool) or value is None:
        return float("nan")
    if isinstance(value, (int, float)):
        number = float(value)
        return number if _finite(number) else float("nan")
    text = _text(value).replace("$", "").replace(",", "").replace("%", "")
    if text in {"", "—", "-"}:
        return float("nan")
    try:
        number = float(text)
    except ValueError:
        return float("nan")
    return number if _finite(number) else float("nan")


def _finite(value: float) -> bool:
    return value == value and value not in {float("inf"), float("-inf")}


def _is_nan(value: float) -> bool:
    return isinstance(value, float) and not _finite(value)


def _text(value: object) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except TypeError:
        return str(value).strip()
    return str(value).strip()


def _join(*parts: str | None) -> str | None:
    text = " ".join(part for part in parts if part)
    return text or None


def _drop_sentence(count: int, reason: str) -> str | None:
    if count <= 0:
        return None
    noun = "row" if count == 1 else "rows"
    verb = "was" if count == 1 else "were"
    return f"{count} {noun} {verb} dropped because {reason}."


def _issue_sentence(count: int, what: str) -> str | None:
    if count <= 0:
        return None
    noun = what if count == 1 else f"{what}s"
    verb = "was" if count == 1 else "were"
    return f"{count} {noun} {verb} unreadable and counted as zero."
