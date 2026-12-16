"""Cash-flow plan for the next 12 or 24 months, and cash for one month.

FINANCE_CF_PLAN_CSV_GZ is base64(gzip(text)) and wins when both are set.
FINANCE_CF_PLAN_CSV is the same text plain. Then /etc/secrets/cf_plan.csv,
then sample_data/cf_plan.csv.

The file is several CSV tables. Each one starts with a marker row
``CF_PLAN_TABLE,<name>``. Required tables are ``months`` and ``meta``.
``due_items``, ``cards``, ``actuals``, ``income_sources``, and ``fixed_bills``
may be absent or empty.

The page opens with one month. That month defaults to today in
America/Phoenix, and the menu can show any other month in the plan. It
starts with Cura and Chipotle, then lists each bill on its due date and the
cash left. PEM is added in January, April, July, and October, the month
after each quarter. Cura is the note payment and is included here. The 12-month and
24-month plan below is unchanged: that plan still sets the note aside for
the line of credit. Switching "Include LBSF note" or the card scenario only
changes that long plan. The one-month view uses statement card amounts.

The long-plan table shows the file's income, expense, net, and cumulative
columns. It does not show a BS drain column. ``bs_drain_*`` stays in the
file for Peak balance-sheet drain and the chart shading. The page does not
rebuild income, card cash, or interest from bank transactions.

The gzip text should stay under 60 KB of base64. Do not commit a live file.

CF_SAMPLE_TODAY=YYYY-MM-DD applies only when sample_data/cf_plan.csv is the
active source, so a test can pin the this-month marker. Env, gzip, and
secret-file loads ignore it and use the Phoenix clock.
"""

from __future__ import annotations

import calendar
import io
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from kirbancials import clock
from kirbancials.activity import decode_gzip_csv
from kirbancials.data import FinanceDataError
from kirbancials.formatting import format_money, format_signed_money, show_money_table

CF_ENV = "FINANCE_CF_PLAN_CSV"
CF_ENV_GZ = "FINANCE_CF_PLAN_CSV_GZ"
CF_SAMPLE_TODAY = "CF_SAMPLE_TODAY"

RENDER_CF_CSV = Path("/etc/secrets/cf_plan.csv")
SAMPLE_CF = Path(__file__).resolve().parent.parent / "sample_data" / "cf_plan.csv"
CF_PAGE = "views/cf_planning.py"

MARKER = "CF_PLAN_TABLE"
VIEW_12 = 12
VIEW_24 = 24

FULL_LABEL = "Pay card statements in full"
MIN_LABEL = "Pay card minimums only"
HORIZON_12 = "12 months"
HORIZON_24 = "24 months"
WITH_NOTE = "With the LBSF note"
WITHOUT_NOTE = "Without the LBSF note"

NO_CF = "No CF Planning data is configured. Set FINANCE_CF_PLAN_CSV_GZ to load this page."
SAMPLE_BANNER = "Showing bundled sample data. These are fake round numbers, not your accounts."
PAGE_CAPTION = (
    "A forward plan of income, bills, and one-off costs, "
    "and how far a shortfall would draw on other assets."
)
LBSF_CAPTION = (
    "Note receipts are earmarked to pay down the line of credit, so they are shown in "
    "and an equal principal paydown is shown out. They do not cover living or operating "
    "shortfalls. The only cash benefit is lower interest over time."
)
LBSF_OFF = (
    "The note receipts and the matching paydown are left out. "
    "Interest stays at the starting level."
)
CARD_CAPTION = (
    "This month, card cash is the statement or the minimum. "
    "Later months use everyday card spend as the next statement, paid in full either way. "
    "Paying only the minimum lowers cash out this month. It is not a 12-month saving."
)
DEFERRED_CAPTION = "This is still owed, not saved. Interest on unpaid balances is not modeled."
SUMMARY_CAPTION = (
    "A short month is a loss. Peak drain is how far the running total drops below zero in this view."
)
CHART_CAPTION = (
    "The solid line is this view. The dashed line is the other LBSF choice. "
    "Shading is the running total below zero."
)
DUE_NOTE = "Send a new due item and it will be added to this list."
THIS_MONTH_CAPTION = (
    "Starts with Cura and Chipotle, then each bill on the day it is due. "
    "PEM is added in January, April, July, and October, the month after each quarter. "
    "Cash left starts at that income and drops as each unpaid bill comes due. "
    "Paid items stay on the list and do not change the cash left. "
    "Cura is the note payment and is included here. "
    "The 12-month plan still sets that note aside for the line of credit."
)
INCOME_FALLBACK_CAPTION = (
    "Cura is the note payment and is included. "
    "The other amount is the rest of this month's usual income."
)
NO_USUAL_INCOME_CAPTION = "No usual income is listed for this month."
FIXED_FALLBACK_CAPTION = (
    "Recurring bills and line of credit interest have no due date in the file, "
    "so they are counted on the 1st. Checking-paid bills are counted on the 1st "
    "only when they are not already listed on a due date."
)
CARD_STATEMENT_CAPTION = (
    "Card amounts are the statement due. A card with no statement stays on the list "
    "and does not change the cash left."
)
PAYDOWN_ROW_NOTE = "Not subtracted from the cash left."
PLAN_BELOW_CAPTION = "The 12-month and 24-month plan is below."
CASH_MONTH_KEY = "cf_cash_month"
RECURRING_BILL = "Recurring bills"
CHECKING_BILL = "Checking-paid bills"
INTEREST_BILL = "Line of credit interest"
CARD_BILL = "Card payment"
NO_DUE_DATE_NOTE = "No due date on file."
CARD_LUMP_NOTE = "No due date on file. This is the usual card spend for the month."
CHECKING_ZERO_NOTE = "Amount is not on file yet."
CHECKING_DUE_CATEGORY = "Fixed expenses (9554)"
PAST_DUE_NOTE = "Past due."
CASH_COLUMNS = ("Due date", "Bill", "Amount", "Status", "Cash left", "Notes")
INCOME_LINE_COLUMNS = ("Source", "Amount", "Date")
INCOME_SOURCE_COLUMNS = ("Month", "Source", "Amount")
CURA_LABEL = "Cura"
CHIPOTLE_LABEL = "Chipotle"
PEM_LABEL = "PEM"
OTHER_USUAL_INCOME = "Other usual income"
DOUBLE_COUNT_CAPTION = (
    "Everyday card spend is not added on top of this month's statement. "
    "The statement pays charges already made. Later months use everyday spend as the next statement."
)
CARDS_TOTAL_CAPTION = (
    "The total row is full pay and minimum pay. A missing statement or minimum stays on the list."
)
ACTUALS_EMPTY = "No closed months yet. Each month's plan is locked on the 1st."
ACTUALS_NOTE = "Each month's plan is locked on the 1st. Later due items do not change a frozen month."
NOT_ON_FILE = "Not on file"
TOTAL_LABEL = "Total"

DUE_COLUMNS = ("Date", "Description", "Amount", "Category", "Status", "Notes")
CARD_COLUMNS = (
    "Card",
    "DueDate",
    "StatementBalance",
    "MinimumDue",
    "FullPayAmount",
    "MinimumPayAmount",
    "StatementSource",
    "MinSource",
    "Notes",
)
CARD_NUMBERS = ("StatementBalance", "MinimumDue", "FullPayAmount", "MinimumPayAmount")
ACTUAL_COLUMNS = (
    "Month",
    "Income",
    "Expenses",
    "Net",
    "PlanIncome",
    "PlanExpenses",
    "PlanNet",
    "FrozenOn",
    "Scenario",
)
ACTUAL_NUMBERS = ("Income", "Expenses", "Net", "PlanIncome", "PlanExpenses", "PlanNet")
META_COLUMNS = ("Key", "Value")

REQUIRED_MONTH_COLUMNS = (
    "Month",
    "income",
    "income_excl_lbsf",
    "exp_card_everyday",
    "exp_cards_full",
    "exp_cards_min",
    "exp_cards_deferred",
    "exp_one_off",
    "exp_other",
    "exp_other_excl_lbsf",
    "exp_loc_interest",
    "exp_loc_interest_excl_lbsf",
    "expenses_full",
    "expenses_min",
    "net_full",
    "net_min",
    "net_full_excl_lbsf",
    "net_min_excl_lbsf",
    "cumulative_full",
    "cumulative_min",
    "cumulative_full_excl_lbsf",
    "cumulative_min_excl_lbsf",
    "bs_drain_full",
    "bs_drain_min",
    "bs_drain_full_excl_lbsf",
    "bs_drain_min_excl_lbsf",
)
OPTIONAL_MONTH_NUMERIC = (
    "lbsf_receipt",
    "exp_recurring",
    "exp_checking_unobserved",
    "exp_lbsf_paydown",
    "expenses_full_excl_lbsf",
    "expenses_min_excl_lbsf",
)

MONTH_MONEY = (
    "Expected income",
    "Recurring / other",
    "One-off",
    "Card payment",
    "Net",
    "Cumulative",
)
ACTUAL_MONEY = (
    "Actual income",
    "Plan income",
    "Actual expenses",
    "Plan expenses",
    "Actual net",
    "Plan net",
    "Variance",
)

_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_MISSING_COLUMN = "The CF plan file is missing a required column in the "
_UNPARSED = "The CF plan file could not be parsed."
_UNREADABLE = "The CF plan file could not be read."
_FILE_PROBLEMS = (
    "missing a required table",
    "missing a required column",
    "could not be parsed",
    "could not be decoded",
    "could not be read",
)


@dataclass
class CFPlan:
    """Parsed tables, where they came from, and a warning that quotes no cells."""

    months: pd.DataFrame
    due_items: pd.DataFrame
    cards: pd.DataFrame
    actuals: pd.DataFrame
    income_sources: pd.DataFrame
    fixed_bills: pd.DataFrame
    meta: dict[str, str]
    source_label: str
    is_sample: bool
    warning: str | None


@dataclass(frozen=True)
class PlanSummary:
    """Totals for the months on screen."""

    net: float
    net_excl_lbsf: float | None
    short_months: int
    peak_drain: float
    cards_deferred: float


@dataclass(frozen=True)
class MonthCash:
    """Usual income for one month, the bills due, and the cash left."""

    month: str
    starting_income: float
    income_lines: pd.DataFrame
    used_income_fallback: bool
    bills: pd.DataFrame
    bills_due: float
    left: float
    used_fixed_fallback: bool
    paydown_note: float | None


def empty_months() -> pd.DataFrame:
    """Empty months frame with the columns the page switches on."""
    data: dict[str, pd.Series] = {"Month": pd.Series(dtype="string")}
    for column in REQUIRED_MONTH_COLUMNS:
        if column != "Month":
            data[column] = pd.Series(dtype="float64")
    return pd.DataFrame(data)


def empty_due_items() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype="string") for column in DUE_COLUMNS})
    frame["Amount"] = pd.Series(dtype="float64")
    return frame


def empty_income_sources() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype="string") for column in (*INCOME_SOURCE_COLUMNS, "Date")})
    frame["Amount"] = pd.Series(dtype="float64")
    return frame


def empty_income_lines() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype="object") for column in INCOME_LINE_COLUMNS})
    frame["Amount"] = pd.Series(dtype="float64")
    frame["Date"] = pd.to_datetime(frame["Date"])
    return frame


def empty_cash_bills() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype="object") for column in CASH_COLUMNS})
    frame["Due date"] = pd.to_datetime(frame["Due date"])
    frame["Amount"] = pd.Series(dtype="float64")
    frame["Cash left"] = pd.Series(dtype="float64")
    return frame


def empty_cards() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype="string") for column in CARD_COLUMNS})
    for column in CARD_NUMBERS:
        frame[column] = pd.Series(dtype="float64")
    return frame


def empty_actuals() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype="string") for column in ACTUAL_COLUMNS})
    for column in ACTUAL_NUMBERS:
        frame[column] = pd.Series(dtype="float64")
    return frame


def empty_cf_plan(label: str, is_sample: bool, warning: str | None) -> CFPlan:
    return CFPlan(
        empty_months(),
        empty_due_items(),
        empty_cards(),
        empty_actuals(),
        empty_income_sources(),
        empty_due_items(),
        {},
        label,
        is_sample,
        warning,
    )


def resolve_cf_plan(
    environ: Mapping[str, str] | None = None,
    *,
    secret_path: Path | None = None,
    sample_file: Path | None = None,
) -> CFPlan:
    """Load the plan. Gzip wins, then plain text, then the secret file, then the sample.

    A missing source is an empty plan whose warning is the not-configured note.
    A file that cannot be used is an empty plan with a warning. The warning
    names headers when those are missing and otherwise counts bad rows.
    It does not include cell text.
    """
    env = os.environ if environ is None else environ
    secret = RENDER_CF_CSV if secret_path is None else secret_path
    sample = SAMPLE_CF if sample_file is None else sample_file

    gzip_payload = env.get(CF_ENV_GZ)
    if gzip_payload is not None and str(gzip_payload).strip() != "":
        label = f"environment variable {CF_ENV_GZ}"
        try:
            text = decode_gzip_csv(str(gzip_payload), CF_ENV_GZ)
        except FinanceDataError as exc:
            return empty_cf_plan(label, False, str(exc))
        return _from_text(text, label, False)

    raw = env.get(CF_ENV)
    if raw is not None and str(raw).strip() != "":
        return _from_text(str(raw), f"environment variable {CF_ENV}", False)

    if secret.is_file() and secret.stat().st_size > 0:
        label = "Render secret file cf_plan.csv"
        try:
            text = _read_file(secret)
        except FinanceDataError as exc:
            return empty_cf_plan(label, False, str(exc))
        return _from_text(text, label, False)

    if sample.is_file() and sample.stat().st_size > 0:
        label = "bundled sample data"
        try:
            text = _read_file(sample)
        except FinanceDataError as exc:
            return empty_cf_plan(label, True, str(exc))
        return _from_text(text, label, True)

    return empty_cf_plan("none", False, NO_CF)


def parse_cf_plan(text: str) -> CFPlan:
    """Parse plan text. The cache key is the raw text.

    The caller receives copies, so a later edit cannot change the cache.
    """
    months, due_items, cards, actuals, income_sources, fixed_bills, meta, warning = _parse_cf_plan_cached(text)
    return CFPlan(
        months.copy(),
        due_items.copy(),
        cards.copy(),
        actuals.copy(),
        income_sources.copy(),
        fixed_bills.copy(),
        dict(meta),
        "text",
        False,
        warning,
    )


def window_months(months: pd.DataFrame, plan_start: str, count: int) -> pd.DataFrame:
    """Months from plan_start, oldest first, at most ``count`` rows."""
    if months.empty:
        return months.copy()
    frame = months.copy()
    frame["_month"] = frame["Month"].map(_text)
    start = _text(plan_start)
    if _MONTH.fullmatch(start):
        frame = frame.loc[frame["_month"] >= start]
    frame = frame.sort_values("_month", kind="mergesort")
    kept = frame.head(max(int(count), 0)).drop(columns=["_month"])
    return kept.reset_index(drop=True)


def monthly_view(
    window: pd.DataFrame,
    *,
    include_lbsf: bool,
    pay_in_full: bool,
    today: date | None = None,
) -> pd.DataFrame:
    """The monthly table for the switches that are on.

    Column choice is the whole calculation. The numbers stay the ones in the file.
    """
    columns = ["Month", *MONTH_MONEY]
    if window.empty:
        return pd.DataFrame(columns=columns)
    suffix = _suffix(include_lbsf, pay_in_full)
    income = "income" if include_lbsf else "income_excl_lbsf"
    other = "exp_other" if include_lbsf else "exp_other_excl_lbsf"
    cards = "exp_cards_full" if pay_in_full else "exp_cards_min"
    today_key = today.strftime("%Y-%m") if today is not None else ""
    labels = [_month_label(_text(value), today_key) for value in window["Month"]]
    return pd.DataFrame(
        {
            "Month": labels,
            "Expected income": _numeric(window[income]),
            "Recurring / other": _numeric(window[other]),
            "One-off": _numeric(window["exp_one_off"]),
            "Card payment": _numeric(window[cards]),
            "Net": _numeric(window[f"net_{suffix}"]),
            "Cumulative": _numeric(window[f"cumulative_{suffix}"]),
        }
    )


def summarize_window(
    window: pd.DataFrame,
    *,
    include_lbsf: bool,
    pay_in_full: bool,
) -> PlanSummary:
    """Net, short months, peak drain, and deferred card cash for this view."""
    if window.empty:
        excl = 0.0 if include_lbsf else None
        return PlanSummary(0.0, excl, 0, 0.0, 0.0)
    suffix = _suffix(include_lbsf, pay_in_full)
    nets = pd.to_numeric(window[f"net_{suffix}"], errors="coerce")
    excl: float | None = None
    if include_lbsf:
        excl = _sum(window[f"net_{_suffix(False, pay_in_full)}"])
    drain = pd.to_numeric(window[f"bs_drain_{suffix}"], errors="coerce")
    peak = float(drain.max()) if bool(drain.notna().any()) else 0.0
    if _is_nan(peak):
        peak = 0.0
    return PlanSummary(
        net=_sum(nets),
        net_excl_lbsf=excl,
        short_months=int((nets < 0).sum()),
        peak_drain=peak,
        cards_deferred=_sum(window["exp_cards_deferred"]),
    )


def interest_line(window: pd.DataFrame, *, include_lbsf: bool) -> str:
    """One line for the line-of-credit interest columns already in the file."""
    paid = _sum(window["exp_loc_interest"]) if "exp_loc_interest" in window.columns else 0.0
    flat = (
        _sum(window["exp_loc_interest_excl_lbsf"])
        if "exp_loc_interest_excl_lbsf" in window.columns
        else 0.0
    )
    if include_lbsf:
        return (
            f"Line of credit interest in this view is {format_money(paid)}. "
            f"Without the note paydown it would be {format_money(flat)}."
        )
    return f"Line of credit interest stays at the starting level: {format_money(flat)} in this view."


def window_span(window: pd.DataFrame) -> str:
    """Plain-language first and last month, such as ``Dec 2026 through Nov 2027``."""
    if window.empty or "Month" not in window.columns:
        return ""
    start = _month_phrase(_text(window.iloc[0]["Month"]))
    end = _month_phrase(_text(window.iloc[-1]["Month"]))
    if start == end:
        return start
    return f"{start} through {end}"


def due_items_view(items: pd.DataFrame) -> pd.DataFrame:
    """Due items, soonest first. A $0 or blank amount stays on the list."""
    columns = list(DUE_COLUMNS)
    if items.empty:
        frame = pd.DataFrame(columns=columns)
        frame["Date"] = pd.to_datetime(frame["Date"])
        frame["Amount"] = pd.Series(dtype="float64")
        return frame
    out = items.loc[:, [column for column in DUE_COLUMNS if column in items.columns]].copy()
    for column in DUE_COLUMNS:
        if column not in out.columns:
            out[column] = pd.NA
    out["Date"] = pd.to_datetime(out["Date"], errors="coerce")
    out["Amount"] = pd.to_numeric(out["Amount"], errors="coerce")
    for column in ("Description", "Category", "Status", "Notes"):
        out[column] = out[column].map(_text)
    out = out.sort_values("Date", ascending=True, na_position="last", kind="mergesort")
    return out.loc[:, columns].reset_index(drop=True)


def cash_outcome_label(left: float) -> str:
    """Shortfall when cash left is negative, surplus when it is positive."""
    cents = round(float(left), 2)
    if cents < 0:
        return "Shortfall"
    if cents > 0:
        return "Surplus"
    return "Even"


def default_cash_month(months: pd.DataFrame, today: date, plan_start: str = "") -> str:
    """The current month when the plan has it, otherwise the plan start."""
    if months.empty or "Month" not in months.columns:
        return ""
    have = [_text(value) for value in months["Month"].tolist() if _MONTH.fullmatch(_text(value))]
    if not have:
        return ""
    key = f"{today.year:04d}-{today.month:02d}"
    if key in have:
        return key
    start = _text(plan_start)
    if start in have:
        return start
    return have[0]


def month_cash_view(
    months: pd.DataFrame,
    due_items: pd.DataFrame,
    cards: pd.DataFrame,
    fixed_bills: pd.DataFrame,
    income_sources: pd.DataFrame,
    month: str,
    *,
    today: date | None = None,
) -> MonthCash:
    """Cash for one month: Cura and Chipotle, then bills on their due dates.

    Starting income is Cura plus Chipotle. PEM is added in January, April,
    July, and October, the month after each quarter. Cura is the note
    payment. A source named for the LBSF note is labeled Cura and included.
    VWH is not used in its place. When the month has no source rows, Cura is ``lbsf_receipt``
    when that column exists, plus ``income_excl_lbsf`` as the rest. Fixed
    bills with a date replace the recurring, checking, and interest lumps.
    One-off items still come from ``due_items``. Checking-paid rows already
    in ``due_items`` under Fixed expenses (9554) are listed on their own
    dates and are not added again as ``exp_checking_unobserved``. Recurring
    bills and line-of-credit interest stay as lumps when no due date is on
    file. A line-of-credit principal paydown stays on the list when that
    row is in the month, and it is not subtracted. Cura stays in the income.
    Card rows are the statement amount, including a card that is past due.
    When no card is due in the month, one line uses ``exp_cards_full``.
    Paid rows stay in the list and do not reduce cash left. A zero amount
    stays in the list.
    """
    row = _month_series(months, month)
    lines, starting, fallback = _income_for_month(income_sources, row, month)
    drafts, used_fixed_fallback = _bill_drafts(
        row,
        due_items,
        cards,
        fixed_bills,
        month,
        today=today,
    )
    bills, bills_due, left = _cash_after_bills(drafts, starting)
    return MonthCash(
        month=_text(month),
        starting_income=starting,
        income_lines=lines,
        used_income_fallback=fallback,
        bills=bills,
        bills_due=bills_due,
        left=left,
        used_fixed_fallback=used_fixed_fallback,
        paydown_note=_paydown_note_amount(row, bills),
    )


def cards_view(cards: pd.DataFrame) -> pd.DataFrame:
    """Cards soonest-due first, then a full-pay and minimum-pay total.

    A missing statement or minimum is the words "Not on file", not a hidden cell.
    """
    columns = ["Card", "Due date", "Statement", "Minimum due", "Notes"]
    if cards.empty:
        return pd.DataFrame(columns=columns)
    work = cards.copy()
    work["_due"] = pd.to_datetime(work["DueDate"], errors="coerce")
    work = work.sort_values("_due", ascending=True, na_position="last", kind="mergesort")
    rows: list[dict[str, str]] = []
    full_total = 0.0
    min_total = 0.0
    for _, row in work.iterrows():
        full = _number(row["FullPayAmount"]) if "FullPayAmount" in work.columns else float("nan")
        minimum = _number(row["MinimumPayAmount"]) if "MinimumPayAmount" in work.columns else float("nan")
        if not _is_nan(full):
            full_total += full
        if not _is_nan(minimum):
            min_total += minimum
        due = row["_due"]
        rows.append(
            {
                "Card": _text(row.get("Card")) or "Card",
                "Due date": NOT_ON_FILE if pd.isna(due) else pd.Timestamp(due).strftime("%Y-%m-%d"),
                "Statement": _amount_text(row.get("StatementBalance"), _text(row.get("StatementSource"))),
                "Minimum due": _amount_text(row.get("MinimumDue"), _text(row.get("MinSource"))),
                "Notes": _text(row.get("Notes")),
            }
        )
    rows.append(
        {
            "Card": TOTAL_LABEL,
            "Due date": "",
            "Statement": format_money(full_total),
            "Minimum due": format_money(min_total),
            "Notes": "Full pay and minimum pay.",
        }
    )
    return pd.DataFrame(rows, columns=columns)


def actuals_view(actuals: pd.DataFrame) -> pd.DataFrame:
    """Plan versus actual, newest month first. Variance is actual net minus plan net."""
    columns = [
        "Month",
        "Actual income",
        "Plan income",
        "Actual expenses",
        "Plan expenses",
        "Actual net",
        "Plan net",
        "Variance",
        "Frozen on",
        "Scenario",
    ]
    if actuals.empty:
        frame = pd.DataFrame(columns=columns)
        frame["Frozen on"] = pd.to_datetime(frame["Frozen on"])
        return frame
    actual_net = pd.to_numeric(actuals["Net"], errors="coerce")
    plan_net = pd.to_numeric(actuals["PlanNet"], errors="coerce")
    frame = pd.DataFrame(
        {
            "Month": actuals["Month"].map(_text).to_numpy(),
            "Actual income": _numeric(actuals["Income"]),
            "Plan income": _numeric(actuals["PlanIncome"]),
            "Actual expenses": _numeric(actuals["Expenses"]),
            "Plan expenses": _numeric(actuals["PlanExpenses"]),
            "Actual net": actual_net.to_numpy(dtype=float),
            "Plan net": plan_net.to_numpy(dtype=float),
            "Variance": (actual_net - plan_net).to_numpy(dtype=float),
            "Frozen on": pd.to_datetime(actuals["FrozenOn"], errors="coerce"),
            "Scenario": actuals["Scenario"].map(_scenario_label).to_numpy(),
        }
    )
    frame = frame.sort_values("Month", ascending=False, kind="mergesort")
    return frame.loc[:, columns].reset_index(drop=True)


def cumulative_chart(
    window: pd.DataFrame,
    *,
    include_lbsf: bool,
    pay_in_full: bool,
    today: date | None = None,
) -> alt.Chart | None:
    """Running total for this LBSF choice, the other choice as a dashed line, and the drain shaded."""
    if window.empty:
        return None
    labels = monthly_view(
        window,
        include_lbsf=include_lbsf,
        pay_in_full=pay_in_full,
        today=today,
    )["Month"].tolist()
    selected_name = WITH_NOTE if include_lbsf else WITHOUT_NOTE
    other_name = WITHOUT_NOTE if include_lbsf else WITH_NOTE
    selected_values = pd.to_numeric(window[f"cumulative_{_suffix(include_lbsf, pay_in_full)}"], errors="coerce")
    other_values = pd.to_numeric(window[f"cumulative_{_suffix(not include_lbsf, pay_in_full)}"], errors="coerce")
    if int(selected_values.notna().sum()) == 0 and int(other_values.notna().sum()) == 0:
        return None

    def month_axis() -> alt.X:
        return alt.X("Month:N", sort=labels, title=None, axis=alt.Axis(labelAngle=-45))

    color = alt.Color(
        "Series:N",
        title=None,
        scale=alt.Scale(domain=[WITH_NOTE, WITHOUT_NOTE], range=["#1565c0", "#8d6e63"]),
    )
    tooltip = [
        alt.Tooltip("Month:N", title="Month"),
        alt.Tooltip("Series:N", title=""),
        alt.Tooltip("Cumulative:Q", title="Running total", format="$,.2f"),
    ]
    shade = pd.DataFrame(
        {
            "Month": labels,
            "Below": selected_values.clip(upper=0).to_numpy(dtype=float),
            "Zero": 0.0,
        }
    )
    selected = pd.DataFrame(
        {"Month": labels, "Cumulative": selected_values.to_numpy(dtype=float), "Series": selected_name}
    )
    other = pd.DataFrame(
        {"Month": labels, "Cumulative": other_values.to_numpy(dtype=float), "Series": other_name}
    )
    area = (
        alt.Chart(shade)
        .mark_area(color="#ef9a9a", opacity=0.55)
        .encode(x=month_axis(), y=alt.Y("Below:Q", title=None), y2=alt.Y2("Zero:Q"))
    )
    rule = (
        alt.Chart(pd.DataFrame({"y": [0.0]}))
        .mark_rule(color="#9e9e9e", strokeDash=[4, 4])
        .encode(y="y:Q")
    )
    other_line = (
        alt.Chart(other)
        .mark_line(point=True, strokeDash=[6, 4])
        .encode(x=month_axis(), y=alt.Y("Cumulative:Q", title=None), color=color, tooltip=tooltip)
    )
    selected_line = (
        alt.Chart(selected)
        .mark_line(point=True)
        .encode(x=month_axis(), y=alt.Y("Cumulative:Q", title=None), color=color, tooltip=tooltip)
    )
    chart = area + rule + other_line + selected_line
    return chart.resolve_scale(y="shared", color="shared").properties(height=280)


def page_today(is_sample: bool, environ: Mapping[str, str] | None = None) -> date:
    """Today for the this-month marker.

    CF_SAMPLE_TODAY is honored only for the bundled sample. Every other
    source uses phoenix_today so the page stays on the Phoenix clock.
    """
    if is_sample:
        env = os.environ if environ is None else environ
        parsed = _iso_date(_text(env.get(CF_SAMPLE_TODAY, "")))
        if parsed is not None:
            return parsed
    return clock.phoenix_today()


def render_cf_planning() -> None:
    """Draw the CF Planning page. Login has already run in the entrypoint."""
    load = resolve_cf_plan()
    if load.source_label == "none":
        st.info(NO_CF)
        return
    if load.warning:
        st.warning(load.warning)
    if load.is_sample:
        st.warning(SAMPLE_BANNER)
    if _unusable(load):
        return

    today = page_today(load.is_sample)
    _intro(load, today)
    _render_this_month(load, today)
    include_lbsf, count, pay_in_full = _controls(load.meta)
    _rule_captions(load.meta, include_lbsf)
    window = window_months(load.months, _plan_start(load.meta), count)
    _render_summary(window, include_lbsf=include_lbsf, pay_in_full=pay_in_full)
    _render_months(window, load.meta, include_lbsf=include_lbsf, pay_in_full=pay_in_full, today=today)
    _render_chart(window, include_lbsf=include_lbsf, pay_in_full=pay_in_full, today=today)
    _render_cards(load.cards)
    _render_due(load.due_items)
    _render_actuals(load.actuals)
    st.caption(f"Source: {load.source_label}.")


def _from_text(text: str, label: str, is_sample: bool) -> CFPlan:
    try:
        parsed = parse_cf_plan(text)
    except FinanceDataError as exc:
        return empty_cf_plan(label, is_sample, str(exc))
    except Exception:
        return empty_cf_plan(label, is_sample, _UNREADABLE)
    parsed.source_label = label
    parsed.is_sample = is_sample
    return parsed


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise FinanceDataError(_UNREADABLE) from exc


@st.cache_data(show_spinner=False)
def _parse_cf_plan_cached(
    text: str,
) -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    dict[str, str],
    str | None,
]:
    return _parse_cf_plan(text)


def _parse_cf_plan(
    text: str,
) -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    dict[str, str],
    str | None,
]:
    blocks = _split_tables(text)
    missing = [name for name in ("months", "meta") if name not in blocks]
    if missing:
        raise FinanceDataError(
            "The CF plan file is missing a required table: " + ", ".join(missing) + "."
        )
    months, month_warning = _parse_months(blocks["months"])
    meta = _parse_meta(blocks["meta"])
    due_items, due_warning = _parse_optional(blocks.get("due_items"), _parse_due, empty_due_items)
    cards, card_warning = _parse_optional(blocks.get("cards"), _parse_cards, empty_cards)
    actuals, actual_warning = _parse_optional(blocks.get("actuals"), _parse_actuals, empty_actuals)
    income_sources, income_warning = _parse_optional(
        blocks.get("income_sources"),
        _parse_income_sources,
        empty_income_sources,
    )
    fixed_bills, fixed_warning = _parse_optional(
        blocks.get("fixed_bills"),
        _parse_fixed_bills,
        empty_due_items,
    )
    warning = _join(
        month_warning,
        due_warning,
        card_warning,
        actual_warning,
        income_warning,
        fixed_warning,
    )
    return months, due_items, cards, actuals, income_sources, fixed_bills, meta, warning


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


def _parse_months(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _read_block(text)
    missing = [column for column in REQUIRED_MONTH_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + "months table: " + ", ".join(missing) + ".")
    if frame.empty:
        return empty_months(), None
    stripped = frame.apply(lambda column: column.map(_text))
    work = stripped.loc[~stripped.eq("").all(axis=1)].copy()
    if work.empty:
        return empty_months(), None
    month_ok = work["Month"].map(lambda value: _MONTH.fullmatch(value) is not None)
    numbers = {
        column: work[column].map(_number)
        for column in REQUIRED_MONTH_COLUMNS
        if column != "Month"
    }
    bad_amount = pd.Series(False, index=work.index)
    for series in numbers.values():
        bad_amount = bad_amount | series.map(_is_nan)
    bad_month = ~month_ok
    keep = ~(bad_month | bad_amount)
    kept = work.loc[keep, ["Month"]].copy()
    for column, series in numbers.items():
        kept[column] = series.loc[kept.index].astype(float)
    for column in OPTIONAL_MONTH_NUMERIC:
        if column in work.columns:
            kept[column] = work.loc[kept.index, column].map(_number).astype(float)
    dupes = int(kept["Month"].duplicated().sum()) if not kept.empty else 0
    if not kept.empty:
        kept = kept.drop_duplicates("Month", keep="first")
        kept = kept.sort_values("Month", kind="mergesort").reset_index(drop=True)
        kept["Month"] = kept["Month"].astype("string")
    warning = _join(
        _drop_sentence(int(bad_month.sum()), "Month could not be read"),
        _drop_sentence(int((bad_amount & ~bad_month).sum()), "a month amount could not be read"),
        _drop_sentence(dupes, "it repeated a month"),
    )
    if kept.empty:
        return empty_months(), warning
    return kept, warning


def _parse_meta(text: str) -> dict[str, str]:
    frame = _read_block(text)
    missing = [column for column in META_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + "meta table: " + ", ".join(missing) + ".")
    meta: dict[str, str] = {}
    if frame.empty:
        return meta
    for _, row in frame.iterrows():
        key = _text(row["Key"])
        if key == "":
            continue
        meta[key] = _text(row["Value"])
    return meta


def _parse_fixed_bills(text: str) -> tuple[pd.DataFrame, str | None]:
    return _parse_due(text, table="fixed bills", noun="fixed-bill amount")


def _parse_income_sources(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _read_block(text)
    missing = [column for column in INCOME_SOURCE_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + "income sources table: " + ", ".join(missing) + ".")
    if frame.empty:
        return empty_income_sources(), None
    work = frame.apply(lambda column: column.map(_text))
    work = work.loc[~work.eq("").all(axis=1)].copy()
    if work.empty:
        return empty_income_sources(), None
    month_ok = work["Month"].map(lambda value: _MONTH.fullmatch(value) is not None)
    source_ok = work["Source"].ne("")
    amounts = work["Amount"].map(_number)
    amount_bad = amounts.map(_is_nan)
    keep = month_ok & source_ok & ~amount_bad
    kept = work.loc[keep, ["Month", "Source"]].copy()
    if kept.empty:
        kept = empty_income_sources()
    else:
        kept["Amount"] = amounts.loc[kept.index].astype(float)
        kept["Month"] = kept["Month"].astype("string")
        kept["Source"] = kept["Source"].astype("string")
        if "Date" in work.columns:
            kept["Date"] = work.loc[kept.index, "Date"].astype("string")
        else:
            kept["Date"] = ""
        kept = kept.reset_index(drop=True)
    warning = _join(
        _drop_sentence(int((~month_ok).sum()), "Month could not be read"),
        _drop_sentence(int((month_ok & ~source_ok).sum()), "a source was blank"),
        _drop_sentence(int((month_ok & source_ok & amount_bad).sum()), "an income amount could not be read"),
    )
    return kept, warning


def _parse_due(
    text: str,
    *,
    table: str = "due items",
    noun: str = "due-item amount",
) -> tuple[pd.DataFrame, str | None]:
    frame = _read_block(text)
    missing = [column for column in DUE_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + table + " table: " + ", ".join(missing) + ".")
    if frame.empty:
        return empty_due_items(), None
    work = frame.apply(lambda column: column.map(_text))
    work = work.loc[~work.eq("").all(axis=1)].copy()
    if work.empty:
        return empty_due_items(), None
    amounts = work["Amount"].map(_number)
    bad = amounts.map(_is_nan) & work["Amount"].ne("")
    work["Amount"] = amounts.astype(float)
    for column in ("Date", "Description", "Category", "Status", "Notes"):
        work[column] = work[column].astype("string")
    warning = _issue_sentence(int(bad.sum()), noun)
    return work.loc[:, list(DUE_COLUMNS)].reset_index(drop=True), warning


def _parse_cards(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _read_block(text)
    missing = [column for column in CARD_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + "cards table: " + ", ".join(missing) + ".")
    if frame.empty:
        return empty_cards(), None
    work = frame.apply(lambda column: column.map(_text))
    work = work.loc[~work.eq("").all(axis=1)].copy()
    if work.empty:
        return empty_cards(), None
    bad = 0
    for column in CARD_NUMBERS:
        parsed = work[column].map(_number)
        bad += int((parsed.map(_is_nan) & work[column].ne("")).sum())
        work[column] = parsed.astype(float)
    for column in ("Card", "DueDate", "StatementSource", "MinSource", "Notes"):
        work[column] = work[column].astype("string")
    warning = _issue_sentence(bad, "card amount")
    return work.loc[:, list(CARD_COLUMNS)].reset_index(drop=True), warning


def _parse_actuals(text: str) -> tuple[pd.DataFrame, str | None]:
    frame = _read_block(text)
    missing = [column for column in ACTUAL_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN + "actuals table: " + ", ".join(missing) + ".")
    if frame.empty:
        return empty_actuals(), None
    work = frame.apply(lambda column: column.map(_text))
    work = work.loc[~work.eq("").all(axis=1)].copy()
    if work.empty:
        return empty_actuals(), None
    bad = 0
    for column in ACTUAL_NUMBERS:
        parsed = work[column].map(_number)
        bad += int((parsed.map(_is_nan) & work[column].ne("")).sum())
        work[column] = parsed.astype(float)
    for column in ("Month", "FrozenOn", "Scenario"):
        work[column] = work[column].astype("string")
    warning = _issue_sentence(bad, "actuals amount")
    return work.loc[:, list(ACTUAL_COLUMNS)].reset_index(drop=True), warning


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
    frame.columns = [str(column).strip() for column in frame.columns]
    return frame


def _intro(load: CFPlan, today: date) -> None:
    st.caption(PAGE_CAPTION)
    income = _text(load.meta.get("income_caption", ""))
    if income:
        st.caption(income)
    as_of = _text(load.meta.get("as_of", "")) or today.isoformat()
    timezone = _text(load.meta.get("timezone", "")) or "America/Phoenix"
    st.caption(f"As of {as_of} ({timezone}).")


def _render_this_month(load: CFPlan, today: date) -> None:
    st.subheader("This month")
    st.caption(THIS_MONTH_CAPTION)
    if load.months.empty:
        st.caption("No months in this plan.")
        return
    month = _pick_cash_month(load.months, today, _plan_start(load.meta))
    if month == "":
        st.caption("No months in this plan.")
        return
    phrase = _month_phrase(month)
    today_key = today.strftime("%Y-%m")
    if month == today_key:
        st.caption(f"Showing {phrase}, this month.")
    else:
        st.caption(f"Showing {phrase}.")
    cash = month_cash_view(
        load.months,
        load.due_items,
        load.cards,
        load.fixed_bills,
        load.income_sources,
        month,
        today=today,
    )
    if not cash.income_lines.empty:
        st.caption("Usual income")
        show_money_table(cash.income_lines, ["Amount"])
    if cash.used_income_fallback:
        st.caption(INCOME_FALLBACK_CAPTION)
    elif cash.income_lines.empty:
        st.caption(NO_USUAL_INCOME_CAPTION)
    _render_cash_metrics(cash)
    if cash.paydown_note is not None:
        st.caption(
            f"A line of credit principal paydown of {format_money(cash.paydown_note)} "
            "is not taken out of this month's cash. Cura stays in the income."
        )
    if cash.used_fixed_fallback:
        st.caption(FIXED_FALLBACK_CAPTION)
    st.caption(CARD_STATEMENT_CAPTION)
    if cash.bills.empty:
        st.caption("No bills due this month.")
    else:
        st.caption("Bills due")
        show_money_table(cash.bills, ["Amount", "Cash left"])
    st.caption(PLAN_BELOW_CAPTION)


def _pick_cash_month(months: pd.DataFrame, today: date, plan_start: str) -> str:
    seen: list[str] = []
    for value in months["Month"].tolist():
        month = _text(value)
        if _MONTH.fullmatch(month) and month not in seen:
            seen.append(month)
    if not seen:
        return ""
    default = default_cash_month(months, today, plan_start)
    current = st.session_state.get(CASH_MONTH_KEY)
    if current not in seen:
        st.session_state[CASH_MONTH_KEY] = default if default in seen else seen[0]
    today_key = today.strftime("%Y-%m")
    picked = st.selectbox(
        "Month",
        seen,
        format_func=lambda month: _cash_month_label(month, today_key),
        key=CASH_MONTH_KEY,
    )
    return _text(picked)


def _render_cash_metrics(cash: MonthCash) -> None:
    columns = st.columns(3)
    columns[0].metric("Starting income", format_money(cash.starting_income), border=True)
    columns[1].metric("Bills still due", format_money(cash.bills_due), border=True)
    columns[2].metric(cash_outcome_label(cash.left), format_signed_money(cash.left), border=True)


def _cash_month_label(month: str, today_key: str) -> str:
    phrase = _month_phrase(month)
    if month == today_key:
        return f"{phrase} (this month)"
    return phrase


def _controls(meta: Mapping[str, str]) -> tuple[bool, int, bool]:
    left, middle, right = st.columns([1.1, 1, 1.6])
    if "cf_include_lbsf" not in st.session_state:
        st.session_state["cf_include_lbsf"] = True
    with left:
        include_lbsf = st.toggle("Include LBSF note", key="cf_include_lbsf")
    if "cf_horizon" not in st.session_state:
        st.session_state["cf_horizon"] = HORIZON_12
    with middle:
        horizon = st.radio("View", [HORIZON_12, HORIZON_24], horizontal=True, key="cf_horizon")
    if "cf_scenario" not in st.session_state:
        default = _text(meta.get("default_scenario", "full")).casefold()
        st.session_state["cf_scenario"] = MIN_LABEL if default == "min" else FULL_LABEL
    with right:
        scenario = st.radio("Scenario", [FULL_LABEL, MIN_LABEL], horizontal=True, key="cf_scenario")
    count = VIEW_24 if horizon == HORIZON_24 else VIEW_12
    return bool(include_lbsf), count, scenario == FULL_LABEL


def _rule_captions(meta: Mapping[str, str], include_lbsf: bool) -> None:
    if include_lbsf:
        st.caption(_text(meta.get("lbsf_rule", "")) or LBSF_CAPTION)
    else:
        st.caption(LBSF_OFF)
    st.caption(_text(meta.get("card_rule", "")) or CARD_CAPTION)


def _render_summary(window: pd.DataFrame, *, include_lbsf: bool, pay_in_full: bool) -> None:
    summary = summarize_window(window, include_lbsf=include_lbsf, pay_in_full=pay_in_full)
    labels = 4 if not pay_in_full else 3
    columns = st.columns(labels)
    net_kwargs: dict[str, object] = {"border": True}
    if summary.net_excl_lbsf is not None:
        net_kwargs["delta"] = f"Net excl. LBSF: {format_money(summary.net_excl_lbsf)}"
        net_kwargs["delta_color"] = "gray"
        net_kwargs["delta_arrow"] = "off"
    columns[0].metric("Net", format_signed_money(summary.net), **net_kwargs)
    columns[1].metric("Short months", f"{summary.short_months}", border=True)
    columns[2].metric("Peak balance-sheet drain", format_money(summary.peak_drain), border=True)
    if not pay_in_full:
        columns[3].metric("Card statement deferred", format_money(summary.cards_deferred), border=True)
    st.caption(SUMMARY_CAPTION)
    if not pay_in_full:
        st.caption(DEFERRED_CAPTION)
    if not window.empty:
        st.caption(interest_line(window, include_lbsf=include_lbsf))
    span = window_span(window)
    if span:
        st.caption(f"Showing {span}.")


def _render_months(
    window: pd.DataFrame,
    meta: Mapping[str, str],
    *,
    include_lbsf: bool,
    pay_in_full: bool,
    today: date,
) -> None:
    st.subheader("Monthly plan")
    gap = _text(meta.get("checking_gap", ""))
    if gap:
        st.caption(gap)
    view = monthly_view(window, include_lbsf=include_lbsf, pay_in_full=pay_in_full, today=today)
    if view.empty:
        st.caption("No months in this view.")
        return
    show_money_table(view, MONTH_MONEY)


def _render_chart(
    window: pd.DataFrame,
    *,
    include_lbsf: bool,
    pay_in_full: bool,
    today: date,
) -> None:
    st.subheader("Running total")
    st.caption(CHART_CAPTION)
    chart = cumulative_chart(window, include_lbsf=include_lbsf, pay_in_full=pay_in_full, today=today)
    if chart is None:
        st.caption("No months to chart.")
        return
    st.altair_chart(chart, width="stretch")


def _render_due(items: pd.DataFrame) -> None:
    st.subheader("Other Expenses Due")
    st.caption(DUE_NOTE)
    view = due_items_view(items)
    if view.empty:
        st.caption("None yet.")
        return
    show_money_table(view, ["Amount"])


def _render_cards(cards: pd.DataFrame) -> None:
    st.subheader("Cards due")
    st.caption(DOUBLE_COUNT_CAPTION)
    view = cards_view(cards)
    if view.empty:
        st.caption("No cards on file.")
        return
    st.dataframe(view, width="stretch", hide_index=True)
    st.caption(CARDS_TOTAL_CAPTION)


def _render_actuals(actuals: pd.DataFrame) -> None:
    st.subheader("Plan vs actual")
    view = actuals_view(actuals)
    if view.empty:
        st.caption(ACTUALS_EMPTY)
        return
    st.caption(ACTUALS_NOTE)
    show_money_table(view, ACTUAL_MONEY)


def _month_series(months: pd.DataFrame, month: str) -> pd.Series | None:
    if months.empty or "Month" not in months.columns:
        return None
    match = months.loc[months["Month"].map(_text).eq(_text(month))]
    if match.empty:
        return None
    return match.iloc[0]


def _income_for_month(
    sources: pd.DataFrame,
    row: pd.Series | None,
    month: str,
) -> tuple[pd.DataFrame, float, bool]:
    """Cura plus Chipotle, plus PEM in the month it arrives, or the month total."""
    named = _named_income_rows(sources, month)
    if named is None:
        lines, total = _fallback_income_lines(row)
        return lines, total, True
    built = _starting_lines(named, row)
    return _income_frame(built), _sum_amounts(amount for _, amount, _ in built), False


def _named_income_rows(sources: pd.DataFrame, month: str) -> list[tuple[str, float, str]] | None:
    """Rows for the month, or None when the month is not in the table."""
    if sources is None or sources.empty or "Month" not in sources.columns or "Source" not in sources.columns:
        return None
    keys = sources["Month"].map(_text)
    chosen = sources.loc[keys.eq(_text(month))]
    if chosen.empty:
        return None
    rows: list[tuple[str, float, str]] = []
    for _, record in chosen.iterrows():
        source = _text(record.get("Source"))
        if source == "":
            continue
        amount = _number(record.get("Amount")) if "Amount" in chosen.columns else float("nan")
        when = _text(record.get("Date")) if "Date" in chosen.columns else ""
        rows.append((source, amount, when))
    if not rows:
        return None
    return rows


def _starting_lines(
    named: list[tuple[str, float, str]],
    row: pd.Series | None,
) -> list[tuple[str, float, str]]:
    """Cura, then Chipotle, then PEM. A note alias is labeled Cura and kept."""
    explicit_cura = any(_text(source).casefold() == "cura" for source, _, _ in named)
    grouped: dict[str, list[tuple[float, str]]] = {
        CURA_LABEL: [],
        CHIPOTLE_LABEL: [],
        PEM_LABEL: [],
    }
    for source, amount, when in named:
        if _is_nan(amount):
            continue
        label = _starting_label(source)
        if label is None:
            continue
        if label == CURA_LABEL and explicit_cura and _text(source).casefold() != "cura":
            continue
        rounded = round(float(amount), 2)
        if label == PEM_LABEL and abs(rounded) < 0.005:
            continue
        grouped[label].append((rounded, when))
    if not grouped[CURA_LABEL] and row is not None:
        receipt = _optional_amount(row, "lbsf_receipt")
        if receipt is not None:
            grouped[CURA_LABEL].append((receipt, ""))
    lines: list[tuple[str, float, str]] = []
    for label in (CURA_LABEL, CHIPOTLE_LABEL, PEM_LABEL):
        items = grouped[label]
        if not items:
            continue
        total = _sum_amounts(amount for amount, _when in items)
        when = next((date for _amount, date in items if _text(date)), "")
        lines.append((label, total, when))
    return lines


def _fallback_income_lines(row: pd.Series | None) -> tuple[pd.DataFrame, float]:
    """No source rows: keep the note as Cura and the rest of usual income."""
    if row is None:
        return empty_income_lines(), 0.0
    lines: list[tuple[str, float, str]] = []
    receipt = _optional_amount(row, "lbsf_receipt")
    if receipt is not None:
        lines.append((CURA_LABEL, receipt, ""))
    other = _optional_amount(row, "income_excl_lbsf")
    if other is not None:
        lines.append((OTHER_USUAL_INCOME, other, ""))
    if not lines:
        income = _optional_amount(row, "income")
        if income is not None:
            lines.append(("Usual income", income, ""))
    return _income_frame(lines), _sum_amounts(amount for _, amount, _ in lines)


def _income_frame(lines: list[tuple[str, float, str]]) -> pd.DataFrame:
    if not lines:
        return empty_income_lines()
    frame = pd.DataFrame(
        {
            "Source": [label for label, _, _ in lines],
            "Amount": [amount for _, amount, _ in lines],
            "Date": [when for _, _, when in lines],
        }
    )
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame["Amount"] = pd.to_numeric(frame["Amount"], errors="coerce")
    return frame


def _sum_amounts(amounts) -> float:
    total = 0.0
    for amount in amounts:
        total = round(total + float(amount), 2)
    return total


def _starting_label(source: object) -> str | None:
    """Cura, Chipotle, or PEM. Other names, including VWH, are not the start."""
    name = " ".join(_text(source).casefold().split())
    if name == "":
        return None
    if "chipotle" in name:
        return CHIPOTLE_LABEL
    if "pem" in name:
        return PEM_LABEL
    if name == "cura" or _is_note_receipt(source):
        return CURA_LABEL
    return None


def _is_note_receipt(source: object) -> bool:
    """True for the note principal. Interest on the note is not Cura."""
    name = " ".join(_text(source).casefold().split())
    if name == "":
        return False
    if "harbor note" in name or "note receipt" in name:
        return True
    if name in {"note", "note receipts"}:
        return True
    return "lbsf" in name and "interest" not in name


def _bill_drafts(
    row: pd.Series | None,
    due_items: pd.DataFrame,
    cards: pd.DataFrame,
    fixed_bills: pd.DataFrame,
    month: str,
    *,
    today: date | None = None,
) -> tuple[list[dict[str, object]], bool]:
    drafts: list[dict[str, object]] = []
    order = 0

    def add(when: object, bill: str, amount: float, status: str, notes: str) -> None:
        nonlocal order
        drafts.append(
            {
                "Due date": when,
                "Bill": bill,
                "Amount": amount,
                "Status": status,
                "Notes": notes,
                "_order": order,
            }
        )
        order += 1

    fixed = _dated_in_month(fixed_bills, month, "Date")
    due = _dated_in_month(due_items, month, "Date")
    used_fallback = fixed.empty
    if used_fallback:
        for when, bill, amount, status, notes in _fallback_lumps(
            row,
            month,
            skip_checking=_has_checking_due_items(due),
        ):
            add(when, bill, amount, status, notes)
    else:
        for _, record in fixed.iterrows():
            add(
                record["_date"],
                _text(record.get("Description")) or "Bill",
                _number(record.get("Amount")),
                _text(record.get("Status")),
                _text(record.get("Notes")),
            )
    for _, record in due.iterrows():
        add(
            record["_date"],
            _text(record.get("Description")) or "Bill",
            _number(record.get("Amount")),
            _text(record.get("Status")),
            _text(record.get("Notes")),
        )
    in_month, past_due = _cards_for_month(cards, month, today)
    for _, record in past_due.iterrows():
        _add_card(add, record, past_due=True)
    for _, record in in_month.iterrows():
        _add_card(add, record, past_due=False)
    if in_month.empty:
        full = _optional_amount(row, "exp_cards_full") if row is not None else None
        if full is not None:
            add(_month_end(month), CARD_BILL, full, "Due", CARD_LUMP_NOTE)
    return drafts, used_fallback


def _has_checking_due_items(due: pd.DataFrame) -> bool:
    """True when this month already lists checking-paid bills on a due date."""
    if due.empty or "Category" not in due.columns:
        return False
    return any(_is_checking_due_category(value) for value in due["Category"])


def _is_checking_due_category(category: object) -> bool:
    return " ".join(_text(category).casefold().split()) == CHECKING_DUE_CATEGORY.casefold()


def _cards_for_month(
    cards: pd.DataFrame,
    month: str,
    today: date | None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Cards due in the month, plus unpaid cards past due on the current month."""
    in_month = _dated_in_month(cards, month, "DueDate")
    current = today.strftime("%Y-%m") if today is not None else ""
    if (
        current != _text(month)
        or cards is None
        or cards.empty
        or "DueDate" not in cards.columns
        or not _MONTH.fullmatch(_text(month))
    ):
        return in_month, pd.DataFrame()
    stamps = pd.to_datetime(cards["DueDate"], errors="coerce")
    past = stamps.notna() & (stamps < _month_start(month))
    kept = cards.loc[past].copy()
    if kept.empty:
        return in_month, kept
    kept["_date"] = stamps.loc[kept.index]
    return in_month, kept


def _add_card(add, record: pd.Series, *, past_due: bool) -> None:
    amount = _number(record.get("FullPayAmount")) if "FullPayAmount" in record.index else float("nan")
    notes = _text(record.get("Notes"))
    if _is_nan(amount) and notes == "":
        notes = "Statement not on file."
    if past_due and PAST_DUE_NOTE.casefold() not in notes.casefold():
        notes = f"{notes} {PAST_DUE_NOTE}".strip()
    add(record["_date"], _text(record.get("Card")) or "Card", amount, "Due", notes)


def _fallback_lumps(
    row: pd.Series | None,
    month: str,
    *,
    skip_checking: bool,
) -> list[tuple[object, str, float, str, str]]:
    if row is None or not _MONTH.fullmatch(_text(month)):
        return []
    day = _month_start(month)
    lumps: list[tuple[object, str, float, str, str]] = []
    recurring = _recurring_amount(row)
    if recurring is not None:
        lumps.append((day, RECURRING_BILL, recurring, "Due", NO_DUE_DATE_NOTE))
    if not skip_checking:
        checking = _optional_amount(row, "exp_checking_unobserved")
        if checking is not None:
            note = CHECKING_ZERO_NOTE if abs(checking) < 0.005 else NO_DUE_DATE_NOTE
            lumps.append((day, CHECKING_BILL, checking, "Due", note))
    interest = _optional_amount(row, "exp_loc_interest")
    if interest is not None:
        lumps.append((day, INTEREST_BILL, interest, "Due", NO_DUE_DATE_NOTE))
    return lumps


def _recurring_amount(row: pd.Series) -> float | None:
    """The recurring column, or recurring implied by the other month totals."""
    explicit = _optional_amount(row, "exp_recurring")
    if explicit is not None:
        return explicit
    other = _optional_amount(row, "exp_other")
    interest = _optional_amount(row, "exp_loc_interest")
    if other is None or interest is None:
        return None
    checking = _optional_amount(row, "exp_checking_unobserved")
    paydown = _optional_amount(row, "exp_lbsf_paydown")
    derived = round(
        other - interest - (0.0 if checking is None else checking) - (0.0 if paydown is None else paydown),
        2,
    )
    if abs(derived) < 0.005:
        return None
    return derived


def _cash_after_bills(
    drafts: list[dict[str, object]],
    starting: float,
) -> tuple[pd.DataFrame, float, float]:
    if not drafts:
        return empty_cash_bills(), 0.0, round(float(starting), 2)
    ordered = sorted(drafts, key=lambda item: (_sort_date(item["Due date"]), int(item["_order"])))
    cash = round(float(starting), 2)
    counted = 0.0
    rows: list[dict[str, object]] = []
    for item in ordered:
        amount = _number(item["Amount"])
        status = _text(item["Status"])
        notes = _text(item["Notes"])
        bill = _text(item["Bill"])
        if _is_principal_paydown(bill):
            status = "Note"
            if "not subtracted" not in notes.casefold():
                notes = f"{notes} {PAYDOWN_ROW_NOTE}".strip()
        elif _bill_counts(status, amount):
            amount = round(float(amount), 2)
            cash = round(cash - amount, 2)
            counted = round(counted + amount, 2)
        elif not _is_nan(amount):
            amount = round(float(amount), 2)
        rows.append(
            {
                "Due date": item["Due date"],
                "Bill": bill,
                "Amount": amount,
                "Status": status,
                "Cash left": cash,
                "Notes": notes,
            }
        )
    frame = pd.DataFrame(rows, columns=list(CASH_COLUMNS))
    frame["Due date"] = pd.to_datetime(frame["Due date"], errors="coerce")
    frame["Amount"] = pd.to_numeric(frame["Amount"], errors="coerce")
    frame["Cash left"] = pd.to_numeric(frame["Cash left"], errors="coerce")
    return frame, counted, cash


def _sort_date(value: object) -> tuple[int, pd.Timestamp]:
    stamp = pd.to_datetime(value, errors="coerce")
    if pd.isna(stamp):
        return (1, pd.Timestamp.max)
    return (0, pd.Timestamp(stamp))


def _dated_in_month(frame: pd.DataFrame, month: str, date_column: str) -> pd.DataFrame:
    if frame is None or frame.empty or date_column not in frame.columns:
        return pd.DataFrame()
    stamps = pd.to_datetime(frame[date_column], errors="coerce")
    keys = stamps.dt.strftime("%Y-%m")
    kept = frame.loc[keys.eq(_text(month))].copy()
    kept["_date"] = stamps.loc[kept.index]
    return kept


def _month_start(month: str) -> pd.Timestamp:
    return pd.Timestamp(f"{month}-01")


def _month_end(month: str) -> pd.Timestamp:
    year = int(month[:4])
    mon = int(month[5:7])
    last = calendar.monthrange(year, mon)[1]
    return pd.Timestamp(year=year, month=mon, day=last)


def _optional_amount(row: pd.Series, column: str) -> float | None:
    if column not in row.index:
        return None
    number = _number(row[column])
    if _is_nan(number):
        return None
    return round(float(number), 2)


def _is_paid_status(status: object) -> bool:
    return _text(status).casefold() == "paid"


def _is_principal_paydown(bill: object) -> bool:
    """The line-of-credit principal paydown. Interest is still a bill."""
    text = " ".join(_text(bill).casefold().split())
    if text == "":
        return False
    if "paydown" in text:
        return True
    return "principal" in text and "line of credit" in text


def _paydown_note_amount(row: pd.Series | None, bills: pd.DataFrame) -> float | None:
    """Amount of the paydown note. None when this month has no paydown."""
    total = 0.0
    found = False
    if bills is not None and not bills.empty and "Bill" in bills.columns:
        for _, record in bills.iterrows():
            if not _is_principal_paydown(record["Bill"]):
                continue
            found = True
            amount = _number(record["Amount"])
            if not _is_nan(amount):
                total = round(total + amount, 2)
    if found:
        return total
    if row is None:
        return None
    column = _optional_amount(row, "exp_lbsf_paydown")
    if column is None or abs(column) < 0.005:
        return None
    return column


def _bill_counts(status: object, amount: float) -> bool:
    if _is_paid_status(status):
        return False
    return not _is_nan(amount)


def _plan_start(meta: Mapping[str, str]) -> str:
    value = _text(meta.get("plan_start", ""))
    if _MONTH.fullmatch(value):
        return value
    return ""


def _suffix(include_lbsf: bool, pay_in_full: bool) -> str:
    scenario = "full" if pay_in_full else "min"
    if include_lbsf:
        return scenario
    return f"{scenario}_excl_lbsf"


def _month_label(month: str, today_key: str) -> str:
    if today_key and month == today_key:
        return f"{month} · this month"
    return month


def _month_phrase(month: str) -> str:
    if not _MONTH.fullmatch(month):
        return month
    year = int(month[:4])
    index = int(month[5:7]) - 1
    return f"{_MONTH_NAMES[index]} {year}"


def _scenario_label(value: object) -> str:
    key = _text(value).casefold()
    if key == "full":
        return "Pay in full"
    if key == "min":
        return "Pay minimums"
    return _text(value)


def _amount_text(value: object, source: str) -> str:
    number = _number(value)
    if _is_nan(number):
        return NOT_ON_FILE
    text = format_money(number)
    if source.casefold().startswith("estim"):
        return f"{text} est."
    return text


def _numeric(series: pd.Series) -> list[float]:
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float).tolist()


def _sum(series: pd.Series) -> float:
    values = pd.to_numeric(series, errors="coerce").fillna(0)
    if values.empty:
        return 0.0
    return float(values.sum())


def _unusable(load: CFPlan) -> bool:
    if not load.months.empty or not load.warning:
        return False
    return any(piece in load.warning for piece in _FILE_PROBLEMS)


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
    return f"{count} {noun} {verb} unreadable. The row is still listed."


def _number(value: object) -> float:
    if isinstance(value, bool) or value is None:
        return float("nan")
    if isinstance(value, (int, float)):
        number = float(value)
        return number if _finite(number) else float("nan")
    text = _text(value).replace("$", "").replace(",", "")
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
    return not _finite(value)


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
