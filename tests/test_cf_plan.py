"""CF Planning page. Fixtures are fake sample rows, not an account export."""

from __future__ import annotations

import base64
import csv
import gzip
import io
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from kirbancials.activity import decode_gzip_csv
from kirbancials.cf_plan import (
    ACTUALS_EMPTY,
    CARD_BILL,
    CARD_COLUMNS,
    CARD_STATEMENT_CAPTION,
    CF_ENV,
    CF_ENV_GZ,
    CF_PAGE,
    CF_SAMPLE_TODAY,
    CHECKING_BILL,
    DEFERRED_CAPTION,
    DUE_COLUMNS,
    DUE_NOTE,
    FULL_LABEL,
    HORIZON_24,
    INCOME_SOURCE_COLUMNS,
    INTEREST_BILL,
    MIN_LABEL,
    NO_CF,
    NOT_ON_FILE,
    PLAN_BELOW_CAPTION,
    RECURRING_BILL,
    REQUIRED_MONTH_COLUMNS,
    SAMPLE_BANNER,
    SAMPLE_CF,
    THIS_MONTH_CAPTION,
    WITH_NOTE,
    WITHOUT_NOTE,
    actuals_view,
    cards_view,
    cash_outcome_label,
    cumulative_chart,
    default_cash_month,
    due_items_view,
    empty_cards,
    empty_due_items,
    empty_income_sources,
    month_cash_view,
    monthly_view,
    page_today,
    parse_cf_plan,
    resolve_cf_plan,
    summarize_window,
    window_months,
)
from kirbancials.formatting import format_money, format_signed_money

ROOT = Path(__file__).resolve().parents[1]
MISSING = Path("/tmp/cf-missing-file-84f8.csv")
SENTINEL = "ZZ-NOT-A-HEADER"
GZIP_LIMIT = 60_000


def _block(name: str, header: list[str], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return f"CF_PLAN_TABLE,{name}\n{buffer.getvalue().rstrip(chr(10))}"


def _month_row(**overrides: str) -> list[str]:
    values = {column: "0" for column in REQUIRED_MONTH_COLUMNS}
    values["Month"] = "2026-12"
    values.update(overrides)
    return [values[column] for column in REQUIRED_MONTH_COLUMNS]


def _meta(rows: list[list[str]] | None = None) -> str:
    body = rows if rows is not None else [
        ["as_of", "2026-12-01"],
        ["timezone", "America/Phoenix"],
        ["plan_start", "2026-12"],
        ["default_scenario", "full"],
    ]
    return _block("meta", ["Key", "Value"], body)


def _plan(*blocks: str) -> str:
    return "\n\n".join(blocks) + "\n"


def _gz(text: str) -> str:
    return base64.b64encode(gzip.compress(text.encode("utf-8"))).decode("ascii")


def _table(value):
    data = getattr(value, "data", None)
    if data is not None and not hasattr(value, "iloc"):
        return data
    return value


def _frame_with(app, column: str):
    found = []
    for node in app.dataframe:
        frame = _table(node.value)
        if column in list(frame.columns):
            found.append(frame)
    if len(found) != 1:
        raise AssertionError(f"{column}: {len(found)} frames")
    return found[0]


def _metric(app, label: str):
    for metric in app.metric:
        if metric.label == label:
            return metric
    raise AssertionError(label)


def _one_month(**overrides) -> "object":
    import pandas as pd

    values = {column: 0.0 for column in REQUIRED_MONTH_COLUMNS if column != "Month"}
    values["Month"] = "2026-12"
    values.update(overrides)
    return pd.DataFrame([values])


def _sample():
    loaded = resolve_cf_plan({}, secret_path=MISSING, sample_file=SAMPLE_CF)
    assert loaded.warning is None, loaded.warning
    return loaded


class ResolveTests(unittest.TestCase):
    def test_gzip_beats_plain_and_round_trips_the_sample(self) -> None:
        raw = SAMPLE_CF.read_text(encoding="utf-8")
        encoded = _gz(raw)
        self.assertLess(len(encoded), GZIP_LIMIT)
        self.assertEqual(decode_gzip_csv(encoded, CF_ENV_GZ), raw)
        plain = _plan(_block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income="1")]), _meta())
        loaded = resolve_cf_plan(
            {CF_ENV: plain, CF_ENV_GZ: encoded},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertFalse(loaded.is_sample)
        self.assertIn(CF_ENV_GZ, loaded.source_label)
        self.assertEqual(len(loaded.months), 24)
        self.assertEqual(loaded.months.iloc[0]["Month"], "2026-12")

    def test_plain_beats_secret_file_and_secret_beats_sample(self) -> None:
        plain = _plan(_block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income="1")]), _meta())
        secret = _plan(_block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income="2")]), _meta())
        sample = _plan(_block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income="3")]), _meta())
        folder = Path("/tmp/cf-plan-resolve-84f8")
        folder.mkdir(exist_ok=True)
        secret_path = folder / "cf_plan.csv"
        sample_path = folder / "sample.csv"
        secret_path.write_text(secret, encoding="utf-8")
        sample_path.write_text(sample, encoding="utf-8")
        from_plain = resolve_cf_plan({CF_ENV: plain}, secret_path=secret_path, sample_file=sample_path)
        self.assertAlmostEqual(float(from_plain.months.iloc[0]["income"]), 1)
        self.assertFalse(from_plain.is_sample)
        from_secret = resolve_cf_plan({}, secret_path=secret_path, sample_file=sample_path)
        self.assertAlmostEqual(float(from_secret.months.iloc[0]["income"]), 2)
        self.assertFalse(from_secret.is_sample)
        self.assertIn("cf_plan.csv", from_secret.source_label)
        from_sample = resolve_cf_plan({}, secret_path=MISSING, sample_file=sample_path)
        self.assertAlmostEqual(float(from_sample.months.iloc[0]["income"]), 3)
        self.assertTrue(from_sample.is_sample)
        self.assertEqual(from_sample.source_label, "bundled sample data")

    def test_blank_gzip_falls_through_to_plain_text(self) -> None:
        plain = _plan(_block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income="7")]), _meta())
        loaded = resolve_cf_plan(
            {CF_ENV_GZ: "   ", CF_ENV: plain},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertAlmostEqual(float(loaded.months.iloc[0]["income"]), 7)

    def test_bad_gzip_warns_and_does_not_use_the_plain_text(self) -> None:
        plain = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income=SENTINEL)]),
            _meta(),
        )
        loaded = resolve_cf_plan(
            {CF_ENV_GZ: base64.b64encode(b"this is not gzip").decode("ascii"), CF_ENV: plain},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertTrue(loaded.months.empty)
        self.assertIsNotNone(loaded.warning)
        assert loaded.warning is not None
        self.assertIn("could not be decoded", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_empty_env_with_no_files_is_the_not_configured_note(self) -> None:
        loaded = resolve_cf_plan({}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.months.empty)
        self.assertEqual(loaded.source_label, "none")
        self.assertFalse(loaded.is_sample)
        self.assertEqual(loaded.warning, NO_CF)


class ParseTests(unittest.TestCase):
    def test_sample_has_all_five_tables_and_the_fake_names(self) -> None:
        loaded = _sample()
        self.assertTrue(loaded.is_sample)
        self.assertEqual(list(loaded.months["Month"])[0], "2026-12")
        self.assertEqual(list(loaded.months["Month"])[-1], "2028-11")
        self.assertEqual(len(loaded.months), 24)
        self.assertEqual(
            list(loaded.due_items["Description"]),
            [
                "Garden wedding payment (sample)",
                "Sample moving cost",
                "Sample insurance renewal",
                "Sample club dues",
                "Sample vehicle registration",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
                "Line of credit principal paydown",
            ],
        )
        zero = loaded.due_items.loc[loaded.due_items["Description"].eq("Sample club dues")].iloc[0]
        self.assertAlmostEqual(float(zero["Amount"]), 0)
        self.assertIn("Amount is missing", zero["Notes"])
        self.assertEqual(loaded.cards.iloc[0]["Card"], "Sample card ending 1111")
        self.assertEqual(len(loaded.cards), 3)
        self.assertEqual(loaded.actuals.iloc[0]["Month"], "2026-11")
        self.assertEqual(loaded.meta["plan_start"], "2026-12")
        self.assertEqual(loaded.meta["timezone"], "America/Phoenix")
        self.assertEqual(loaded.meta["frozen_on"], "2026-12-01")
        self.assertIn("Harbor Note", loaded.meta["lbsf_rule"])
        self.assertIn("Oak Street lease", loaded.meta["income_caption"])
        self.assertIn("earmarked", loaded.meta["lbsf_rule"].casefold())
        joined = "\n".join(
            [
                SAMPLE_CF.read_text(encoding="utf-8"),
                loaded.meta["lbsf_rule"],
                loaded.meta["income_caption"],
            ]
        )
        self.assertNotIn("ending 7690", joined)
        self.assertNotIn("ending 5488", joined)

    def test_sample_columns_already_balance(self) -> None:
        months = _sample().months
        self.assertTrue((months["lbsf_receipt"] == months["exp_lbsf_paydown"]).all())
        self.assertTrue((months["exp_checking_unobserved"] == 0).all())
        for _, row in months.iterrows():
            self.assertAlmostEqual(
                float(row["exp_other"] + row["exp_one_off"] + row["exp_cards_full"]),
                float(row["expenses_full"]),
            )
            self.assertAlmostEqual(float(row["income"] - row["expenses_full"]), float(row["net_full"]))
            self.assertAlmostEqual(
                float(row["income_excl_lbsf"] - row["expenses_full_excl_lbsf"]),
                float(row["net_full_excl_lbsf"]),
            )
            self.assertAlmostEqual(
                float(row["net_full"] - row["net_min"]),
                float(row["exp_cards_min"] - row["exp_cards_full"]),
            )
        for suffix in ("full", "min", "full_excl_lbsf", "min_excl_lbsf"):
            running = 0.0
            for _, row in months.iterrows():
                running += float(row[f"net_{suffix}"])
                self.assertAlmostEqual(float(row[f"cumulative_{suffix}"]), running)
                self.assertAlmostEqual(float(row[f"bs_drain_{suffix}"]), max(0.0, -running))

    def test_december_uses_the_statement_and_later_months_match(self) -> None:
        months = _sample().months
        december = months.iloc[0]
        self.assertAlmostEqual(float(december["exp_cards_full"]), 3000)
        self.assertAlmostEqual(float(december["exp_cards_min"]), 150)
        self.assertAlmostEqual(float(december["exp_cards_deferred"]), 2850)
        self.assertAlmostEqual(float(december["exp_card_everyday"]), 2000)
        self.assertNotAlmostEqual(float(december["exp_cards_full"]), float(december["exp_card_everyday"]))
        self.assertAlmostEqual(float(december["net_full"]), float(december["net_full_excl_lbsf"]))
        self.assertAlmostEqual(float(december["lbsf_receipt"]), 5000)
        later = months.iloc[1:]
        self.assertTrue((later["exp_cards_full"] == later["exp_cards_min"]).all())
        self.assertTrue((later["exp_cards_deferred"] == 0).all())
        self.assertTrue((later["net_full"] == later["net_min"]).all())
        self.assertNotAlmostEqual(float(months.iloc[1]["net_full"]), float(months.iloc[1]["net_full_excl_lbsf"]))

    def test_missing_required_table_warns_and_does_not_raise(self) -> None:
        text = _meta()
        loaded = resolve_cf_plan({CF_ENV: text}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.months.empty)
        self.assertIsNotNone(loaded.warning)
        assert loaded.warning is not None
        self.assertIn("months", loaded.warning)
        self.assertIn("missing a required table", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_missing_month_column_names_the_header_and_not_the_cell(self) -> None:
        columns = [column for column in REQUIRED_MONTH_COLUMNS if column != "income_excl_lbsf"]
        row = [SENTINEL if column == "income" else "0" for column in columns]
        row[0] = "2026-12"
        text = _plan(_block("months", columns, [row]), _meta())
        loaded = resolve_cf_plan({CF_ENV: text}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.months.empty)
        assert loaded.warning is not None
        self.assertIn("income_excl_lbsf", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_unreadable_month_amount_is_dropped_without_the_cell_text(self) -> None:
        text = _plan(
            _block(
                "months",
                list(REQUIRED_MONTH_COLUMNS),
                [_month_row(Month="2026-12", income="4"), _month_row(Month="2027-01", income=SENTINEL)],
            ),
            _meta(),
        )
        loaded = parse_cf_plan(text)
        self.assertEqual(list(loaded.months["Month"]), ["2026-12"])
        assert loaded.warning is not None
        self.assertIn("dropped", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_optional_tables_may_be_absent_and_a_blank_due_amount_stays(self) -> None:
        text = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row()]),
            _block(
                "due_items",
                list(DUE_COLUMNS),
                [
                    ["2027-08-01", "Sample gift", "", "Personal", "Missing", "Amount is missing."],
                    ["2027-08-02", "Bad row", SENTINEL, "Personal", "Due", ""],
                ],
            ),
            _meta(),
        )
        loaded = parse_cf_plan(text)
        self.assertEqual(len(loaded.months), 1)
        self.assertTrue(loaded.cards.empty)
        self.assertTrue(loaded.actuals.empty)
        self.assertEqual(len(loaded.due_items), 2)
        self.assertTrue(loaded.income_sources.empty)
        self.assertTrue(loaded.fixed_bills.empty)
        gift = loaded.due_items.iloc[0]
        self.assertTrue(gift["Amount"] != gift["Amount"])
        assert loaded.warning is not None
        self.assertIn("still listed", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_header_only_actuals_are_empty(self) -> None:
        text = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row()]),
            _block("actuals", list(("Month", "Income", "Expenses", "Net", "PlanIncome", "PlanExpenses", "PlanNet", "FrozenOn", "Scenario")), []),
            _meta(),
        )
        loaded = parse_cf_plan(text)
        self.assertIsNone(loaded.warning)
        self.assertTrue(loaded.actuals.empty)
        self.assertTrue(actuals_view(loaded.actuals).empty)


class WindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.loaded = _sample()
        self.year = window_months(self.loaded.months, self.loaded.meta["plan_start"], 12)
        self.two_years = window_months(self.loaded.months, self.loaded.meta["plan_start"], 24)

    def test_twelve_and_twenty_four_months_change_the_row_count(self) -> None:
        self.assertEqual(len(self.year), 12)
        self.assertEqual(len(self.two_years), 24)
        self.assertEqual(list(self.year["Month"]), list(self.two_years["Month"])[:12])
        self.assertEqual(self.year.iloc[0]["Month"], "2026-12")
        self.assertEqual(self.year.iloc[-1]["Month"], "2027-11")
        self.assertEqual(self.two_years.iloc[-1]["Month"], "2028-11")

    def test_window_starts_at_plan_start(self) -> None:
        text = _plan(
            _block(
                "months",
                list(REQUIRED_MONTH_COLUMNS),
                [
                    _month_row(Month="2026-11", income="1", net_full="1"),
                    _month_row(Month="2026-12", income="9", net_full="9"),
                ],
            ),
            _meta([["plan_start", "2026-12"]]),
        )
        loaded = parse_cf_plan(text)
        window = window_months(loaded.months, "2026-12", 12)
        self.assertEqual(list(window["Month"]), ["2026-12"])

    def test_lbsf_off_uses_the_excl_columns_and_changes_net(self) -> None:
        on = summarize_window(self.year, include_lbsf=True, pay_in_full=True)
        off = summarize_window(self.year, include_lbsf=False, pay_in_full=True)
        self.assertAlmostEqual(on.net, float(self.year["net_full"].sum()))
        self.assertAlmostEqual(off.net, float(self.year["net_full_excl_lbsf"].sum()))
        self.assertAlmostEqual(on.net_excl_lbsf or 0, off.net)
        self.assertIsNone(off.net_excl_lbsf)
        self.assertNotAlmostEqual(on.net, off.net)
        shown = monthly_view(self.year, include_lbsf=False, pay_in_full=True)
        self.assertAlmostEqual(float(shown.iloc[1]["Expected income"]), float(self.year.iloc[1]["income_excl_lbsf"]))
        self.assertAlmostEqual(float(shown.iloc[1]["Net"]), float(self.year.iloc[1]["net_full_excl_lbsf"]))

    def test_full_pay_and_minimum_pay_differ_only_in_the_first_month(self) -> None:
        full = monthly_view(self.year, include_lbsf=True, pay_in_full=True)
        minimum = monthly_view(self.year, include_lbsf=True, pay_in_full=False)
        self.assertNotAlmostEqual(float(full.iloc[0]["Card payment"]), float(minimum.iloc[0]["Card payment"]))
        self.assertNotAlmostEqual(float(full.iloc[0]["Net"]), float(minimum.iloc[0]["Net"]))
        self.assertAlmostEqual(float(full.iloc[0]["Card payment"]), 3000)
        self.assertAlmostEqual(float(minimum.iloc[0]["Card payment"]), 150)
        for index in range(1, len(full)):
            self.assertAlmostEqual(float(full.iloc[index]["Card payment"]), float(minimum.iloc[index]["Card payment"]))
            self.assertAlmostEqual(float(full.iloc[index]["Net"]), float(minimum.iloc[index]["Net"]))
        minimum_off = monthly_view(self.year, include_lbsf=False, pay_in_full=False)
        full_off = monthly_view(self.year, include_lbsf=False, pay_in_full=True)
        self.assertNotAlmostEqual(float(full_off.iloc[0]["Net"]), float(minimum_off.iloc[0]["Net"]))
        self.assertAlmostEqual(float(full_off.iloc[2]["Net"]), float(minimum_off.iloc[2]["Net"]))
        summary = summarize_window(self.year, include_lbsf=True, pay_in_full=False)
        self.assertAlmostEqual(summary.cards_deferred, 2850)

    def test_due_items_and_cards_keep_the_sample_rows(self) -> None:
        due = due_items_view(self.loaded.due_items)
        self.assertEqual(due.iloc[0]["Description"], "Garden wedding payment (sample)")
        self.assertAlmostEqual(float(due.loc[due["Description"].eq("Sample club dues"), "Amount"].iloc[0]), 0)
        cards = cards_view(self.loaded.cards)
        self.assertEqual(cards.iloc[0]["Card"], "Sample card ending 1111")
        self.assertEqual(cards.iloc[0]["Statement"], format_money(2000))
        self.assertEqual(cards.iloc[0]["Minimum due"], format_money(100))
        self.assertIn("est.", cards.iloc[1]["Statement"])
        missing = cards.iloc[2]
        self.assertEqual(missing["Card"], "Sample card ending 3333")
        self.assertEqual(missing["Statement"], NOT_ON_FILE)
        self.assertEqual(missing["Minimum due"], NOT_ON_FILE)
        self.assertIn("not on file", missing["Notes"].casefold())
        self.assertEqual(cards.iloc[-1]["Card"], "Total")
        self.assertEqual(cards.iloc[-1]["Statement"], format_money(3000))
        self.assertEqual(cards.iloc[-1]["Minimum due"], format_money(150))
        actuals = actuals_view(self.loaded.actuals)
        self.assertEqual(actuals.iloc[0]["Month"], "2026-11")
        self.assertAlmostEqual(float(actuals.iloc[0]["Variance"]), 600)
        self.assertEqual(actuals.iloc[0]["Scenario"], "Pay in full")

    def test_due_items_sort_soonest_first(self) -> None:
        text = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row()]),
            _block(
                "due_items",
                list(DUE_COLUMNS),
                [
                    ["2027-07-20", "Later", "5", "Vehicle", "Due", ""],
                    ["2026-12-15", "Garden wedding payment (sample)", "2", "Personal", "Due", ""],
                    ["2027-06-01", "Sample club dues", "0", "Personal", "Missing", "Amount is missing."],
                ],
            ),
            _meta(),
        )
        view = due_items_view(parse_cf_plan(text).due_items)
        self.assertEqual(
            list(view["Description"]),
            ["Garden wedding payment (sample)", "Sample club dues", "Later"],
        )

    def test_chart_compiles_with_both_lbsf_lines(self) -> None:
        chart = cumulative_chart(
            self.year,
            include_lbsf=True,
            pay_in_full=True,
            today=date(2026, 12, 15),
        )
        self.assertIsNotNone(chart)
        assert chart is not None
        spec = chart.to_dict(validate=True)
        blob = str(spec)
        self.assertIn(WITH_NOTE, blob)
        self.assertIn(WITHOUT_NOTE, blob)
        self.assertIn("2026-12 · this month", blob)
        layers = spec.get("layer", [])
        marks = [layer.get("mark") for layer in layers]
        types = [mark.get("type") if isinstance(mark, dict) else mark for mark in marks]
        colors = [mark.get("color") for mark in marks if isinstance(mark, dict)]
        self.assertIn("area", types)
        self.assertIn("#ef9a9a", colors)
        self.assertIsNone(cumulative_chart(self.year.iloc[0:0], include_lbsf=True, pay_in_full=True))

    def test_this_month_marker_uses_the_clock_argument(self) -> None:
        marked = monthly_view(self.year, include_lbsf=True, pay_in_full=True, today=date(2026, 12, 15))
        plain = monthly_view(self.year, include_lbsf=True, pay_in_full=True, today=date(2024, 1, 1))
        self.assertEqual(marked.iloc[0]["Month"], "2026-12 · this month")
        self.assertEqual(plain.iloc[0]["Month"], "2026-12")

    def test_monthly_table_omits_bs_drain_and_keeps_the_file_column(self) -> None:
        shown = monthly_view(self.year, include_lbsf=True, pay_in_full=True)
        self.assertEqual(
            list(shown.columns),
            [
                "Month",
                "Expected income",
                "Recurring / other",
                "One-off",
                "Card payment",
                "Net",
                "Cumulative",
            ],
        )
        empty = monthly_view(self.year.iloc[0:0], include_lbsf=True, pay_in_full=True)
        self.assertEqual(list(empty.columns), list(shown.columns))
        for column in (
            "bs_drain_full",
            "bs_drain_min",
            "bs_drain_full_excl_lbsf",
            "bs_drain_min_excl_lbsf",
        ):
            self.assertIn(column, REQUIRED_MONTH_COLUMNS)
            self.assertIn(column, self.year.columns)
        summary = summarize_window(self.year, include_lbsf=True, pay_in_full=True)
        self.assertAlmostEqual(summary.peak_drain, float(self.year["bs_drain_full"].max()))


class MonthCashTests(unittest.TestCase):
    def test_sample_december_walks_cash_and_leaves_the_note_out(self) -> None:
        loaded = _sample()
        cash = month_cash_view(
            loaded.months,
            loaded.due_items,
            loaded.cards,
            loaded.fixed_bills,
            loaded.income_sources,
            "2026-12",
        )
        self.assertFalse(cash.used_income_fallback)
        self.assertFalse(cash.used_fixed_fallback)
        self.assertEqual(cash_outcome_label(cash.left), "Shortfall")
        self.assertEqual(list(cash.income_lines["Source"]), ["Cura", "Chipotle"])
        self.assertAlmostEqual(float(cash.income_lines.iloc[0]["Amount"]), 5000)
        self.assertEqual(str(cash.income_lines.iloc[0]["Date"])[:10], "2026-12-17")
        self.assertAlmostEqual(float(cash.income_lines.iloc[1]["Amount"]), 7000)
        self.assertAlmostEqual(cash.starting_income, 12000)
        self.assertAlmostEqual(cash.bills_due, 13400)
        self.assertAlmostEqual(cash.left, -1400)
        self.assertAlmostEqual(cash.paydown_note or 0, 5000)
        self.assertEqual(
            list(cash.bills["Bill"]),
            [
                "Sample HOA",
                "Sample water bill",
                "Sample utilities",
                "Checking-paid bills",
                "Sample tuition",
                "Garden wedding payment (sample)",
                "Line of credit principal paydown",
                "Sample card ending 1111",
                "Sample loan payment",
                "Sample card ending 2222",
                "Line of credit interest",
                "Sample card ending 3333",
            ],
        )
        self.assertEqual(
            [round(float(value), 2) for value in cash.bills["Cash left"]],
            [10500, 10500, 10000, 10000, 6000, 4000, 4000, 2000, 0, -1000, -1400, -1400],
        )
        water = cash.bills.loc[cash.bills["Bill"].eq("Sample water bill")].iloc[0]
        self.assertEqual(water["Status"], "Paid")
        self.assertAlmostEqual(float(water["Amount"]), 100)
        checking = cash.bills.loc[cash.bills["Bill"].eq("Checking-paid bills")].iloc[0]
        self.assertAlmostEqual(float(checking["Amount"]), 0)
        missing = cash.bills.loc[cash.bills["Bill"].eq("Sample card ending 3333")].iloc[0]
        self.assertTrue(missing["Amount"] != missing["Amount"])
        self.assertNotIn(RECURRING_BILL, cash.bills["Bill"].tolist())
        self.assertNotIn(CARD_BILL, cash.bills["Bill"].tolist())
        dates = list(cash.bills["Due date"])
        self.assertEqual(dates, sorted(dates))

    def test_sample_month_matches_the_plan_without_the_note(self) -> None:
        loaded = _sample()
        for _, row in loaded.months.iterrows():
            cash = month_cash_view(
                loaded.months,
                loaded.due_items,
                loaded.cards,
                loaded.fixed_bills,
                loaded.income_sources,
                row["Month"],
            )
            cura = cash.income_lines.loc[cash.income_lines["Source"].eq("Cura")].iloc[0]
            chipotle = cash.income_lines.loc[cash.income_lines["Source"].eq("Chipotle")].iloc[0]
            self.assertAlmostEqual(float(cura["Amount"]), float(row["lbsf_receipt"]))
            self.assertAlmostEqual(float(chipotle["Amount"]), 7000)
            self.assertAlmostEqual(cash.starting_income, float(cura["Amount"]) + float(chipotle["Amount"]))
            self.assertNotIn("VWH", cash.income_lines["Source"].tolist())
            paydown = cash.bills.loc[cash.bills["Bill"].eq("Line of credit principal paydown")]
            if float(row["exp_lbsf_paydown"]) > 0:
                self.assertEqual(len(paydown), 1)
                self.assertAlmostEqual(float(paydown.iloc[0]["Amount"]), float(row["exp_lbsf_paydown"]))
            else:
                self.assertTrue(paydown.empty)
            self.assertAlmostEqual(float(cash.bills["Cash left"].iloc[-1]), cash.left)
            self.assertAlmostEqual(cash.left, round(cash.starting_income - cash.bills_due, 2))

    def test_march_is_a_surplus_and_january_uses_the_card_lump(self) -> None:
        loaded = _sample()
        march = month_cash_view(
            loaded.months,
            loaded.due_items,
            loaded.cards,
            loaded.fixed_bills,
            loaded.income_sources,
            "2027-03",
        )
        self.assertEqual(list(march.income_lines["Source"]), ["Cura", "Chipotle"])
        self.assertAlmostEqual(march.starting_income, 12000)
        self.assertIn("Line of credit principal paydown", march.bills["Bill"].tolist())
        self.assertEqual(
            march.bills.loc[march.bills["Bill"].eq("Line of credit principal paydown"), "Status"].iloc[0],
            "Note",
        )
        self.assertEqual(cash_outcome_label(march.left), "Surplus")
        self.assertAlmostEqual(march.left, 1650)
        january = month_cash_view(
            loaded.months,
            loaded.due_items,
            loaded.cards,
            loaded.fixed_bills,
            loaded.income_sources,
            "2027-01",
        )
        self.assertAlmostEqual(january.starting_income, 7000)
        self.assertAlmostEqual(float(january.income_lines.loc[january.income_lines["Source"].eq("Cura"), "Amount"].iloc[0]), 0)
        self.assertAlmostEqual(january.left, -4350)
        self.assertNotIn("Line of credit principal paydown", january.bills["Bill"].tolist())
        self.assertIn("Sample moving cost", january.bills["Bill"].tolist())
        self.assertNotIn("Garden wedding payment (sample)", january.bills["Bill"].tolist())
        card = january.bills.loc[january.bills["Bill"].eq(CARD_BILL)].iloc[0]
        self.assertAlmostEqual(float(card["Amount"]), 2000)
        self.assertEqual(str(card["Due date"])[:10], "2027-01-31")
        june = month_cash_view(
            loaded.months,
            loaded.due_items,
            loaded.cards,
            loaded.fixed_bills,
            loaded.income_sources,
            "2027-06",
        )
        dues = june.bills.loc[june.bills["Bill"].eq("Sample club dues")].iloc[0]
        self.assertAlmostEqual(float(dues["Amount"]), 0)
        self.assertEqual(dues["Status"], "Missing")

    def test_missing_source_table_uses_income_excl_lbsf_and_lumps(self) -> None:
        import pandas as pd

        months = _one_month(
            income=16000,
            income_excl_lbsf=11000,
            exp_recurring=8000,
            exp_checking_unobserved=0,
            exp_loc_interest=400,
            exp_lbsf_paydown=5000,
            exp_other=13400,
            exp_cards_full=3000,
            exp_one_off=2000,
        )
        due = pd.DataFrame(
            [
                ["2026-12-15", "Garden wedding payment (sample)", 2000, "Personal", "Due", ""],
                ["2026-12-02", "Already sent", 50, "Personal", "Paid", ""],
                ["2026-12-04", "Sample club dues", 0, "Personal", "Missing", ""],
                ["2027-01-10", "Next month", 9, "Personal", "Due", ""],
            ],
            columns=list(DUE_COLUMNS),
        )
        cards = pd.DataFrame(
            [
                ["Later card", "2026-12-22", 1000, 50, 1000, 50, "Statement", "Statement", ""],
                ["Earlier card", "2026-12-18", 2000, 100, 2000, 100, "Statement", "Statement", ""],
                ["Blank card", "2026-12-28", "", "", "", "", "", "", ""],
            ],
            columns=list(CARD_COLUMNS),
        )
        cash = month_cash_view(months, due, cards, empty_due_items(), empty_income_sources(), "2026-12")
        self.assertTrue(cash.used_income_fallback)
        self.assertTrue(cash.used_fixed_fallback)
        self.assertEqual(list(cash.income_lines["Source"]), ["Other usual income"])
        self.assertAlmostEqual(cash.starting_income, 11000)
        self.assertNotIn("Line of credit principal paydown", cash.bills["Bill"].tolist())
        self.assertEqual(
            list(cash.bills["Bill"]),
            [
                RECURRING_BILL,
                CHECKING_BILL,
                INTEREST_BILL,
                "Already sent",
                "Sample club dues",
                "Garden wedding payment (sample)",
                "Earlier card",
                "Later card",
                "Blank card",
            ],
        )
        paid = cash.bills.loc[cash.bills["Bill"].eq("Already sent")].iloc[0]
        previous = cash.bills.iloc[int(paid.name) - 1]["Cash left"]
        self.assertAlmostEqual(float(paid["Cash left"]), float(previous))
        zero = cash.bills.loc[cash.bills["Bill"].eq("Sample club dues")].iloc[0]
        self.assertAlmostEqual(float(zero["Amount"]), 0)
        blank = cash.bills.loc[cash.bills["Bill"].eq("Blank card")].iloc[0]
        self.assertTrue(blank["Amount"] != blank["Amount"])
        self.assertAlmostEqual(float(blank["Cash left"]), float(cash.bills.iloc[int(blank.name) - 1]["Cash left"]))
        # 8000 + 0 + 400 + 2000 + 1000 + 2000. Paid 50 and the blank card do not count.
        self.assertAlmostEqual(cash.bills_due, 13400)
        self.assertAlmostEqual(cash.left, -2400)
        self.assertEqual(cash.bills.loc[cash.bills["Bill"].eq(CHECKING_BILL), "Notes"].iloc[0], "Amount is not on file yet.")
        noted_months = months.copy()
        noted_months["lbsf_receipt"] = 5000
        noted = month_cash_view(noted_months, due, cards, empty_due_items(), empty_income_sources(), "2026-12")
        self.assertEqual(list(noted.income_lines["Source"]), ["Cura", "Other usual income"])
        self.assertAlmostEqual(noted.starting_income, 16000)
        self.assertNotIn("Line of credit principal paydown", noted.bills["Bill"].tolist())
        with_paydown = pd.concat(
            [
                due,
                pd.DataFrame(
                    [["2026-12-17", "Line of credit principal paydown", 5000, "Loan", "Due", ""]],
                    columns=list(DUE_COLUMNS),
                ),
            ],
            ignore_index=True,
        )
        shown = month_cash_view(noted_months, with_paydown, cards, empty_due_items(), empty_income_sources(), "2026-12")
        self.assertIn("Line of credit principal paydown", shown.bills["Bill"].tolist())
        self.assertEqual(
            shown.bills.loc[shown.bills["Bill"].eq("Line of credit principal paydown"), "Status"].iloc[0],
            "Note",
        )
        self.assertAlmostEqual(shown.bills_due, 13400)
        self.assertAlmostEqual(shown.left, 2600)

    def test_cura_is_the_note_and_vwh_is_not_used_instead(self) -> None:
        import pandas as pd

        months = _one_month(income=16000, income_excl_lbsf=99999)
        sources = pd.DataFrame(
            [
                ["2026-12", "Chipotle", 7000],
                ["2026-12", "Cura", 4000],
                ["2026-12", "LBSF Principal", 5000],
                ["2026-12", "Harbor Note", 80],
                ["2026-12", "LBSF Interest", 25],
            ],
            columns=list(INCOME_SOURCE_COLUMNS),
        )
        cash = month_cash_view(months, empty_due_items(), empty_cards(), empty_due_items(), sources, "2026-12")
        self.assertEqual(list(cash.income_lines["Source"]), ["Cura", "Chipotle"])
        self.assertAlmostEqual(float(cash.income_lines.iloc[0]["Amount"]), 4000)
        self.assertAlmostEqual(cash.starting_income, 11000)
        self.assertFalse(cash.used_income_fallback)
        alias = pd.DataFrame(
            [["2026-12", "LBSF Principal (LTCG)", 5000], ["2026-12", "Chipotle NNN", 7000]],
            columns=list(INCOME_SOURCE_COLUMNS),
        )
        labeled = month_cash_view(months, empty_due_items(), empty_cards(), empty_due_items(), alias, "2026-12")
        self.assertEqual(list(labeled.income_lines["Source"]), ["Cura", "Chipotle"])
        self.assertAlmostEqual(labeled.starting_income, 12000)
        rents = pd.DataFrame(
            [["2026-12", "VWH rents", 4000], ["2026-12", "Chipotle", 7000]],
            columns=list(INCOME_SOURCE_COLUMNS),
        )
        named = month_cash_view(months, empty_due_items(), empty_cards(), empty_due_items(), rents, "2026-12")
        self.assertEqual(list(named.income_lines["Source"]), ["Chipotle"])
        self.assertAlmostEqual(named.starting_income, 7000)

    def test_pem_counts_in_january_and_not_in_december(self) -> None:
        import pandas as pd

        months = pd.DataFrame(
            [
                _one_month(Month="2026-12", income_excl_lbsf=99999).iloc[0],
                _one_month(Month="2027-01", income_excl_lbsf=99999).iloc[0],
            ]
        )
        december_sources = pd.DataFrame(
            [
                ["2026-12", "Cura", 4000, ""],
                ["2026-12", "Chipotle", 7000, ""],
                ["2026-12", "VWH", 3000, ""],
            ],
            columns=[*INCOME_SOURCE_COLUMNS, "Date"],
        )
        december = month_cash_view(
            months, empty_due_items(), empty_cards(), empty_due_items(), december_sources, "2026-12"
        )
        self.assertEqual(list(december.income_lines["Source"]), ["Cura", "Chipotle"])
        self.assertNotIn("PEM", december.income_lines["Source"].tolist())
        self.assertNotIn("VWH", december.income_lines["Source"].tolist())
        self.assertAlmostEqual(december.starting_income, 11000)

        january_sources = pd.DataFrame(
            [
                ["2027-01", "VWH", 3000, ""],
                ["2027-01", "Chipotle", 7000, ""],
                ["2027-01", "Cura", 4000, ""],
                ["2027-01", "PEM", 1000, ""],
                ["2027-01", "PEM Fund I", 250, ""],
                ["2027-01", "PEM", 0, ""],
            ],
            columns=[*INCOME_SOURCE_COLUMNS, "Date"],
        )
        january = month_cash_view(
            months, empty_due_items(), empty_cards(), empty_due_items(), january_sources, "2027-01"
        )
        self.assertEqual(list(january.income_lines["Source"]), ["Cura", "Chipotle", "PEM"])
        self.assertAlmostEqual(float(january.income_lines.iloc[2]["Amount"]), 1250)
        self.assertAlmostEqual(january.starting_income, 12250)
        self.assertNotIn("VWH", january.income_lines["Source"].tolist())

        zero_only = pd.DataFrame(
            [
                ["2027-01", "Cura", 4000, ""],
                ["2027-01", "Chipotle", 7000, ""],
                ["2027-01", "pem", 0, ""],
            ],
            columns=[*INCOME_SOURCE_COLUMNS, "Date"],
        )
        quiet = month_cash_view(
            months, empty_due_items(), empty_cards(), empty_due_items(), zero_only, "2027-01"
        )
        self.assertEqual(list(quiet.income_lines["Source"]), ["Cura", "Chipotle"])
        self.assertAlmostEqual(quiet.starting_income, 11000)

    def test_note_only_sources_do_not_fall_back_to_the_month_total(self) -> None:
        import pandas as pd

        months = _one_month(income_excl_lbsf=11000)
        sources = pd.DataFrame(
            [["2026-12", "LBSF Principal (LTCG)", 5000]],
            columns=list(INCOME_SOURCE_COLUMNS),
        )
        cash = month_cash_view(months, empty_due_items(), empty_cards(), empty_due_items(), sources, "2026-12")
        self.assertFalse(cash.used_income_fallback)
        self.assertEqual(list(cash.income_lines["Source"]), ["Cura"])
        self.assertAlmostEqual(cash.starting_income, 5000)
        self.assertNotAlmostEqual(cash.starting_income, 11000)
        self.assertEqual(cash_outcome_label(cash.left), "Surplus")

    def test_fixed_bills_replace_the_lumps_for_that_month_only(self) -> None:
        import pandas as pd

        months = pd.DataFrame(
            [
                _one_month(income_excl_lbsf=100, exp_recurring=80, exp_loc_interest=10, exp_cards_full=5).iloc[0],
                _one_month(
                    Month="2027-01",
                    income_excl_lbsf=100,
                    exp_recurring=80,
                    exp_loc_interest=10,
                    exp_cards_full=5,
                ).iloc[0],
            ]
        )
        fixed = pd.DataFrame(
            [["2026-12-09", "Sample tuition", 40, "Tuition", "Due", ""]],
            columns=list(DUE_COLUMNS),
        )
        december = month_cash_view(months, empty_due_items(), empty_cards(), fixed, empty_income_sources(), "2026-12")
        self.assertFalse(december.used_fixed_fallback)
        self.assertEqual(december.bills["Bill"].tolist(), ["Sample tuition", CARD_BILL])
        self.assertNotIn(RECURRING_BILL, december.bills["Bill"].tolist())
        self.assertNotIn(INTEREST_BILL, december.bills["Bill"].tolist())
        january = month_cash_view(months, empty_due_items(), empty_cards(), fixed, empty_income_sources(), "2027-01")
        self.assertTrue(january.used_fixed_fallback)
        self.assertIn(RECURRING_BILL, january.bills["Bill"].tolist())
        self.assertIn(INTEREST_BILL, january.bills["Bill"].tolist())

    def test_recurring_lump_is_derived_when_the_column_is_absent(self) -> None:
        months = _one_month(
            income_excl_lbsf=11000,
            exp_other=13400,
            exp_loc_interest=400,
            exp_lbsf_paydown=5000,
            exp_cards_full=0,
        )
        self.assertNotIn("exp_recurring", months.columns)
        cash = month_cash_view(months, empty_due_items(), empty_cards(), empty_due_items(), empty_income_sources(), "2026-12")
        recurring = cash.bills.loc[cash.bills["Bill"].eq(RECURRING_BILL)].iloc[0]
        self.assertAlmostEqual(float(recurring["Amount"]), 8000)
        self.assertEqual(str(recurring["Due date"])[:10], "2026-12-01")

    def test_paid_status_is_exact_and_unpaid_still_counts(self) -> None:
        import pandas as pd

        months = _one_month(income_excl_lbsf=100, exp_cards_full=0, exp_loc_interest=0)
        due = pd.DataFrame(
            [
                ["2026-12-03", "Still due", 10, "Personal", "Unpaid", ""],
                ["2026-12-02", "Done", 40, "Personal", " paid ", ""],
            ],
            columns=list(DUE_COLUMNS),
        )
        cash = month_cash_view(months, due, empty_cards(), empty_due_items(), empty_income_sources(), "2026-12")
        # Interest lump is 0 and still listed. Card lump is 0 and still listed.
        done = cash.bills.loc[cash.bills["Bill"].eq("Done")].iloc[0]
        self.assertEqual(done["Status"], "paid")
        still = cash.bills.loc[cash.bills["Bill"].eq("Still due")].iloc[0]
        self.assertAlmostEqual(float(still["Cash left"]), float(done["Cash left"]) - 10)
        self.assertAlmostEqual(cash.bills_due, 10)
        self.assertEqual(cash_outcome_label(cash.left), "Surplus")

    def test_bad_income_source_is_dropped_without_the_cell_text(self) -> None:
        text = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income_excl_lbsf="11000")]),
            _block(
                "income_sources",
                list(INCOME_SOURCE_COLUMNS),
                [
                    ["2026-12", "Chipotle", "7000"],
                    ["2026-12", "VWH", SENTINEL],
                    ["nope", "Secret source", "4"],
                ],
            ),
            _meta(),
        )
        loaded = parse_cf_plan(text)
        assert loaded.warning is not None
        self.assertIn("dropped", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)
        self.assertNotIn("Secret source", loaded.warning)
        self.assertEqual(list(loaded.income_sources["Source"]), ["Chipotle"])
        cash = month_cash_view(
            loaded.months,
            loaded.due_items,
            loaded.cards,
            loaded.fixed_bills,
            loaded.income_sources,
            "2026-12",
        )
        self.assertAlmostEqual(cash.starting_income, 7000)
        self.assertFalse(cash.used_income_fallback)

    def test_missing_optional_columns_warn_and_the_month_still_loads(self) -> None:
        text = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income_excl_lbsf="40")]),
            _block("income_sources", ["Month", "Amount"], [["2026-12", "9"]]),
            _block("fixed_bills", ["Date", "Amount"], [["2026-12-01", "3"]]),
            _meta(),
        )
        loaded = parse_cf_plan(text)
        assert loaded.warning is not None
        self.assertIn("income sources", loaded.warning)
        self.assertIn("fixed bills", loaded.warning)
        self.assertNotIn("9", loaded.warning)
        self.assertEqual(len(loaded.months), 1)
        self.assertTrue(loaded.income_sources.empty)
        self.assertTrue(loaded.fixed_bills.empty)
        cash = month_cash_view(
            loaded.months,
            loaded.due_items,
            loaded.cards,
            loaded.fixed_bills,
            loaded.income_sources,
            "2026-12",
        )
        self.assertTrue(cash.used_income_fallback)
        self.assertAlmostEqual(cash.starting_income, 40)

    def test_default_month_follows_phoenix_today_then_plan_start(self) -> None:
        loaded = _sample()
        self.assertEqual(default_cash_month(loaded.months, date(2026, 12, 15), "2026-12"), "2026-12")
        self.assertEqual(default_cash_month(loaded.months, date(2024, 1, 1), "2026-12"), "2026-12")
        self.assertEqual(default_cash_month(loaded.months, date(2029, 6, 1), "2026-12"), "2026-12")
        self.assertEqual(default_cash_month(loaded.months, date(2029, 6, 1), ""), "2026-12")
        self.assertEqual(default_cash_month(loaded.months.iloc[0:0], date(2026, 12, 15), "2026-12"), "")

    def test_other_month_picker_shows_that_month(self) -> None:
        from streamlit.testing.v1 import AppTest

        script = """
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch
import streamlit as st
os.environ.pop("FINANCE_CF_PLAN_CSV", None)
os.environ.pop("FINANCE_CF_PLAN_CSV_GZ", None)
os.environ.pop("CF_SAMPLE_TODAY", None)
st.session_state["cf_cash_month"] = "2027-01"
import kirbancials.cf_plan as cf
cf.RENDER_CF_CSV = Path("/tmp/cf-no-secret-84f8.csv")
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 12, 15)):
    cf.render_cf_planning()
"""
        app = AppTest.from_string(script, default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(app.selectbox[0].value, "2027-01")
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn("Showing Jan 2027.", captions)
        self.assertNotIn("Showing Dec 2026, this month.", captions)
        bills = _frame_with(app, "Cash left")
        self.assertIn("Sample moving cost", bills["Bill"].tolist())
        self.assertNotIn("Garden wedding payment (sample)", bills["Bill"].tolist())
        self.assertEqual(_metric(app, "Shortfall").value, format_signed_money(-4350))
        self.assertEqual(_frame_with(app, "Source")["Source"].tolist(), ["Cura", "Chipotle"])
        self.assertEqual([node.value for node in app.subheader][0], "This month")


    def test_checking_due_items_are_not_added_again_as_a_lump(self) -> None:
        import pandas as pd

        months = _one_month(
            income_excl_lbsf=11000,
            exp_recurring=8000,
            exp_checking_unobserved=300,
            exp_loc_interest=400,
            exp_cards_full=0,
        )
        due = pd.DataFrame(
            [
                ["2026-12-03", "Sample HOA", 200, "Fixed expenses (9554)", "Due", ""],
                ["2026-12-08", "Sample utilities", 100, "Fixed expenses (9554)", "Due", ""],
                ["2026-12-04", "Sample water bill", 50, "Fixed expenses (9554)", "Paid", ""],
                ["2026-12-15", "Garden wedding payment (sample)", 2000, "Personal", "Due", ""],
                ["2026-12-20", "Sample insurance renewal", 500, "Insurance", "Due", ""],
                ["2026-12-21", "Sample professional fee", 40, "Professional", "Due", ""],
                ["2026-12-22", "Sample donation", 10, "Donation", "Due", ""],
                ["2026-12-23", "Sample education", 15, "Education", "Due", ""],
                ["2026-12-24", "Sample furniture", 20, "Furniture", "Due", ""],
                ["2026-12-26", "Sample property tax", 30, "Property tax", "Due", ""],
            ],
            columns=list(DUE_COLUMNS),
        )
        cash = month_cash_view(months, due, empty_cards(), empty_due_items(), empty_income_sources(), "2026-12")
        names = cash.bills["Bill"].tolist()
        self.assertNotIn(CHECKING_BILL, names)
        self.assertEqual(names.count("Sample HOA"), 1)
        self.assertEqual(names.count("Sample utilities"), 1)
        self.assertEqual(str(cash.bills.loc[cash.bills["Bill"].eq("Sample HOA"), "Due date"].iloc[0])[:10], "2026-12-03")
        self.assertIn(RECURRING_BILL, names)
        self.assertEqual(
            cash.bills.loc[cash.bills["Bill"].eq(RECURRING_BILL), "Notes"].iloc[0],
            "No due date on file.",
        )
        self.assertIn(INTEREST_BILL, names)
        for bill in (
            "Garden wedding payment (sample)",
            "Sample insurance renewal",
            "Sample professional fee",
            "Sample donation",
            "Sample education",
            "Sample furniture",
            "Sample property tax",
            "Sample water bill",
        ):
            self.assertEqual(names.count(bill), 1)
        water = cash.bills.loc[cash.bills["Bill"].eq("Sample water bill")].iloc[0]
        self.assertEqual(water["Status"], "Paid")
        # 8000 recurring + 400 interest + 200 + 100 + 2000 + 500 + 40 + 10 + 15 + 20 + 30.
        # The paid $50 and the $300 checking total are not added again.
        self.assertAlmostEqual(cash.bills_due, 11315)
        self.assertAlmostEqual(float(cash.bills.loc[cash.bills["Bill"].eq(RECURRING_BILL), "Amount"].iloc[0]), 8000)

    def test_past_due_card_stays_on_the_selected_month(self) -> None:
        import pandas as pd

        months = _one_month(income_excl_lbsf=5000, exp_cards_full=2000, exp_loc_interest=0)
        cards = pd.DataFrame(
            [
                ["Sample card ending 4444", "2026-11-06", 800, 40, 800, 40, "Statement", "Statement", ""],
                ["Sample card ending 1111", "2026-12-18", 200, 20, 200, 20, "Statement", "Statement", ""],
            ],
            columns=list(CARD_COLUMNS),
        )
        december = month_cash_view(
            months,
            empty_due_items(),
            cards,
            empty_due_items(),
            empty_income_sources(),
            "2026-12",
            today=date(2026, 12, 16),
        )
        names = december.bills["Bill"].tolist()
        self.assertEqual(names.count("Sample card ending 4444"), 1)
        self.assertEqual(names.count("Sample card ending 1111"), 1)
        self.assertNotIn(CARD_BILL, names)
        past = december.bills.loc[december.bills["Bill"].eq("Sample card ending 4444")].iloc[0]
        self.assertEqual(str(past["Due date"])[:10], "2026-11-06")
        self.assertAlmostEqual(float(past["Amount"]), 800)
        self.assertIn("Past due.", past["Notes"])
        self.assertLess(
            december.bills.index[december.bills["Bill"].eq("Sample card ending 4444")][0],
            december.bills.index[december.bills["Bill"].eq("Sample card ending 1111")][0],
        )
        only_past = cards.iloc[0:1].reset_index(drop=True)
        later = month_cash_view(
            months,
            empty_due_items(),
            only_past,
            empty_due_items(),
            empty_income_sources(),
            "2026-12",
            today=date(2026, 12, 16),
        )
        january = month_cash_view(
            months,
            empty_due_items(),
            cards,
            empty_due_items(),
            empty_income_sources(),
            "2027-01",
            today=date(2026, 12, 16),
        )
        self.assertNotIn("Sample card ending 4444", january.bills["Bill"].tolist())
        self.assertIn("Sample card ending 4444", later.bills["Bill"].tolist())
        self.assertIn(CARD_BILL, later.bills["Bill"].tolist())
        november = month_cash_view(months, empty_due_items(), cards, empty_due_items(), empty_income_sources(), "2026-11")
        self.assertEqual(november.bills["Bill"].tolist().count("Sample card ending 4444"), 1)
        self.assertNotIn("Past due.", november.bills.loc[november.bills["Bill"].eq("Sample card ending 4444"), "Notes"].iloc[0])
        self.assertNotIn("Sample card ending 1111", november.bills["Bill"].tolist())


class ClockTests(unittest.TestCase):
    def test_sample_today_is_ignored_unless_the_sample_file_is_the_source(self) -> None:
        pinned = date(2026, 5, 5)
        with patch("kirbancials.clock.phoenix_today", return_value=pinned):
            self.assertEqual(page_today(False, {CF_SAMPLE_TODAY: "2026-12-01"}), pinned)
            self.assertEqual(page_today(True, {CF_SAMPLE_TODAY: "2026-12-01"}), date(2026, 12, 1))
            self.assertEqual(page_today(True, {CF_SAMPLE_TODAY: "not-a-date"}), pinned)

    def test_render_code_calls_phoenix_today(self) -> None:
        text = (ROOT / "kirbancials" / "cf_plan.py").read_text(encoding="utf-8")
        self.assertIn("clock.phoenix_today()", text)
        self.assertNotIn("date.today()", text)
        self.assertNotIn("datetime.now(", text)


class RenderTests(unittest.TestCase):
    def test_sample_page_shows_the_banner_and_the_plan(self) -> None:
        from streamlit.testing.v1 import AppTest

        loaded = _sample()
        window = window_months(loaded.months, loaded.meta["plan_start"], 12)
        summary = summarize_window(window, include_lbsf=True, pay_in_full=True)
        script = """
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch
os.environ.pop("FINANCE_CF_PLAN_CSV", None)
os.environ.pop("FINANCE_CF_PLAN_CSV_GZ", None)
os.environ.pop("CF_SAMPLE_TODAY", None)
import kirbancials.cf_plan as cf
cf.RENDER_CF_CSV = Path("/tmp/cf-no-secret-84f8.csv")
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 12, 15)):
    cf.render_cf_planning()
"""
        app = AppTest.from_string(script, default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        self.assertIn(SAMPLE_BANNER, [node.value for node in app.warning])
        self.assertEqual(
            [metric.label for metric in app.metric],
            [
                "Starting income",
                "Bills still due",
                "Shortfall",
                "Net",
                "Short months",
                "Peak balance-sheet drain",
            ],
        )
        self.assertEqual(_metric(app, "Starting income").value, format_money(12000))
        self.assertEqual(_metric(app, "Bills still due").value, format_money(13400))
        self.assertEqual(_metric(app, "Shortfall").value, format_signed_money(-1400))
        self.assertEqual(_metric(app, "Net").value, format_signed_money(summary.net))
        self.assertEqual(_metric(app, "Net").delta, f"Net excl. LBSF: {format_money(summary.net_excl_lbsf)}")
        self.assertEqual(_metric(app, "Short months").value, str(summary.short_months))
        self.assertEqual(_metric(app, "Peak balance-sheet drain").value, format_money(summary.peak_drain))
        self.assertEqual(app.selectbox[0].label, "Month")
        self.assertEqual(app.selectbox[0].value, "2026-12")
        income = _frame_with(app, "Source")
        self.assertEqual(income["Source"].tolist(), ["Cura", "Chipotle"])
        self.assertAlmostEqual(float(income.iloc[0]["Amount"]), 5000)
        self.assertAlmostEqual(float(income.iloc[1]["Amount"]), 7000)
        bills = _frame_with(app, "Cash left")
        self.assertIn("Line of credit principal paydown", bills["Bill"].tolist())
        self.assertIn("Garden wedding payment (sample)", bills["Bill"].tolist())
        self.assertEqual(bills.loc[bills["Bill"].eq("Sample water bill"), "Status"].iloc[0], "Paid")
        shown = _frame_with(app, "Expected income")
        self.assertEqual(len(shown), 12)
        self.assertEqual(shown.iloc[0]["Month"], "2026-12 · this month")
        self.assertEqual(
            list(shown.columns),
            [
                "Month",
                "Expected income",
                "Recurring / other",
                "One-off",
                "Card payment",
                "Net",
                "Cumulative",
            ],
        )
        self.assertEqual(
            [node.value for node in app.subheader],
            ["This month", "Monthly plan", "Running total", "Cards due", "Other Expenses Due", "Plan vs actual"],
        )
        cards = _frame_with(app, "Card")
        self.assertEqual(cards.iloc[0]["Card"], "Sample card ending 1111")
        self.assertIn(NOT_ON_FILE, cards["Statement"].tolist())
        self.assertEqual(cards.iloc[-1]["Card"], "Total")
        descriptions = _frame_with(app, "Description")["Description"].tolist()
        self.assertIn("Garden wedding payment (sample)", descriptions)
        self.assertIn("Sample club dues", descriptions)
        self.assertIn("2026-11", _frame_with(app, "Actual income")["Month"].tolist())
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn(DUE_NOTE, captions)
        self.assertIn(THIS_MONTH_CAPTION, captions)
        self.assertIn(CARD_STATEMENT_CAPTION, captions)
        self.assertIn(PLAN_BELOW_CAPTION, captions)
        self.assertIn("Showing Dec 2026, this month.", captions)
        self.assertIn("Usual income", captions)
        self.assertIn("Bills due", captions)
        spoken = "\n".join(
            [captions, *[node.value for node in app.subheader], *[metric.label for metric in app.metric]]
        ).casefold()
        self.assertNotIn("priority", spoken)
        self.assertNotIn("recommend", spoken)
        self.assertIn("Harbor Note", captions)
        self.assertIn("Oak Street lease", captions)
        self.assertIn("earmarked", captions.casefold())
        self.assertIn("line of credit", captions.casefold())
        self.assertIn("Checking-paid bills", captions)
        self.assertIn("not added on top", captions.casefold())
        self.assertNotIn(ACTUALS_EMPTY, captions)
        self.assertNotIn("123 ", captions)

    def test_plain_text_has_no_sample_banner_and_empty_actuals_say_so(self) -> None:
        from streamlit.testing.v1 import AppTest

        text = _plan(
            _block("months", list(REQUIRED_MONTH_COLUMNS), [_month_row(income="10", net_full="10", cumulative_full="10")]),
            _block("actuals", ["Month", "Income", "Expenses", "Net", "PlanIncome", "PlanExpenses", "PlanNet", "FrozenOn", "Scenario"], []),
            _meta([["plan_start", "2026-12"], ["as_of", "2026-12-01"], ["timezone", "America/Phoenix"]]),
        )
        script = f"""
import os
from datetime import date
from unittest.mock import patch
os.environ[{CF_ENV!r}] = {text!r}
os.environ.pop({CF_ENV_GZ!r}, None)
os.environ.pop({CF_SAMPLE_TODAY!r}, None)
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 12, 15)):
    from kirbancials.cf_plan import render_cf_planning
    render_cf_planning()
"""
        app = AppTest.from_string(script, default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        self.assertNotIn(SAMPLE_BANNER, [node.value for node in app.warning])
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn(ACTUALS_EMPTY, captions)
        self.assertIn("environment variable FINANCE_CF_PLAN_CSV", captions)

    def test_lbsf_off_hides_the_gray_net(self) -> None:
        from streamlit.testing.v1 import AppTest

        loaded = _sample()
        window = window_months(loaded.months, loaded.meta["plan_start"], 12)
        summary = summarize_window(window, include_lbsf=False, pay_in_full=True)
        script = """
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch
import streamlit as st
os.environ.pop("FINANCE_CF_PLAN_CSV", None)
os.environ.pop("FINANCE_CF_PLAN_CSV_GZ", None)
os.environ.pop("CF_SAMPLE_TODAY", None)
st.session_state["cf_include_lbsf"] = False
import kirbancials.cf_plan as cf
cf.RENDER_CF_CSV = Path("/tmp/cf-no-secret-84f8.csv")
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 12, 15)):
    cf.render_cf_planning()
"""
        app = AppTest.from_string(script, default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(_metric(app, "Net").value, format_signed_money(summary.net))
        self.assertFalse(_metric(app, "Net").delta)
        self.assertEqual(_metric(app, "Starting income").value, format_money(12000))
        self.assertEqual(_metric(app, "Shortfall").value, format_signed_money(-1400))
        captions = "\n".join(node.value for node in app.caption)
        self.assertNotIn("Net excl. LBSF", captions)
        self.assertIn("left out", captions)

    def test_minimum_pay_shows_deferred_card_cash(self) -> None:
        from streamlit.testing.v1 import AppTest

        script = f"""
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch
import streamlit as st
os.environ.pop("FINANCE_CF_PLAN_CSV", None)
os.environ.pop("FINANCE_CF_PLAN_CSV_GZ", None)
os.environ.pop("CF_SAMPLE_TODAY", None)
st.session_state["cf_scenario"] = {MIN_LABEL!r}
import kirbancials.cf_plan as cf
cf.RENDER_CF_CSV = Path("/tmp/cf-no-secret-84f8.csv")
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 12, 15)):
    cf.render_cf_planning()
"""
        app = AppTest.from_string(script, default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        labels = [metric.label for metric in app.metric]
        self.assertEqual(
            labels,
            [
                "Starting income",
                "Bills still due",
                "Shortfall",
                "Net",
                "Short months",
                "Peak balance-sheet drain",
                "Card statement deferred",
            ],
        )
        self.assertEqual(_metric(app, "Card statement deferred").value, format_money(2850))
        self.assertEqual(_metric(app, "Shortfall").value, format_signed_money(-1400))
        plan = _frame_with(app, "Expected income")
        self.assertAlmostEqual(float(plan.iloc[0]["Card payment"]), 150)
        self.assertAlmostEqual(float(plan.iloc[1]["Card payment"]), 2000)
        bills = _frame_with(app, "Cash left")
        card_amounts = bills.loc[bills["Bill"].eq("Sample card ending 1111"), "Amount"]
        self.assertAlmostEqual(float(card_amounts.iloc[0]), 2000)
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn(DEFERRED_CAPTION, captions)
        self.assertIn("still owed", captions.casefold())
        self.assertIn("not saved", captions.casefold())

    def test_twenty_four_months_shows_every_sample_row(self) -> None:
        from streamlit.testing.v1 import AppTest

        script = f"""
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch
import streamlit as st
os.environ.pop("FINANCE_CF_PLAN_CSV", None)
os.environ.pop("FINANCE_CF_PLAN_CSV_GZ", None)
os.environ.pop("CF_SAMPLE_TODAY", None)
st.session_state["cf_horizon"] = {HORIZON_24!r}
import kirbancials.cf_plan as cf
cf.RENDER_CF_CSV = Path("/tmp/cf-no-secret-84f8.csv")
with patch("kirbancials.clock.phoenix_today", return_value=date(2024, 1, 1)):
    cf.render_cf_planning()
"""
        app = AppTest.from_string(script, default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        frame = _frame_with(app, "Expected income")
        self.assertEqual(len(frame), 24)
        self.assertEqual(frame.iloc[0]["Month"], "2026-12")
        self.assertEqual(frame.iloc[-1]["Month"], "2028-11")

    def test_nothing_configured_shows_only_the_note(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import cf_plan as cf_mod

        sample, secret = cf_mod.SAMPLE_CF, cf_mod.RENDER_CF_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_CF_PLAN_CSV", None)
os.environ.pop("FINANCE_CF_PLAN_CSV_GZ", None)
os.environ.pop("CF_SAMPLE_TODAY", None)
import kirbancials.cf_plan as cf
cf.SAMPLE_CF = Path("/tmp/cf-no-sample-84f8.csv")
cf.RENDER_CF_CSV = Path("/tmp/cf-no-secret-84f8.csv")
cf.render_cf_planning()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
        finally:
            cf_mod.SAMPLE_CF = sample
            cf_mod.RENDER_CF_CSV = secret
        self.assertEqual(list(app.exception), [])
        self.assertEqual([node.value for node in app.info], [NO_CF])
        self.assertEqual(list(app.metric), [])
        self.assertEqual(list(app.dataframe), [])
        self.assertNotIn(SAMPLE_BANNER, [node.value for node in app.warning])


class NavigationTests(unittest.TestCase):
    def test_cf_planning_follows_bills_and_login_covers_it(self) -> None:
        text = (ROOT / "app.py").read_text(encoding="utf-8")
        pages = [line for line in text.splitlines() if "st.Page(" in line]
        self.assertIn("bills.py", pages[4])
        self.assertIn("cf_planning.py", pages[5])
        self.assertIn('title="CF Planning"', pages[5])
        self.assertIn('url_path="cf-planning"', pages[5])
        self.assertNotIn("default=True", pages[5])
        self.assertIn("cf2.py", pages[6])
        self.assertIn("recurring.py", pages[7])
        self.assertIn("vwh_pl.py", pages[8])
        sidebar = text.split("with st.sidebar:", 1)[1]
        links = [line for line in sidebar.splitlines() if "st.page_link" in line]
        self.assertIn("bills.py", links[4])
        self.assertIn("cf_planning.py", links[5])
        self.assertIn('label="CF Planning"', links[5])
        self.assertIn("cf2.py", links[6])
        self.assertIn("recurring.py", links[7])
        self.assertIn("vwh_pl.py", links[8])
        self.assertLess(text.index("require_login()"), text.index("navigation.run()"))
        view = (ROOT / "views" / "cf_planning.py").read_text(encoding="utf-8")
        self.assertIn('render_page_title("CF Planning")', view)
        self.assertIn("render_cf_planning", view)
        self.assertNotIn("require_login", view)
        self.assertNotIn("APP_PASSWORD", view)
        self.assertNotIn("<style>", view)
        self.assertEqual(CF_PAGE, "views/cf_planning.py")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("FINANCE_CF_PLAN_CSV_GZ", readme)
        self.assertIn("FINANCE_CF_PLAN_CSV", readme)
        self.assertIn("CF_PLAN_TABLE,", readme)
        self.assertIn("Do not commit the live file", readme)


class LabelTests(unittest.TestCase):
    def test_scenario_labels_match_the_page(self) -> None:
        self.assertEqual(FULL_LABEL, "Pay card statements in full")
        self.assertEqual(MIN_LABEL, "Pay card minimums only")
