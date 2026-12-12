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
    CARD_COLUMNS,
    CF_ENV,
    CF_ENV_GZ,
    CF_PAGE,
    CF_SAMPLE_TODAY,
    DEFERRED_CAPTION,
    DUE_COLUMNS,
    DUE_NOTE,
    FULL_LABEL,
    HORIZON_24,
    MIN_LABEL,
    NO_CF,
    NOT_ON_FILE,
    REQUIRED_MONTH_COLUMNS,
    SAMPLE_BANNER,
    SAMPLE_CF,
    WITH_NOTE,
    WITHOUT_NOTE,
    actuals_view,
    cards_view,
    cumulative_chart,
    due_items_view,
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
        self.assertEqual([metric.label for metric in app.metric], ["Net", "Short months", "Peak balance-sheet drain"])
        self.assertEqual(app.metric[0].value, format_signed_money(summary.net))
        self.assertEqual(app.metric[0].delta, f"Net excl. LBSF: {format_money(summary.net_excl_lbsf)}")
        self.assertEqual(app.metric[1].value, str(summary.short_months))
        self.assertEqual(app.metric[2].value, format_money(summary.peak_drain))
        shown = app.dataframe[0].value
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
            ["Monthly plan", "Running total", "Cards due", "Other Expenses Due", "Plan vs actual"],
        )
        cards = app.dataframe[1].value
        self.assertEqual(cards.iloc[0]["Card"], "Sample card ending 1111")
        self.assertIn(NOT_ON_FILE, cards["Statement"].tolist())
        self.assertEqual(cards.iloc[-1]["Card"], "Total")
        descriptions = app.dataframe[2].value["Description"].tolist()
        self.assertIn("Garden wedding payment (sample)", descriptions)
        self.assertIn("Sample club dues", descriptions)
        self.assertIn("2026-11", app.dataframe[3].value["Month"].tolist())
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn(DUE_NOTE, captions)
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
        self.assertEqual(app.metric[0].value, format_signed_money(summary.net))
        self.assertFalse(app.metric[0].delta)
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
            ["Net", "Short months", "Peak balance-sheet drain", "Card statement deferred"],
        )
        self.assertEqual(app.metric[3].value, format_money(2850))
        self.assertAlmostEqual(float(app.dataframe[0].value.iloc[0]["Card payment"]), 150)
        self.assertAlmostEqual(float(app.dataframe[0].value.iloc[1]["Card payment"]), 2000)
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
        frame = app.dataframe[0].value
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
