"""One person's cards, store card, and ATM withdrawals.

FINANCE_JD_CARDS_CSV is plain CSV text. FINANCE_JD_CARDS_CSV_GZ is
base64(gzip(csv)) and wins when both are set. Then
/etc/secrets/jd_cards.csv, then sample_data/jd_cards.csv.

Amount uses the Plaid sign. Positive is money out for Charge and ATM.
Negative is a Credit or a Payment. Net spend is charges plus ATM plus
credits. Payments are not spend.
"""

from __future__ import annotations

import io
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from kirbancials import clock
from kirbancials.activity import _parse_pending, decode_gzip_csv
from kirbancials.data import FinanceDataError
from kirbancials.formatting import format_money, show_money_table
from kirbancials.periods import (
    PERIOD_KEYS,
    PERIOD_LABELS,
    Period,
    format_period,
    period_choice,
    prior_calendar_month,
    resolve_period,
)

JD_ENV = "FINANCE_JD_CARDS_CSV"
JD_ENV_GZ = "FINANCE_JD_CARDS_CSV_GZ"
JD_SAMPLE_TODAY = "JD_SAMPLE_TODAY"

RENDER_JD_CSV = Path("/etc/secrets/jd_cards.csv")
SAMPLE_JD = Path(__file__).resolve().parent.parent / "sample_data" / "jd_cards.csv"

COL_ID = "Transaction ID"
COL_DATE = "Date"
COL_CARD = "Card"
COL_KIND = "Kind"
COL_MERCHANT = "Merchant"
COL_DESCRIPTION = "Description"
COL_AMOUNT = "Amount"
COL_PENDING = "Pending"
COL_CATEGORY = "Category"
COL_SOURCE = "Source"
JD_COLUMNS = [
    COL_ID,
    COL_DATE,
    COL_CARD,
    COL_KIND,
    COL_MERCHANT,
    COL_DESCRIPTION,
    COL_AMOUNT,
    COL_PENDING,
    COL_CATEGORY,
    COL_SOURCE,
]

KIND_CHARGE = "Charge"
KIND_CREDIT = "Credit"
KIND_PAYMENT = "Payment"
KIND_ATM = "ATM"
KINDS = (KIND_CHARGE, KIND_CREDIT, KIND_PAYMENT, KIND_ATM)
SPEND_KINDS = (KIND_CHARGE, KIND_CREDIT, KIND_ATM)
DEFAULT_KIND_FILTER = (KIND_CHARGE, KIND_CREDIT, KIND_ATM)
_KIND_LOOKUP = {kind.casefold(): kind for kind in KINDS}

# The By card table splits this label into Airlines and Other.
CITI_CARD = "Citi 7690"
AIRLINES_LABEL = "Airlines"
OTHER_LABEL = "Other"
SUBROW_PREFIX = "\u2003\u2003"
NO_CITI_AIRLINES = "No Citi airline charges in this period."

# One list. A Citi merchant or description matches when any of these names
# appears as a word or phrase. Longer names are listed with the short ones.
AIRLINES: tuple[str, ...] = (
    "American Airlines",
    "Delta Air Lines",
    "United Airlines",
    "Southwest Airlines",
    "Alaska Airlines",
    "British Airways",
    "Spirit Airlines",
    "Frontier Airlines",
    "Hawaiian Airlines",
    "Allegiant Air",
    "Qatar Airways",
    "ITA Airways",
    "Virgin Atlantic",
    "Singapore Airlines",
    "Turkish Airlines",
    "Cathay Pacific",
    "Air France",
    "Air Canada",
    "JetBlue",
    "Jet Blue",
    "Lufthansa",
    "Emirates",
    "Aeromexico",
    "Southwest",
    "Allegiant",
    "Hawaiian",
    "Frontier",
    "Iberia",
    "Qantas",
    "Delta",
    "United",
    "Alaska",
    "Spirit",
    "Qatar",
    "KLM",
    "AA",
)
_AIRLINE_CATEGORY = re.compile(r"airlines?|airfare|air\s*fare", re.IGNORECASE)
_AIRLINE_NAME = re.compile(
    "|".join(rf"\b{re.escape(name)}\b" for name in sorted(set(AIRLINES), key=len, reverse=True)),
    re.IGNORECASE,
)

NO_JD = "No JD data is configured. Set FINANCE_JD_CARDS_CSV to load this page."
NO_ACTIVITY = "No JD activity in this period."
NO_ATM = "No ATM withdrawals in this period."
SAMPLE_BANNER = "Showing bundled sample data. These are fake round numbers, not your accounts."
UNCATEGORIZED = "Uncategorized"
TOTAL_LABEL = "Total"
JD_PAGE = "views/jd.py"

_MISSING = "The JD cards CSV is missing a required column: "
_UNPARSED = "The JD cards CSV could not be parsed."
_UNREADABLE = "The JD cards CSV could not be read."
_FILE_PROBLEMS = (
    "missing a required column",
    "could not be parsed",
    "could not be decoded",
    "could not be read",
)

_CARD_COLUMNS = ["Card", "Charges", "Credits", "ATM", "Net spend", "Transactions"]
_CATEGORY_COLUMNS = ["Category", "Net spend", "Share %"]
_MERCHANT_COLUMNS = ["Merchant", "Transactions", "Net spend"]
_ATM_COLUMNS = ["Date", "Card", "Description", "Amount"]
_AIRLINE_COLUMNS = ["Date", "Merchant", "Amount"]
_COMPARE_COLUMNS = ["Card", "This month", "Last month", "Change"]
_TXN_COLUMNS = ["Date", "Card", "Merchant", "Category", "Kind", "Amount", "Pending"]


@dataclass(frozen=True)
class SpendTotals:
    """Spend for one window. Payments are already left out."""

    net_spend: float
    charges: float
    credits: float
    atm: float
    transactions: int


@dataclass
class JDLoad:
    """Parsed JD rows, where they came from, and a warning that quotes no cells."""

    rows: pd.DataFrame
    source_label: str
    is_sample: bool
    warning: str | None


def empty_jd_rows() -> pd.DataFrame:
    """Empty frame with the JD columns and dtypes the page expects."""
    frame = pd.DataFrame({column: pd.Series(dtype="string") for column in JD_COLUMNS})
    frame[COL_DATE] = pd.to_datetime(frame[COL_DATE])
    frame[COL_AMOUNT] = pd.Series(dtype="float64")
    frame[COL_PENDING] = pd.Series(dtype="bool")
    frame["_order"] = pd.Series(dtype="int64")
    return frame


def resolve_jd_cards(
    environ: Mapping[str, str] | None = None,
    *,
    secret_path: Path | None = None,
    sample_file: Path | None = None,
) -> JDLoad:
    """Load JD rows. Gzip wins, then plain CSV, then the secret file, then the sample.

    A missing source is an empty load whose warning is the not-configured note.
    A file that cannot be used is an empty load with a warning. The warning
    names column headers when those are missing and otherwise counts dropped
    rows. It does not include cell text.
    """
    env = os.environ if environ is None else environ
    secret = RENDER_JD_CSV if secret_path is None else secret_path
    sample = SAMPLE_JD if sample_file is None else sample_file
    gzip_payload = env.get(JD_ENV_GZ)
    if gzip_payload is not None and str(gzip_payload).strip() != "":
        label = f"environment variable {JD_ENV_GZ}"
        try:
            text = decode_gzip_csv(str(gzip_payload), JD_ENV_GZ)
        except FinanceDataError as exc:
            return JDLoad(empty_jd_rows(), label, False, str(exc))
        return _from_text(text, label, False)

    raw = env.get(JD_ENV)
    if raw is not None and str(raw).strip() != "":
        return _from_text(str(raw), f"environment variable {JD_ENV}", False)

    if secret.is_file() and secret.stat().st_size > 0:
        label = "Render secret file jd_cards.csv"
        try:
            text = _read_file(secret)
        except FinanceDataError as exc:
            return JDLoad(empty_jd_rows(), label, False, str(exc))
        return _from_text(text, label, False)

    if sample.is_file() and sample.stat().st_size > 0:
        label = "bundled sample data"
        try:
            text = _read_file(sample)
        except FinanceDataError as exc:
            return JDLoad(empty_jd_rows(), label, True, str(exc))
        return _from_text(text, label, True)

    return JDLoad(empty_jd_rows(), "none", False, NO_JD)


def parse_jd_cards(text: str) -> tuple[pd.DataFrame, str | None]:
    """Parse CSV text. The cache key is the raw text.

    Returns the frame and a warning. A missing column raises FinanceDataError.
    The caller copies the cached frame so a later edit cannot change the cache.
    """
    frame, warning = _parse_jd_cards_cached(text)
    return frame.copy(), warning


def filter_period(rows: pd.DataFrame, period: Period) -> pd.DataFrame:
    """Rows whose Date falls inside the period, including the end day."""
    if rows.empty:
        return rows.copy()
    stamps = rows[COL_DATE]
    mask = pd.Series(True, index=rows.index)
    if period.start is not None:
        mask &= stamps >= pd.Timestamp(period.start)
    if period.end is not None:
        mask &= stamps < pd.Timestamp(period.end) + pd.Timedelta(days=1)
    return rows.loc[mask].copy()


def spend_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """Charge, credit, and ATM rows. Payments are not spend."""
    if rows.empty or COL_KIND not in rows.columns:
        return rows.iloc[0:0].copy()
    return rows.loc[rows[COL_KIND].isin(SPEND_KINDS)].copy()


def spend_totals(rows: pd.DataFrame) -> SpendTotals:
    """Net spend, the three spend parts, and the spend-row count."""
    spend = spend_rows(rows)
    if spend.empty:
        return SpendTotals(0.0, 0.0, 0.0, 0.0, 0)
    amounts = spend[COL_AMOUNT]
    kinds = spend[COL_KIND]
    charges = float(amounts.loc[kinds.eq(KIND_CHARGE)].sum())
    credits = float(amounts.loc[kinds.eq(KIND_CREDIT)].sum())
    atm = float(amounts.loc[kinds.eq(KIND_ATM)].sum())
    return SpendTotals(charges + credits + atm, charges, credits, atm, int(len(spend)))


def spend_by_card(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per card, highest net spend first. Payments are left out."""
    spend = spend_rows(rows)
    if spend.empty:
        return pd.DataFrame(columns=_CARD_COLUMNS)
    pivot = spend.pivot_table(
        index=COL_CARD,
        columns=COL_KIND,
        values=COL_AMOUNT,
        aggfunc="sum",
        fill_value=0.0,
    )
    for kind in SPEND_KINDS:
        if kind not in pivot.columns:
            pivot[kind] = 0.0
    counts = spend.groupby(COL_CARD, sort=False).size()
    frame = pd.DataFrame(
        {
            "Card": pivot.index.astype(str),
            "Charges": pivot[KIND_CHARGE].to_numpy(dtype=float),
            "Credits": pivot[KIND_CREDIT].to_numpy(dtype=float),
            "ATM": pivot[KIND_ATM].to_numpy(dtype=float),
            "Transactions": counts.reindex(pivot.index).fillna(0).to_numpy(dtype=int),
        }
    )
    frame["Net spend"] = frame["Charges"] + frame["Credits"] + frame["ATM"]
    frame = frame.sort_values(["Net spend", "Card"], ascending=[False, True], kind="mergesort")
    return frame.loc[:, _CARD_COLUMNS].reset_index(drop=True)


def is_citi_card(card: object) -> bool:
    """True for the Citi card label this page splits into Airlines and Other."""
    return _text(card).casefold() == CITI_CARD.casefold()


def is_airline(category: object, merchant: object, description: object) -> bool:
    """True when the category is airline-related or the text names an airline.

    Category examples that match: Travel:Airlines, Airlines, Airfare.
    A bare Travel category does not. Merchant and description use AIRLINES.
    """
    if _AIRLINE_CATEGORY.search(_text(category)):
        return True
    return _AIRLINE_NAME.search(f"{_text(merchant)} {_text(description)}") is not None


def is_subrow(label: object) -> bool:
    """True for the indented Airlines and Other rows under Citi."""
    return _text(label) in {AIRLINES_LABEL, OTHER_LABEL} and str(label).startswith(SUBROW_PREFIX)


def card_table(rows: pd.DataFrame) -> pd.DataFrame:
    """By-card rows. Citi 7690 is followed by Airlines and Other, highest first.

    The Citi total is the parent row. The sub-rows add up to it and are not
    extra spend. Other cards are unchanged.
    """
    parents = spend_by_card(rows)
    if parents.empty:
        return parents
    citi = _citi_spend(rows)
    records: list[dict[str, object]] = []
    for record in parents.to_dict("records"):
        records.append(record)
        if is_citi_card(record["Card"]):
            records.extend(_citi_subrows(citi))
    return pd.DataFrame.from_records(records, columns=_CARD_COLUMNS)


def citi_airline_charges(rows: pd.DataFrame) -> pd.DataFrame:
    """Citi airline charges and credits, highest amount first.

    Credits are negative, so a refund nets against the charges. Payments
    and other cards are left out.
    """
    empty = pd.DataFrame(columns=_AIRLINE_COLUMNS)
    empty["Date"] = pd.to_datetime(empty["Date"])
    empty["Amount"] = pd.Series(dtype="float64")
    picked = _citi_airline_spend(rows)
    if picked.empty:
        return empty
    frame = pd.DataFrame(
        {
            "Date": pd.to_datetime(picked[COL_DATE]),
            "Merchant": picked[COL_MERCHANT].map(_text).to_numpy(),
            "Amount": picked[COL_AMOUNT].to_numpy(dtype=float),
        }
    )
    frame = frame.sort_values(["Amount", "Date", "Merchant"], ascending=[False, True, True], kind="mergesort")
    return frame.loc[:, _AIRLINE_COLUMNS].reset_index(drop=True)


def _citi_spend(rows: pd.DataFrame) -> pd.DataFrame:
    spend = spend_rows(rows)
    if spend.empty:
        return spend
    return spend.loc[spend[COL_CARD].map(is_citi_card)].copy()


def _citi_airline_spend(rows: pd.DataFrame) -> pd.DataFrame:
    """Citi charge and credit rows that classify as airlines. Payments stay out."""
    citi = _citi_spend(rows)
    if citi.empty:
        return citi
    citi = citi.loc[citi[COL_KIND].isin((KIND_CHARGE, KIND_CREDIT))]
    if citi.empty:
        return citi
    return citi.loc[_airline_mask(citi)].copy()


def _citi_subrows(citi: pd.DataFrame) -> list[dict[str, object]]:
    if citi.empty:
        airline = citi
        other = citi
    else:
        mask = _airline_mask(citi)
        airline = citi.loc[mask]
        other = citi.loc[~mask]
    rows = [
        _spend_record(SUBROW_PREFIX + AIRLINES_LABEL, airline),
        _spend_record(SUBROW_PREFIX + OTHER_LABEL, other),
    ]
    rows.sort(key=lambda record: (-float(record["Net spend"]), str(record["Card"])))
    return rows


def _spend_record(label: str, rows: pd.DataFrame) -> dict[str, object]:
    totals = spend_totals(rows)
    return {
        "Card": label,
        "Charges": totals.charges,
        "Credits": totals.credits,
        "ATM": totals.atm,
        "Net spend": totals.net_spend,
        "Transactions": totals.transactions,
    }


def _airline_mask(frame: pd.DataFrame) -> pd.Series:
    category = frame[COL_CATEGORY].map(_text)
    category_hit = category.str.contains(_AIRLINE_CATEGORY, na=False)
    blob = frame[COL_MERCHANT].map(_text) + " " + frame[COL_DESCRIPTION].map(_text)
    name_hit = blob.map(lambda text: _AIRLINE_NAME.search(text) is not None)
    return category_hit | name_hit


def spend_by_category(rows: pd.DataFrame) -> pd.DataFrame:
    """Net spend and share by category. A blank category is Uncategorized.

    Labels are kept whole, including a colon. Payments are left out.
    Shares are percent points and sum to 100 when net spend is not zero.
    """
    spend = spend_rows(rows)
    if spend.empty:
        return pd.DataFrame(columns=_CATEGORY_COLUMNS)
    labels = spend[COL_CATEGORY].map(category_label)
    net = spend.groupby(labels, sort=False)[COL_AMOUNT].sum()
    total = float(net.sum())
    frame = pd.DataFrame(
        {
            "Category": net.index.astype(str),
            "Net spend": net.to_numpy(dtype=float),
        }
    )
    if total == 0:
        frame["Share %"] = 0.0
    else:
        frame["Share %"] = frame["Net spend"] / total * 100.0
    frame = frame.sort_values(["Net spend", "Category"], ascending=[False, True], kind="mergesort")
    return frame.loc[:, _CATEGORY_COLUMNS].reset_index(drop=True)


def top_merchants(rows: pd.DataFrame, limit: int = 15) -> pd.DataFrame:
    """Top merchants by net spend. Grouping trims and case-folds the name.

    The displayed spelling is the first one seen in file order. Payments
    are left out. Ties break on the display name, A to Z.
    """
    spend = spend_rows(rows)
    if spend.empty:
        return pd.DataFrame(columns=_MERCHANT_COLUMNS)
    work = spend.copy()
    work["_key"] = work[COL_MERCHANT].map(_merchant_key)
    work["_seen"] = _seen_order(work)
    ordered = work.sort_values("_seen", kind="mergesort")
    first = ordered.groupby("_key", sort=False)[COL_MERCHANT].first()
    net = work.groupby("_key", sort=False)[COL_AMOUNT].sum()
    count = work.groupby("_key", sort=False).size()
    frame = pd.DataFrame(
        {
            "Merchant": first.map(lambda value: _text(value)),
            "Transactions": count.reindex(first.index).fillna(0).astype(int),
            "Net spend": net.reindex(first.index).fillna(0.0).astype(float),
        }
    )
    frame = frame.sort_values(["Net spend", "Merchant"], ascending=[False, True], kind="mergesort")
    return frame.head(limit).reset_index(drop=True)


def atm_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """ATM withdrawals only, highest amount first."""
    empty = pd.DataFrame(columns=_ATM_COLUMNS)
    empty["Date"] = pd.to_datetime(empty["Date"])
    if rows.empty or COL_KIND not in rows.columns:
        return empty
    atm = rows.loc[rows[COL_KIND].eq(KIND_ATM), [COL_DATE, COL_CARD, COL_DESCRIPTION, COL_AMOUNT]]
    if atm.empty:
        return empty
    atm = atm.rename(
        columns={
            COL_DATE: "Date",
            COL_CARD: "Card",
            COL_DESCRIPTION: "Description",
            COL_AMOUNT: "Amount",
        }
    )
    atm = atm.sort_values(["Amount", "Date", "Card"], ascending=[False, True, True], kind="mergesort")
    return atm.loc[:, _ATM_COLUMNS].reset_index(drop=True)


def prior_period_net(rows: pd.DataFrame, period: Period) -> float | None:
    """Net spend for the prior calendar month.

    This month and Last month have a comparison. Other periods return None.
    """
    totals = prior_window_totals(rows, period)
    if totals is None:
        return None
    return totals.net_spend


def prior_window_totals(rows: pd.DataFrame, period: Period) -> SpendTotals | None:
    """Spend totals for the calendar month before This month or Last month."""
    if period.key not in {"this-month", "last-month"}:
        return None
    prior = prior_calendar_month(period)
    if prior is None:
        return None
    return spend_totals(filter_period(rows, prior))


def card_month_comparison(rows: pd.DataFrame, today: date) -> pd.DataFrame:
    """Net spend by card for this calendar month and the one before it."""
    this_month = spend_by_card(filter_period(rows, resolve_period("this-month", today)))
    last_month = spend_by_card(filter_period(rows, resolve_period("last-month", today)))
    current = this_month.set_index("Card")["Net spend"] if not this_month.empty else pd.Series(dtype=float)
    previous = last_month.set_index("Card")["Net spend"] if not last_month.empty else pd.Series(dtype=float)
    cards = sorted(set(current.index) | set(previous.index), key=str)
    if not cards:
        return pd.DataFrame(columns=_COMPARE_COLUMNS)
    records = []
    for card in cards:
        now = float(current.get(card, 0.0))
        then = float(previous.get(card, 0.0))
        records.append({"Card": card, "This month": now, "Last month": then, "Change": now - then})
    frame = pd.DataFrame.from_records(records)
    frame = frame.sort_values(["This month", "Card"], ascending=[False, True], kind="mergesort")
    return frame.loc[:, _COMPARE_COLUMNS].reset_index(drop=True)


def apply_filters(
    rows: pd.DataFrame,
    *,
    cards: Sequence[str] | None = None,
    kinds: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    query: str = "",
) -> pd.DataFrame:
    """Filter rows, then sort by amount, highest first.

    None means that filter is off. An empty list matches nothing. Search is
    a case-insensitive substring of Merchant or Description.
    """
    if rows.empty:
        return rows.copy()
    out = rows
    if cards is not None:
        out = out.loc[out[COL_CARD].isin(list(cards))]
    if kinds is not None:
        out = out.loc[out[COL_KIND].isin(list(kinds))]
    if categories is not None:
        labels = out[COL_CATEGORY].map(category_label)
        out = out.loc[labels.isin(list(categories))]
    needle = query.strip().casefold()
    if needle:
        merchant = out[COL_MERCHANT].map(_fold)
        description = out[COL_DESCRIPTION].map(_fold)
        out = out.loc[merchant.str.contains(needle, regex=False) | description.str.contains(needle, regex=False)]
    if out.empty:
        return out.copy()
    return out.sort_values([COL_AMOUNT, COL_DATE, COL_CARD], ascending=[False, True, True], kind="mergesort").reset_index(drop=True)


def transaction_frame(rows: pd.DataFrame) -> pd.DataFrame:
    """Columns for the transaction table. Pending is the word pending, or blank."""
    if rows.empty:
        frame = pd.DataFrame(columns=_TXN_COLUMNS)
        frame["Date"] = pd.to_datetime(frame["Date"])
        frame["Amount"] = pd.Series(dtype="float64")
        return frame
    frame = pd.DataFrame(
        {
            "Date": rows[COL_DATE].to_numpy(),
            "Card": rows[COL_CARD].map(_text).to_numpy(),
            "Merchant": rows[COL_MERCHANT].map(_text).to_numpy(),
            "Category": rows[COL_CATEGORY].map(category_label).to_numpy(),
            "Kind": rows[COL_KIND].map(_text).to_numpy(),
            "Amount": rows[COL_AMOUNT].to_numpy(dtype=float),
            "Pending": rows[COL_PENDING].map(lambda pending: "pending" if bool(pending) else "").to_numpy(),
        }
    )
    frame["Date"] = pd.to_datetime(frame["Date"])
    return frame.loc[:, _TXN_COLUMNS]


def category_label(value: object) -> str:
    """Display label. Blank is Uncategorized. Colons stay in the label."""
    text = _text(value)
    return text or UNCATEGORIZED


def data_window(rows: pd.DataFrame) -> tuple[date | None, date | None]:
    """Earliest and latest Date in the file. Dates are already Phoenix local."""
    if rows.empty or COL_DATE not in rows.columns:
        return None, None
    stamps = rows[COL_DATE].dropna()
    if stamps.empty:
        return None, None
    return stamps.min().date(), stamps.max().date()


def page_today(is_sample: bool, environ: Mapping[str, str] | None = None) -> date:
    """Today for the period picker.

    JD_SAMPLE_TODAY is honored only for the bundled sample. Every other
    source uses phoenix_today so the page stays on the Phoenix clock.
    """
    # JD_SAMPLE_TODAY=YYYY-MM-DD applies only when sample_data/jd_cards.csv is
    # the active source. Those dates are fixed, through 2026-11-20, so tests
    # do not follow the wall clock. Set the variable to that anchor when a
    # screenshot should show This month with sample rows. Env, gzip, and
    # secret-file loads ignore it.
    if is_sample:
        env = os.environ if environ is None else environ
        parsed = _iso_date(str(env.get(JD_SAMPLE_TODAY, "")).strip())
        if parsed is not None:
            return parsed
    return clock.phoenix_today()


def render_jd_page() -> None:
    """Draw the JD page. Login has already run in the entrypoint."""
    load = resolve_jd_cards()
    if load.source_label == "none":
        st.info(NO_JD)
        return
    if load.warning:
        st.warning(load.warning)
    if load.is_sample:
        st.warning(SAMPLE_BANNER)
    if _file_failed(load):
        return
    today = page_today(load.is_sample)
    period = _period_selector(today)
    if load.rows.empty:
        st.caption(NO_ACTIVITY)
        _footer(load)
        return

    window = filter_period(load.rows, period)
    _render_metrics(window, load.rows, period)
    if window.empty:
        st.caption(NO_ACTIVITY)
    else:
        _render_by_card(window)
    _render_comparison(load.rows, today)
    if not window.empty:
        _render_by_category(window)
        _render_merchants(window)
        _render_atm(window)
        _render_transactions(window)
    _footer(load)


def _from_text(text: str, label: str, is_sample: bool) -> JDLoad:
    try:
        rows, warning = parse_jd_cards(text)
    except FinanceDataError as exc:
        return JDLoad(empty_jd_rows(), label, is_sample, str(exc))
    except Exception:
        return JDLoad(empty_jd_rows(), label, is_sample, _UNREADABLE)
    return JDLoad(rows, label, is_sample, warning)


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise FinanceDataError(_UNREADABLE) from exc


@st.cache_data(show_spinner=False)
def _parse_jd_cards_cached(text: str) -> tuple[pd.DataFrame, str | None]:
    return _parse_jd_cards(text)


def _parse_jd_cards(text: str) -> tuple[pd.DataFrame, str | None]:
    try:
        frame = pd.read_csv(io.StringIO(text.lstrip("\ufeff")), dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        raise FinanceDataError(_UNPARSED) from exc
    except pd.errors.ParserError as exc:
        raise FinanceDataError(_UNPARSED) from exc
    frame.columns = [str(column).strip() for column in frame.columns]
    missing = [column for column in JD_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING + ", ".join(missing) + ".")
    chosen = frame.loc[:, JD_COLUMNS].copy()
    stripped = chosen.apply(lambda column: column.map(_text))
    blank = stripped.eq("").all(axis=1)
    work = stripped.loc[~blank].copy()
    if work.empty:
        return empty_jd_rows(), None
    work["_order"] = work.index.astype(int)
    amounts = pd.to_numeric(work[COL_AMOUNT], errors="coerce")
    bad_amount = amounts.isna() | ~amounts.map(_finite)
    dates = pd.to_datetime(work[COL_DATE], format="%Y-%m-%d", errors="coerce")
    bad_date = dates.isna() & ~bad_amount
    kinds = work[COL_KIND].map(_normalize_kind)
    bad_kind = kinds.eq("") & ~bad_amount & ~bad_date
    warning = _drop_warning(int(bad_amount.sum()), int(bad_date.sum()), int(bad_kind.sum()))
    keep = ~(bad_amount | bad_date | bad_kind)
    work = work.loc[keep].copy()
    if work.empty:
        return empty_jd_rows(), warning
    work[COL_AMOUNT] = amounts.loc[work.index].astype(float)
    work[COL_DATE] = dates.loc[work.index]
    work[COL_KIND] = kinds.loc[work.index]
    work[COL_PENDING] = work[COL_PENDING].map(_parse_pending)
    for column in (COL_ID, COL_CARD, COL_MERCHANT, COL_DESCRIPTION, COL_CATEGORY, COL_SOURCE):
        work[column] = work[column].astype("string")
    return _dedupe(work), warning


def _dedupe(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per Transaction ID. Posted wins over a pending row with the same ID.

    Rows with no ID are kept. A stable counter on Date, Card, Merchant,
    Amount, and Description preserves true repeats instead of collapsing them.
    """
    if frame.empty:
        return frame
    has_id = frame[COL_ID].ne("")
    identified = frame.loc[has_id].sort_values(
        [COL_ID, COL_PENDING, COL_DATE],
        ascending=[True, True, False],
        kind="mergesort",
    )
    identified = identified.drop_duplicates(COL_ID, keep="first")
    anonymous = frame.loc[~has_id].copy()
    if not anonymous.empty:
        keys = [COL_DATE, COL_CARD, COL_MERCHANT, COL_AMOUNT, COL_DESCRIPTION]
        anonymous["_repeat"] = anonymous.groupby(keys, dropna=False).cumcount()
        anonymous = anonymous.drop_duplicates([*keys, "_repeat"], keep="first")
        anonymous = anonymous.drop(columns=["_repeat"])
    combined = pd.concat([identified, anonymous], ignore_index=True)
    combined = combined.sort_values([COL_DATE, COL_CARD, "_order"], kind="mergesort")
    return combined.reset_index(drop=True)


def _drop_warning(amounts: int, dates: int, kinds: int) -> str | None:
    parts = [
        _drop_sentence(amounts, "Amount could not be read"),
        _drop_sentence(dates, "Date could not be read"),
        _drop_sentence(kinds, "Kind was not recognized"),
    ]
    text = " ".join(part for part in parts if part)
    return text or None


def _drop_sentence(count: int, reason: str) -> str:
    if count <= 0:
        return ""
    noun = "row" if count == 1 else "rows"
    verb = "was" if count == 1 else "were"
    return f"{count} {noun} {verb} dropped because {reason}."


def _normalize_kind(value: object) -> str:
    return _KIND_LOOKUP.get(_text(value).casefold(), "")


def _finite(value: float) -> bool:
    return value == value and value not in {float("inf"), float("-inf")}


def _file_failed(load: JDLoad) -> bool:
    if not load.rows.empty or not load.warning:
        return False
    return any(piece in load.warning for piece in _FILE_PROBLEMS)


def _merchant_key(value: object) -> str:
    return _text(value).casefold()


def _fold(value: object) -> str:
    return _text(value).casefold()


def _seen_order(frame: pd.DataFrame) -> pd.Series:
    if "_order" in frame.columns:
        return frame["_order"]
    return pd.Series(range(len(frame)), index=frame.index)


def _text(value: object) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except TypeError:
        return str(value).strip()
    return str(value).strip()


def _iso_date(text: str) -> date | None:
    if len(text) != 10:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _period_selector(today: date) -> Period:
    requested, seen = period_choice(
        st.query_params.get("period"),
        st.session_state.get("jd_period"),
        st.session_state.get("jd_period_seen"),
    )
    if requested not in PERIOD_KEYS:
        requested = "this-month"
    st.session_state["jd_period"] = requested
    st.session_state["jd_period_seen"] = seen if seen in PERIOD_KEYS else requested
    selected = st.selectbox(
        "Period",
        PERIOD_KEYS,
        format_func=lambda key: PERIOD_LABELS[key],
        key="jd_period",
    )
    if st.query_params.get("period") != selected:
        st.query_params["period"] = selected
        st.session_state["jd_period_seen"] = selected
    period = resolve_period(selected, today)
    st.caption(format_period(period))
    return period


def _render_metrics(window: pd.DataFrame, rows: pd.DataFrame, period: Period) -> None:
    totals = spend_totals(window)
    prior = prior_window_totals(rows, period)
    columns = st.columns(5)
    _money_metric(columns[0], "Net spend", totals.net_spend, None if prior is None else prior.net_spend)
    _money_metric(columns[1], "Charges", totals.charges, None if prior is None else prior.charges)
    _money_metric(columns[2], "Credits", totals.credits, None)
    _money_metric(columns[3], "ATM cash", totals.atm, None)
    columns[4].metric("Transaction count", f"{totals.transactions}", border=True)
    st.caption("Net spend is charges plus ATM cash plus credits. Credits reduce the total. Payments are excluded.")


def _money_metric(column, label: str, value: float, prior: float | None) -> None:
    kwargs: dict[str, object] = {"border": True}
    if prior is not None:
        kwargs["delta"] = f"Last month: {format_money(prior)}"
        kwargs["delta_color"] = "gray"
        kwargs["delta_arrow"] = "off"
    column.metric(label, format_money(value), **kwargs)


def _render_by_card(window: pd.DataFrame) -> None:
    st.subheader("By card")
    table = card_table(window)
    if table.empty:
        st.caption(NO_ACTIVITY)
        return
    st.caption("Citi 7690 is split into Airlines and Other. Those rows add up to the Citi line.")
    _show_card_table(table)
    _render_citi_airlines(window)


def _show_card_table(frame: pd.DataFrame) -> None:
    """Parent cards plus Citi sub-rows. The total counts each parent once."""
    parents = frame.loc[~frame["Card"].map(is_subrow)]
    total: dict[str, object] = {column: pd.NA for column in frame.columns}
    total["Card"] = TOTAL_LABEL
    for column in ("Charges", "Credits", "ATM", "Net spend"):
        total[column] = float(parents[column].sum())
    total["Transactions"] = int(parents["Transactions"].sum())
    shown = pd.concat([frame, pd.DataFrame([total])], ignore_index=True)
    _show_frame(shown, ["Charges", "Credits", "ATM", "Net spend"])


def _render_citi_airlines(window: pd.DataFrame) -> None:
    citi = _citi_spend(window)
    if citi.empty:
        return
    st.subheader("Citi airlines")
    table = citi_airline_charges(window)
    if table.empty:
        st.caption(NO_CITI_AIRLINES)
        return
    extra = pd.DataFrame(
        [{"Date": pd.NaT, "Merchant": TOTAL_LABEL, "Amount": float(table["Amount"].sum())}]
    )
    shown = pd.concat([table, extra], ignore_index=True)
    st.caption("Airline charges and credits. A credit reduces the total.")
    _show_frame(_dates_as_text(shown), ["Amount"])


def _render_comparison(rows: pd.DataFrame, today: date) -> None:
    table = card_month_comparison(rows, today)
    if table.empty:
        return
    st.subheader("This month vs last month")
    _show_with_total(table, "Card", ["This month", "Last month", "Change"], ["This month", "Last month", "Change"])


def _render_by_category(window: pd.DataFrame) -> None:
    st.subheader("By category")
    table = spend_by_category(window)
    if table.empty:
        st.caption(NO_ACTIVITY)
        return
    share = float(table["Share %"].sum())
    _show_with_total(
        table,
        "Category",
        ["Net spend"],
        ["Net spend"],
        percents=["Share %"],
        overrides={"Share %": share},
    )


def _render_merchants(window: pd.DataFrame) -> None:
    st.subheader("Top merchants")
    table = top_merchants(window)
    if table.empty:
        st.caption(NO_ACTIVITY)
        return
    show_money_table(table, ["Net spend"])


def _render_atm(window: pd.DataFrame) -> None:
    st.subheader("ATM withdrawals")
    table = atm_rows(window)
    if table.empty:
        st.caption(NO_ATM)
        return
    total = table.copy()
    extra = pd.DataFrame(
        [{"Date": pd.NaT, "Card": TOTAL_LABEL, "Description": "", "Amount": float(table["Amount"].sum())}]
    )
    shown = pd.concat([total, extra], ignore_index=True)
    _show_frame(_dates_as_text(shown), ["Amount"])


def _render_transactions(window: pd.DataFrame) -> None:
    st.subheader("Transactions")
    cards = sorted({_text(card) for card in window[COL_CARD].tolist()})
    present_kinds = set(window[COL_KIND].tolist())
    kinds = [kind for kind in KINDS if kind in present_kinds]
    categories = sorted({category_label(value) for value in window[COL_CATEGORY].tolist()})
    kind_default = [kind for kind in DEFAULT_KIND_FILTER if kind in kinds] or list(kinds)
    filters = st.columns(4)
    with filters[0]:
        chosen_cards = _multiselect("Card", cards, "jd_cards", cards)
    with filters[1]:
        chosen_kinds = _multiselect("Kind", kinds, "jd_kinds", kind_default)
    with filters[2]:
        chosen_categories = _multiselect("Category", categories, "jd_categories", categories)
    with filters[3]:
        query = st.text_input("Search", key="jd_search", placeholder="Merchant or description")
    shown = apply_filters(
        window,
        cards=chosen_cards,
        kinds=chosen_kinds,
        categories=chosen_categories,
        query=query,
    )
    amount = float(shown[COL_AMOUNT].sum()) if not shown.empty else 0.0
    st.caption(f"{len(shown)} rows · Total {format_money(amount)}")
    if shown.empty:
        return
    show_money_table(transaction_frame(shown), ["Amount"])


def _dates_as_text(frame: pd.DataFrame) -> pd.DataFrame:
    """ISO dates so a total row can leave the date blank instead of showing NaT."""
    shown = frame.copy()
    if "Date" not in shown.columns:
        return shown
    stamps = pd.to_datetime(shown["Date"], errors="coerce")
    shown["Date"] = stamps.dt.strftime("%Y-%m-%d").fillna("")
    return shown


def _footer(load: JDLoad) -> None:
    start, end = data_window(load.rows)
    if start is None or end is None:
        window = "no dated rows"
    else:
        window = f"{start.isoformat()} – {end.isoformat()}"
    st.caption(f"Data window {window} (America/Phoenix). Source: {load.source_label}.")


def _show_with_total(
    frame: pd.DataFrame,
    label: str,
    sum_columns: Sequence[str],
    money: Sequence[str],
    percents: Sequence[str] = (),
    overrides: Mapping[str, object] | None = None,
) -> None:
    total: dict[str, object] = {column: pd.NA for column in frame.columns}
    total[label] = TOTAL_LABEL
    for column in sum_columns:
        if column == "Transactions":
            total[column] = int(frame[column].sum())
        else:
            total[column] = float(frame[column].sum())
    if overrides:
        total.update(overrides)
    shown = pd.concat([frame, pd.DataFrame([total])], ignore_index=True)
    _show_frame(shown, money, percents)


def _show_frame(frame: pd.DataFrame, money: Sequence[str], percents: Sequence[str] = ()) -> None:
    styles = [""] * len(frame)
    if styles:
        styles[-1] = "font-weight: 700"
    show_money_table(frame, money, percents, row_styles=styles, bold_columns=list(money))


def _multiselect(label: str, options: list[str], key: str, default: list[str]) -> list[str]:
    if key not in st.session_state:
        st.session_state[key] = list(default)
    else:
        previous = list(st.session_state[key])
        kept = [item for item in previous if item in options]
        if not kept and kept != previous:
            kept = list(default)
        st.session_state[key] = kept
    return st.multiselect(label, options, key=key)
