"""Recurring subscriptions and bills, personal and business.

FINANCE_RECURRING_CSV_GZ is base64(gzip(text)) and wins when both are set.
FINANCE_RECURRING_CSV is the same text plain. Then /etc/secrets/recurring.csv,
then sample_data/recurring.csv.

The file is several CSV tables. Each one starts with a marker row
``RECURRING_TABLE,<name>``. Required tables are ``meta``, ``items``, and
``summary_by_owner``.

The cancel audit keeps a frozen checkbox base for the rows on screen.
Edits from the data editor overlay that base, keyed by item id, so a filter
change does not attach a check to a different merchant. The gzip text should
stay under 60 KB of base64. Do not commit a live file.
"""

from __future__ import annotations

import io
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import streamlit as st

from kirbancials.activity import decode_gzip_csv
from kirbancials.data import FinanceDataError
from kirbancials.formatting import format_money, show_money_table

RECURRING_ENV = "FINANCE_RECURRING_CSV"
RECURRING_ENV_GZ = "FINANCE_RECURRING_CSV_GZ"
MARKER = "RECURRING_TABLE"
RECURRING_PAGE = "views/recurring.py"

RENDER_RECURRING_CSV = Path("/etc/secrets/recurring.csv")
SAMPLE_RECURRING = Path(__file__).resolve().parent.parent / "sample_data" / "recurring.csv"

SIDE_PERSONAL = "Personal"
SIDE_BUSINESS = "Business"
SIDES = (SIDE_PERSONAL, SIDE_BUSINESS)
SIDE_ALL = "All"

KIND_SUBSCRIPTION = "Subscription"
KIND_BILL = "Recurring Bill"
KINDS = (KIND_SUBSCRIPTION, KIND_BILL)

FREQ_MONTHLY = "Monthly"
FREQ_QUARTERLY = "Quarterly"
FREQ_ANNUAL = "Annual"
FREQ_IRREGULAR = "Irregular"
FREQUENCIES = (FREQ_MONTHLY, FREQ_QUARTERLY, FREQ_ANNUAL, FREQ_IRREGULAR)

FLAG_REVIEW = "Review"
FLAG_CORE = "Core"
FLAGS = (FLAG_REVIEW, FLAG_CORE)

EDITOR_KEY = "recurring_audit_editor"
TAB_KEY = "recurring_tab"
SELECTED_KEY = "recurring_selected"
BASE_IDS_KEY = "recurring_editor_base_ids"
BASE_CHECKS_KEY = "recurring_editor_base_checks"

CANCEL_COLUMN = "Cancel?"
EDITOR_COLUMNS = (
    CANCEL_COLUMN,
    "Merchant",
    "Owner / Entity",
    "Account",
    "Frequency",
    "Monthly Avg",
    "Annualized",
    "Months Seen",
    "Last Charged",
    "Flag",
    "Notes",
)
OWNER_COLUMNS = ("Side", "Owner / Entity", "Kind", "Items", "Monthly", "Annualized")
MONEY_COLUMNS = ("Monthly Avg", "Annualized")
LOCKED_COLUMNS = tuple(column for column in EDITOR_COLUMNS if column != CANCEL_COLUMN)

NO_RECURRING = (
    "No recurring data is configured. Set FINANCE_RECURRING_CSV_GZ to load this page."
)
SAMPLE_BANNER = (
    "Showing bundled sample data. These are synthetic figures, not your accounts."
)
PAGE_CAPTION = (
    "Recurring subscriptions and bills for personal and business. "
    "Check a row to see what canceling it would save."
)
SUBSCRIPTIONS_CAPTION = (
    "Subscriptions only. Recurring bills stay out of these totals until that toggle is off."
)
ALL_KINDS_CAPTION = "Subscriptions and recurring bills are both included."
REVIEW_CAPTION = "Flagged rows only. Core charges are hidden."
TABLE_CAPTION = (
    "Flagged rows are listed first, then the largest annualized cost. "
    "Notes name duplicate cards and stale or possibly canceled charges."
)
HIDDEN_CAPTION = "That total includes checked rows hidden by this tab or filter."
SAVINGS_HELP = "Checked rows stay selected when you change tabs or filters."

META_COLUMNS = ("key", "value")
ITEM_COLUMNS = (
    "id",
    "side",
    "owner_or_entity",
    "kind",
    "category",
    "merchant",
    "account",
    "frequency",
    "months_seen",
    "txn_count",
    "last_date",
    "last_amount",
    "monthly_avg",
    "annualized_est",
    "review_flag",
    "notes",
)
SUMMARY_COLUMNS = (
    "side",
    "owner_or_entity",
    "kind",
    "item_count",
    "monthly_total",
    "annualized_total",
)

_FLAG_RANK = {FLAG_REVIEW: 0, FLAG_CORE: 1}
_MISSING_COLUMN = "The recurring file is missing a required column in the "
_UNPARSED = "The recurring file could not be parsed."
_UNREADABLE = "The recurring file could not be read."
_FILE_PROBLEMS = (
    "missing a required table",
    "missing a required column",
    "could not be parsed",
    "could not be decoded",
    "could not be read",
)


@dataclass
class RecurringData:
    """Parsed tables, where they came from, and a warning that quotes no cells."""

    meta: dict[str, str]
    items: pd.DataFrame
    summary_by_owner: pd.DataFrame
    source_label: str
    is_sample: bool
    warning: str | None


@dataclass(frozen=True)
class RecurringKpis:
    """Totals for the rows in the current filter."""

    personal_monthly: float
    personal_annual: float
    business_monthly: float
    business_annual: float
    review_count: int
    review_annual: float


@dataclass(frozen=True)
class CancelSavings:
    """What the checked rows would save. Annualized is the file's run rate, not monthly times 12."""

    count: int
    monthly: float
    annual: float


def empty_recurring(label: str, is_sample: bool, warning: str | None) -> RecurringData:
    return RecurringData(
        {},
        _empty(ITEM_COLUMNS, ("last_amount", "monthly_avg", "annualized_est"), ("months_seen", "txn_count")),
        _empty(SUMMARY_COLUMNS, ("monthly_total", "annualized_total"), ("item_count",)),
        label,
        is_sample,
        warning,
    )


def resolve_recurring(
    environ: Mapping[str, str] | None = None,
    *,
    secret_path: Path | None = None,
    sample_file: Path | None = None,
) -> RecurringData:
    """Load recurring data. Gzip wins, then plain text, then the secret file, then the sample.

    A missing source is an empty load whose warning is the not-configured note.
    A file that cannot be used is an empty load with a warning. The warning
    names headers when those are missing and otherwise counts bad rows.
    It does not include cell text.
    """
    env = os.environ if environ is None else environ
    secret = RENDER_RECURRING_CSV if secret_path is None else secret_path
    sample = SAMPLE_RECURRING if sample_file is None else sample_file

    gzip_payload = env.get(RECURRING_ENV_GZ)
    if gzip_payload is not None and str(gzip_payload).strip() != "":
        label = f"environment variable {RECURRING_ENV_GZ}"
        try:
            text = decode_gzip_csv(str(gzip_payload), RECURRING_ENV_GZ)
        except FinanceDataError as exc:
            return empty_recurring(label, False, str(exc))
        return _from_text(text, label, False)

    raw = env.get(RECURRING_ENV)
    if raw is not None and str(raw).strip() != "":
        return _from_text(str(raw), f"environment variable {RECURRING_ENV}", False)

    if secret.is_file() and secret.stat().st_size > 0:
        label = "Render secret file recurring.csv"
        try:
            text = _read_file(secret)
        except FinanceDataError as exc:
            return empty_recurring(label, False, str(exc))
        return _from_text(text, label, False)

    if sample.is_file() and sample.stat().st_size > 0:
        label = "bundled sample data"
        try:
            text = _read_file(sample)
        except FinanceDataError as exc:
            return empty_recurring(label, True, str(exc))
        return _from_text(text, label, True)

    return empty_recurring("none", False, NO_RECURRING)


def parse_recurring(text: str) -> RecurringData:
    """Parse recurring text. The cache key is the raw text.

    The caller receives copies, so a later edit cannot change the cache.
    """
    parsed = _parse_recurring_cached(text)
    return RecurringData(
        dict(parsed[0]),
        parsed[1].copy(),
        parsed[2].copy(),
        "text",
        False,
        parsed[3],
    )


def filter_items(
    items: pd.DataFrame,
    *,
    side: str | None = None,
    subscriptions_only: bool = False,
    review_only: bool = False,
    merchant: str = "",
    owner: str | None = None,
    category: str | None = None,
) -> pd.DataFrame:
    """Keep rows that match the audit filters. An empty frame stays empty."""
    if items.empty:
        return items.copy()
    work = items
    if side in SIDES:
        work = work.loc[work["side"].eq(side)]
    if subscriptions_only:
        work = work.loc[work["kind"].eq(KIND_SUBSCRIPTION)]
    if review_only:
        work = work.loc[work["review_flag"].eq(FLAG_REVIEW)]
    query = _text(merchant).casefold()
    if query:
        work = work.loc[work["merchant"].map(lambda value: query in _text(value).casefold())]
    if owner:
        work = work.loc[work["owner_or_entity"].eq(owner)]
    if category:
        work = work.loc[work["category"].eq(category)]
    return work.reset_index(drop=True)


def sort_items(items: pd.DataFrame) -> pd.DataFrame:
    """Review rows first, then the largest annualized cost, then merchant."""
    if items.empty:
        return items.copy()
    work = items.copy()
    work["_flag"] = work["review_flag"].map(lambda value: _FLAG_RANK.get(_text(value), 9))
    work["_annual"] = pd.to_numeric(work["annualized_est"], errors="coerce").fillna(0)
    work["_merchant"] = work["merchant"].map(_text)
    work = work.sort_values(
        ["_flag", "_annual", "_merchant", "id"],
        ascending=[True, False, True, True],
        kind="mergesort",
    )
    return work.drop(columns=["_flag", "_annual", "_merchant"]).reset_index(drop=True)


def recurring_kpis(items: pd.DataFrame) -> RecurringKpis:
    """Personal, business, and flagged totals for the rows currently in view."""
    personal = _side_slice(items, SIDE_PERSONAL)
    business = _side_slice(items, SIDE_BUSINESS)
    review = items.loc[items["review_flag"].eq(FLAG_REVIEW)] if not items.empty else items
    return RecurringKpis(
        _sum_column(personal, "monthly_avg"),
        _sum_column(personal, "annualized_est"),
        _sum_column(business, "monthly_avg"),
        _sum_column(business, "annualized_est"),
        int(len(review)),
        _sum_column(review, "annualized_est"),
    )


def owner_breakdown(items: pd.DataFrame) -> pd.DataFrame:
    """Item count and run rate for each owner and kind, largest annualized first."""
    if items.empty:
        return pd.DataFrame(columns=list(OWNER_COLUMNS))
    grouped = (
        items.groupby(["side", "owner_or_entity", "kind"], as_index=False, sort=False)
        .agg(
            Items=("id", "size"),
            Monthly=("monthly_avg", "sum"),
            Annualized=("annualized_est", "sum"),
        )
        .rename(columns={"side": "Side", "owner_or_entity": "Owner / Entity", "kind": "Kind"})
    )
    grouped = grouped.sort_values(
        ["Annualized", "Owner / Entity", "Kind"],
        ascending=[False, True, True],
        kind="mergesort",
    )
    return grouped.loc[:, list(OWNER_COLUMNS)].reset_index(drop=True)


def cancel_savings(items: pd.DataFrame, selected_ids: Sequence[str]) -> CancelSavings:
    """Monthly and annualized savings of the checked item ids.

    An id that is not in ``items`` does not add to the total. Annualized uses
    ``annualized_est`` so a yearly charge is not multiplied by twelve again.
    """
    wanted = {str(item_id) for item_id in selected_ids}
    if items.empty or not wanted:
        return CancelSavings(0, 0.0, 0.0)
    work = items.loc[items["id"].map(_text).isin(wanted)]
    if work.empty:
        return CancelSavings(0, 0.0, 0.0)
    return CancelSavings(
        int(len(work)),
        _sum_column(work, "monthly_avg"),
        _sum_column(work, "annualized_est"),
    )


def apply_cancel_edits(
    row_ids: Sequence[str],
    base_checks: Sequence[bool],
    edited_rows: Mapping[int, Mapping[str, object]] | None,
) -> dict[str, bool]:
    """Checkbox state for one table. Edits overlay the frozen base, by row position."""
    merged = {
        str(item_id): bool(checked)
        for item_id, checked in zip(row_ids, base_checks, strict=True)
    }
    if not edited_rows:
        return merged
    ids = [str(item_id) for item_id in row_ids]
    for pos, changes in edited_rows.items():
        if CANCEL_COLUMN not in changes:
            continue
        index = int(pos)
        if index < 0 or index >= len(ids):
            continue
        merged[ids[index]] = bool(changes[CANCEL_COLUMN])
    return merged


def savings_banner(savings: CancelSavings) -> str | None:
    """The sentence under the table. ``None`` when nothing is checked."""
    if savings.count <= 0:
        return None
    noun = "item" if savings.count == 1 else "items"
    return (
        f"Selected to Cancel: {savings.count} {noun} · "
        f"{format_money(savings.monthly)}/mo · {format_money(savings.annual)}/yr saved"
    )


def is_attention_note(notes: object) -> bool:
    """True when notes mention a duplicate card, a stale charge, or a possibly canceled charge."""
    text = _text(notes).casefold().replace("-", " ").replace("/", " ")
    text = " ".join(text.split())
    if "duplicate" in text:
        return True
    if "stale" in text:
        return True
    return "possibly cancel" in text


def attention_items(items: pd.DataFrame) -> pd.DataFrame:
    """Rows whose notes need a second look, review flags first."""
    if items.empty:
        return items.copy()
    work = items.loc[items["notes"].map(is_attention_note)]
    return sort_items(work)


def meta_view(meta: Mapping[str, str]) -> pd.DataFrame:
    return pd.DataFrame({"Key": list(meta.keys()), "Value": [meta[key] for key in meta]})


def render_recurring() -> None:
    """Draw the Recurring page. Login has already run in the entrypoint."""
    load = resolve_recurring()
    if load.source_label == "none":
        st.info(NO_RECURRING)
        return
    if load.warning:
        st.warning(load.warning)
    if load.is_sample:
        st.warning(SAMPLE_BANNER)
    if _unusable(load):
        return

    _commit_editor_state()
    _prune_selected(load.items)
    st.caption(PAGE_CAPTION)
    _coverage_caption(load.meta)
    subscriptions_only, review_only, merchant = _controls()
    scoped = filter_items(
        load.items,
        subscriptions_only=subscriptions_only,
        review_only=review_only,
        merchant=merchant,
    )
    savings = cancel_savings(load.items, list(_selected()))
    _render_kpis(recurring_kpis(scoped), savings)
    if subscriptions_only:
        st.caption(SUBSCRIPTIONS_CAPTION)
    else:
        st.caption(ALL_KINDS_CAPTION)
    if review_only:
        st.caption(REVIEW_CAPTION)
    _render_tabs(scoped, savings)
    _render_attention(load)
    st.caption(f"Source: {load.source_label}.")


def _render_kpis(kpis: RecurringKpis, savings: CancelSavings) -> None:
    personal, business, flagged, selected = st.columns(4)
    personal.metric(
        "Personal Recurring",
        format_money(kpis.personal_annual),
        delta=f"{format_money(kpis.personal_monthly)} / month",
        delta_color="off",
        delta_arrow="off",
        border=True,
        help="Annualized personal recurring in the current filter. The line under the figure is the monthly average.",
    )
    business.metric(
        "Business Recurring",
        format_money(kpis.business_annual),
        delta=f"{format_money(kpis.business_monthly)} / month",
        delta_color="off",
        delta_arrow="off",
        border=True,
        help="Annualized business recurring in the current filter. The line under the figure is the monthly average.",
    )
    flagged.metric(
        "Flagged for Review",
        str(kpis.review_count),
        delta=f"{format_money(kpis.review_annual)} / year",
        delta_color="off",
        delta_arrow="off",
        border=True,
        help="How many rows in the current filter are flagged Review, and their annualized total.",
    )
    selected.metric(
        "Selected to Cancel (Savings)",
        format_money(savings.annual),
        delta=f"{format_money(savings.monthly)} / month",
        delta_color="off",
        delta_arrow="off",
        border=True,
        help=SAVINGS_HELP,
    )


def _controls() -> tuple[bool, bool, str]:
    if "recurring_subscriptions_only" not in st.session_state:
        st.session_state["recurring_subscriptions_only"] = True
    if "recurring_review_only" not in st.session_state:
        st.session_state["recurring_review_only"] = False
    if "recurring_merchant" not in st.session_state:
        st.session_state["recurring_merchant"] = ""
    left, middle, right = st.columns([1, 1, 1.4])
    with left:
        subscriptions_only = st.toggle("Subscriptions only", key="recurring_subscriptions_only")
    with middle:
        review_only = st.toggle("Flagged for Review only", key="recurring_review_only")
    with right:
        merchant = st.text_input("Merchant", key="recurring_merchant", placeholder="Search merchants")
    return bool(subscriptions_only), bool(review_only), _text(merchant)


def _render_tabs(scoped: pd.DataFrame, savings: CancelSavings) -> None:
    personal, business, everything = st.tabs(
        [SIDE_PERSONAL, SIDE_BUSINESS, SIDE_ALL],
        key=TAB_KEY,
        on_change="rerun",
        default=SIDE_PERSONAL,
    )
    panels = (
        (personal, SIDE_PERSONAL, filter_items(scoped, side=SIDE_PERSONAL)),
        (business, SIDE_BUSINESS, filter_items(scoped, side=SIDE_BUSINESS)),
        (everything, SIDE_ALL, scoped.copy()),
    )
    for panel, side, rows in panels:
        if not panel.open:
            continue
        with panel:
            _render_panel(side, rows, savings)


def _render_panel(side: str, rows: pd.DataFrame, savings: CancelSavings) -> None:
    _show_breakdown(rows, show_side=side == SIDE_ALL)
    table_items = _panel_filters(side, rows)
    frame = _editor_input(table_items)
    banner = savings_banner(savings)
    if banner:
        st.success(banner)
        visible = {str(item_id) for item_id in frame.index}
        hidden = [item_id for item_id in _selected() if item_id not in visible]
        if hidden:
            st.caption(HIDDEN_CAPTION)
    if frame.empty:
        st.caption("No recurring rows in this filter.")
        return
    st.caption(TABLE_CAPTION)
    st.caption(f"{len(frame)} rows.")
    st.data_editor(
        frame,
        key=EDITOR_KEY,
        hide_index=True,
        width="stretch",
        height="content",
        num_rows="fixed",
        disabled=list(LOCKED_COLUMNS),
        column_config={
            CANCEL_COLUMN: st.column_config.CheckboxColumn(default=False, width=120),
            "Merchant": st.column_config.TextColumn(width="medium"),
            "Notes": st.column_config.TextColumn(width=360),
            "Monthly Avg": st.column_config.NumberColumn(format="dollar"),
            "Annualized": st.column_config.NumberColumn(format="dollar"),
            "Months Seen": st.column_config.NumberColumn(format="%d"),
        },
    )


def _show_breakdown(items: pd.DataFrame, *, show_side: bool) -> None:
    st.caption("By owner / entity")
    view = owner_breakdown(items)
    if not show_side and "Side" in view.columns:
        view = view.drop(columns=["Side"])
    if view.empty:
        st.caption("No owners in this filter.")
        return
    show_money_table(view, ["Monthly", "Annualized"])


def _panel_filters(side: str, rows: pd.DataFrame) -> pd.DataFrame:
    owners = _unique(rows, "owner_or_entity")
    categories = _unique(rows, "category")
    owner_choice = _select("Owner / Entity", f"recurring_owner_{side.casefold()}", owners, "All owners")
    category_choice = _select("Category", f"recurring_category_{side.casefold()}", categories, "All categories")
    owner = None if owner_choice == "All owners" else owner_choice
    category = None if category_choice == "All categories" else category_choice
    return filter_items(rows, owner=owner, category=category)


def _select(label: str, key: str, names: list[str], all_label: str) -> str:
    options = [all_label, *names]
    if key not in st.session_state or st.session_state[key] not in options:
        st.session_state[key] = all_label
    picked = st.selectbox(label, options, key=key)
    return str(picked)


def _render_attention(load: RecurringData) -> None:
    attention = attention_items(load.items)
    label = "Possible duplicates and notes"
    if not attention.empty:
        label = f"{label} ({len(attention)})"
    with st.expander(label, expanded=False):
        st.caption(
            "Rows whose notes mention a duplicate charge across cards, a stale charge, "
            "or a charge that may already be canceled."
        )
        if attention.empty:
            st.caption("No duplicate or stale notes in this file.")
        else:
            view = pd.DataFrame(
                {
                    "Side": attention["side"].map(_text).tolist(),
                    "Owner / Entity": attention["owner_or_entity"].map(_text).tolist(),
                    "Merchant": attention["merchant"].map(_text).tolist(),
                    "Account": attention["account"].map(_text).tolist(),
                    "Notes": attention["notes"].map(_text).tolist(),
                }
            )
            st.dataframe(view, width="stretch", hide_index=True)
        st.caption("Coverage")
        meta = meta_view(load.meta)
        if meta.empty:
            st.caption("No coverage notes on file.")
        else:
            st.dataframe(meta, width="stretch", hide_index=True)


def _coverage_caption(meta: Mapping[str, str]) -> None:
    as_of = _text(meta.get("as_of", ""))
    date_range = _text(meta.get("date_range", ""))
    parts: list[str] = []
    if as_of:
        parts.append(f"As of {as_of}")
    if date_range:
        parts.append(f"coverage {date_range}")
    if parts:
        st.caption(". ".join(parts) + ".")


def _editor_input(items: pd.DataFrame) -> pd.DataFrame:
    """Build the editor frame. The checkbox column stays frozen until the row ids change.

    Value-only edits keep the same data-editor identity, so writing the checks
    back into the frame would stack on top of the pending edits and a box could
    not be cleared. A new row list starts a new base from the saved id set.
    """
    ordered = sort_items(items)
    row_ids = ordered["id"].map(_text).tolist() if not ordered.empty else []
    previous = st.session_state.get(BASE_IDS_KEY)
    if previous != row_ids:
        selected = _selected()
        checks = [item_id in selected for item_id in row_ids]
        st.session_state[BASE_IDS_KEY] = list(row_ids)
        st.session_state[BASE_CHECKS_KEY] = list(checks)
        if EDITOR_KEY in st.session_state:
            del st.session_state[EDITOR_KEY]
    else:
        stored = st.session_state.get(BASE_CHECKS_KEY)
        if not isinstance(stored, list) or len(stored) != len(row_ids):
            checks = [item_id in _selected() for item_id in row_ids]
            st.session_state[BASE_CHECKS_KEY] = list(checks)
        else:
            checks = [bool(value) for value in stored]
    return _display_frame(ordered, checks)


def _display_frame(ordered: pd.DataFrame, checks: list[bool]) -> pd.DataFrame:
    if ordered.empty:
        frame = pd.DataFrame(columns=list(EDITOR_COLUMNS))
        frame.index = pd.Index([], name="id")
        return frame
    frame = pd.DataFrame(
        {
            CANCEL_COLUMN: list(checks),
            "Merchant": ordered["merchant"].map(_text).tolist(),
            "Owner / Entity": ordered["owner_or_entity"].map(_text).tolist(),
            "Account": ordered["account"].map(_text).tolist(),
            "Frequency": ordered["frequency"].map(_text).tolist(),
            "Monthly Avg": pd.to_numeric(ordered["monthly_avg"], errors="coerce").to_numpy(dtype=float),
            "Annualized": pd.to_numeric(ordered["annualized_est"], errors="coerce").to_numpy(dtype=float),
            "Months Seen": pd.to_numeric(ordered["months_seen"], errors="coerce").fillna(0).astype(int).to_numpy(),
            "Last Charged": ordered["last_date"].map(_text).tolist(),
            "Flag": ordered["review_flag"].map(_text).tolist(),
            "Notes": ordered["notes"].map(_text).tolist(),
        }
    )
    frame.index = pd.Index(ordered["id"].map(_text).tolist(), name="id")
    return frame


def _commit_editor_state() -> None:
    """Fold the editor's pending checks into the id set before the page draws."""
    row_ids = st.session_state.get(BASE_IDS_KEY)
    checks = st.session_state.get(BASE_CHECKS_KEY)
    if not isinstance(row_ids, list) or not isinstance(checks, list):
        return
    if len(row_ids) != len(checks):
        return
    merged = apply_cancel_edits(
        [str(item_id) for item_id in row_ids],
        [bool(value) for value in checks],
        _edited_rows(st.session_state.get(EDITOR_KEY)),
    )
    selected = _selected()
    for item_id, checked in merged.items():
        if checked:
            selected.add(item_id)
        else:
            selected.discard(item_id)


def _edited_rows(state: object) -> dict[int, Mapping[str, object]]:
    if state is None:
        return {}
    raw: object
    if isinstance(state, Mapping):
        raw = state.get("edited_rows")
    else:
        raw = getattr(state, "edited_rows", None)
    if not isinstance(raw, Mapping):
        return {}
    parsed: dict[int, Mapping[str, object]] = {}
    for pos, changes in raw.items():
        if isinstance(changes, Mapping):
            parsed[int(pos)] = changes
    return parsed


def _selected() -> set[str]:
    value = st.session_state.get(SELECTED_KEY)
    if not isinstance(value, set):
        value = set()
        st.session_state[SELECTED_KEY] = value
    return value


def _prune_selected(items: pd.DataFrame) -> None:
    live = set(items["id"].map(_text).tolist()) if not items.empty else set()
    selected = _selected()
    for item_id in list(selected):
        if item_id not in live:
            selected.discard(item_id)


def _from_text(text: str, label: str, is_sample: bool) -> RecurringData:
    try:
        parsed = parse_recurring(text)
    except FinanceDataError as exc:
        return empty_recurring(label, is_sample, str(exc))
    except Exception:
        return empty_recurring(label, is_sample, _UNREADABLE)
    parsed.source_label = label
    parsed.is_sample = is_sample
    return parsed


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise FinanceDataError(_UNREADABLE) from exc


@st.cache_data(show_spinner=False)
def _parse_recurring_cached(text: str) -> tuple:
    return _parse_recurring(text)


def _parse_recurring(text: str) -> tuple:
    blocks = _split_tables(text)
    missing = [name for name in ("meta", "items", "summary_by_owner") if name not in blocks]
    if missing:
        raise FinanceDataError(
            "The recurring file is missing a required table: " + ", ".join(missing) + "."
        )
    meta = _parse_meta(blocks["meta"])
    items, item_warning = _parse_items(blocks["items"])
    summary, summary_warning = _parse_summary(blocks["summary_by_owner"])
    return meta, items, summary, _join(item_warning, summary_warning)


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


def _parse_items(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, ITEM_COLUMNS, "items")
    if frame is None:
        return _empty(ITEM_COLUMNS, ("last_amount", "monthly_avg", "annualized_est"), ("months_seen", "txn_count")), None
    ids = frame["id"].map(_text)
    sides = frame["side"].map(_side_text)
    kinds = frame["kind"].map(_kind_text)
    frequencies = frame["frequency"].map(_frequency_text)
    flags = frame["review_flag"].map(_flag_text)
    monthly = frame["monthly_avg"].map(_number)
    annual = frame["annualized_est"].map(_number)
    last_amount = frame["last_amount"].map(_optional_number)
    months, bad_months = _counts(frame["months_seen"])
    counts, bad_counts = _counts(frame["txn_count"])
    bad = (
        ids.eq("")
        | sides.eq("")
        | kinds.eq("")
        | frequencies.eq("")
        | flags.eq("")
        | monthly.map(_is_nan)
        | annual.map(_is_nan)
    )
    keep = ~bad
    kept = pd.DataFrame(
        {
            "id": ids.loc[keep].astype("string").to_numpy(),
            "side": sides.loc[keep].astype("string").to_numpy(),
            "owner_or_entity": frame.loc[keep, "owner_or_entity"].map(_text).astype("string").to_numpy(),
            "kind": kinds.loc[keep].astype("string").to_numpy(),
            "category": frame.loc[keep, "category"].map(_text).astype("string").to_numpy(),
            "merchant": frame.loc[keep, "merchant"].map(_text).astype("string").to_numpy(),
            "account": frame.loc[keep, "account"].map(_text).astype("string").to_numpy(),
            "frequency": frequencies.loc[keep].astype("string").to_numpy(),
            "months_seen": months.loc[keep].astype(int).to_numpy(),
            "txn_count": counts.loc[keep].astype(int).to_numpy(),
            "last_date": frame.loc[keep, "last_date"].map(_text).astype("string").to_numpy(),
            "last_amount": last_amount.loc[keep].astype(float).to_numpy(),
            "monthly_avg": monthly.loc[keep].astype(float).to_numpy(),
            "annualized_est": annual.loc[keep].astype(float).to_numpy(),
            "review_flag": flags.loc[keep].astype("string").to_numpy(),
            "notes": frame.loc[keep, "notes"].map(_text).astype("string").to_numpy(),
        }
    )
    dupes = int(kept["id"].duplicated().sum()) if not kept.empty else 0
    if not kept.empty:
        kept = kept.drop_duplicates("id", keep="first").reset_index(drop=True)
    warning = _join(
        _drop_sentence(int(bad.sum()), "a recurring row could not be read"),
        _drop_sentence(dupes, "it repeated an id"),
        _issue_sentence(bad_months, "months-seen count"),
        _issue_sentence(bad_counts, "transaction count"),
    )
    if kept.empty:
        return _empty(ITEM_COLUMNS, ("last_amount", "monthly_avg", "annualized_est"), ("months_seen", "txn_count")), warning
    return kept.loc[:, list(ITEM_COLUMNS)].reset_index(drop=True), warning


def _parse_summary(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _prepare(text, SUMMARY_COLUMNS, "summary")
    if frame is None:
        return _empty(SUMMARY_COLUMNS, ("monthly_total", "annualized_total"), ("item_count",)), None
    sides = frame["side"].map(_side_text)
    kinds = frame["kind"].map(_kind_text)
    owners = frame["owner_or_entity"].map(_text)
    monthly = frame["monthly_total"].map(_number)
    annual = frame["annualized_total"].map(_number)
    counts, bad_counts = _counts(frame["item_count"])
    bad = sides.eq("") | kinds.eq("") | owners.eq("") | monthly.map(_is_nan) | annual.map(_is_nan)
    keep = ~bad
    kept = pd.DataFrame(
        {
            "side": sides.loc[keep].astype("string").to_numpy(),
            "owner_or_entity": owners.loc[keep].astype("string").to_numpy(),
            "kind": kinds.loc[keep].astype("string").to_numpy(),
            "item_count": counts.loc[keep].astype(int).to_numpy(),
            "monthly_total": monthly.loc[keep].astype(float).to_numpy(),
            "annualized_total": annual.loc[keep].astype(float).to_numpy(),
        }
    )
    warning = _join(
        _drop_sentence(int(bad.sum()), "a summary row could not be read"),
        _issue_sentence(bad_counts, "item count"),
    )
    if kept.empty:
        return _empty(SUMMARY_COLUMNS, ("monthly_total", "annualized_total"), ("item_count",)), warning
    return kept.loc[:, list(SUMMARY_COLUMNS)].reset_index(drop=True), warning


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


def _side_slice(items: pd.DataFrame, side: str) -> pd.DataFrame:
    if items.empty:
        return items
    return items.loc[items["side"].eq(side)]


def _sum_column(frame: pd.DataFrame, column: str) -> float:
    if frame.empty or column not in frame.columns:
        return 0.0
    return float(pd.to_numeric(frame[column], errors="coerce").fillna(0).sum())


def _unique(frame: pd.DataFrame, column: str) -> list[str]:
    if frame.empty or column not in frame.columns:
        return []
    return sorted({name for name in frame[column].map(_text).tolist() if name})


def _unusable(load: RecurringData) -> bool:
    if not load.items.empty or not load.warning:
        return False
    return any(piece in load.warning for piece in _FILE_PROBLEMS)


def _counts(series: pd.Series) -> tuple[pd.Series, int]:
    parsed = series.map(_count)
    bad = int(sum(value is None and _text(raw) != "" for value, raw in zip(parsed, series, strict=True)))
    values = [0 if value is None else value for value in parsed]
    return pd.Series(values, index=series.index, dtype="int64"), bad


def _header(value: object) -> str:
    return re.sub(r"[\s-]+", "_", _text(value).lower())


def _side_text(value: object) -> str:
    key = _text(value).casefold()
    if key == "personal":
        return SIDE_PERSONAL
    if key == "business":
        return SIDE_BUSINESS
    return ""


def _kind_text(value: object) -> str:
    key = " ".join(_text(value).casefold().replace("_", " ").replace("-", " ").split())
    if key == "subscription":
        return KIND_SUBSCRIPTION
    if key in {"recurring bill", "recurring bills"}:
        return KIND_BILL
    return ""


def _frequency_text(value: object) -> str:
    key = _text(value).casefold()
    if key == "monthly":
        return FREQ_MONTHLY
    if key == "quarterly":
        return FREQ_QUARTERLY
    if key == "annual":
        return FREQ_ANNUAL
    if key == "irregular":
        return FREQ_IRREGULAR
    return ""


def _flag_text(value: object) -> str:
    key = _text(value).casefold()
    if key == "review":
        return FLAG_REVIEW
    if key == "core":
        return FLAG_CORE
    return ""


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
