"""JD page. Fixtures are fake sample rows, not an account export."""

from __future__ import annotations

import base64
import csv
import gzip
import io
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from kirbancials.jd import (
    AIRLINES_LABEL,
    CITI_CARD,
    COL_AMOUNT,
    COL_CARD,
    COL_CATEGORY,
    COL_DATE,
    COL_DESCRIPTION,
    COL_ID,
    COL_KIND,
    COL_MERCHANT,
    COL_PENDING,
    COL_SOURCE,
    DEFAULT_KIND_FILTER,
    JD_COLUMNS,
    JD_ENV,
    JD_ENV_GZ,
    JD_PAGE,
    JD_SAMPLE_TODAY,
    KIND_ATM,
    KIND_CHARGE,
    KIND_CREDIT,
    KIND_PAYMENT,
    NO_ACTIVITY,
    NO_CITI_AIRLINES,
    NO_JD,
    OTHER_LABEL,
    SAMPLE_BANNER,
    SAMPLE_JD,
    SUBROW_PREFIX,
    UNCATEGORIZED,
    apply_filters,
    atm_rows,
    card_month_comparison,
    card_table,
    citi_airline_charges,
    data_window,
    filter_period,
    is_airline,
    is_subrow,
    page_today,
    parse_jd_cards,
    prior_period_net,
    resolve_jd_cards,
    spend_by_card,
    spend_by_category,
    spend_totals,
    top_merchants,
)
from kirbancials.periods import resolve_period

ROOT = Path(__file__).resolve().parents[1]
MISSING = Path("/tmp/jd-missing-file-84f8.csv")
SENTINEL = "ZZ-NOT-A-HEADER"
AIRLINES_ROW = SUBROW_PREFIX + AIRLINES_LABEL
OTHER_ROW = SUBROW_PREFIX + OTHER_LABEL


def _csv(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=JD_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _row(**overrides: str) -> dict[str, str]:
    base = {
        "Transaction ID": "jd-1",
        "Date": "2026-11-02",
        "Card": "Sample Card A ending 1111",
        "Kind": "Charge",
        "Merchant": "Sample Grocery",
        "Description": "weekly basket",
        "Amount": "10.00",
        "Pending": "false",
        "Category": "Groceries",
        "Source": "card feed",
    }
    base.update(overrides)
    return base


def _load(rows: list[dict[str, str]]) -> pd.DataFrame:
    frame, warning = parse_jd_cards(_csv(rows))
    assert warning is None, warning
    return frame


def _gz(text: str) -> str:
    return base64.b64encode(gzip.compress(text.encode("utf-8"))).decode("ascii")


class ParseTests(unittest.TestCase):
    def test_header_order(self) -> None:
        self.assertEqual(
            JD_COLUMNS,
            [
                "Transaction ID",
                "Date",
                "Card",
                "Kind",
                "Merchant",
                "Description",
                "Amount",
                "Pending",
                "Category",
                "Source",
            ],
        )

    def test_missing_column_names_the_header_and_not_the_cell(self) -> None:
        columns = [column for column in JD_COLUMNS if column != "Category"]
        row = _row(**{"Merchant": SENTINEL})
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerow(row)
        with self.assertRaises(Exception) as caught:
            parse_jd_cards(buffer.getvalue())
        message = str(caught.exception)
        self.assertIn("Category", message)
        self.assertNotIn(SENTINEL, message)

    def test_unparseable_amount_is_counted_and_not_quoted(self) -> None:
        rows = [
            _row(**{"Transaction ID": "ok", "Amount": "12.50"}),
            _row(**{"Transaction ID": "bad-1", "Amount": "nope", "Merchant": SENTINEL}),
            _row(**{"Transaction ID": "bad-2", "Amount": "abc", "Description": SENTINEL}),
        ]
        frame, warning = parse_jd_cards(_csv(rows))
        self.assertEqual(len(frame), 1)
        self.assertAlmostEqual(float(frame.iloc[0][COL_AMOUNT]), 12.50)
        self.assertIsNotNone(warning)
        assert warning is not None
        self.assertIn("2 rows were dropped because Amount could not be read", warning)
        self.assertNotIn(SENTINEL, warning)
        self.assertNotIn("nope", warning)

    def test_kind_is_normalized_for_case_and_whitespace(self) -> None:
        rows = [
            _row(**{"Transaction ID": "c", "Kind": "  charge "}),
            _row(**{"Transaction ID": "r", "Kind": "CREDIT", "Amount": "-3"}),
            _row(**{"Transaction ID": "p", "Kind": " payment ", "Amount": "-8"}),
            _row(**{"Transaction ID": "a", "Kind": " atm ", "Amount": "20"}),
        ]
        frame = _load(rows)
        self.assertEqual(set(frame[COL_KIND]), {"Charge", "Credit", "Payment", "ATM"})

    def test_unknown_kind_is_counted_without_the_cell_text(self) -> None:
        rows = [_row(**{"Transaction ID": "bad", "Kind": SENTINEL, "Merchant": "Sample Grocery"})]
        frame, warning = parse_jd_cards(_csv(rows))
        self.assertTrue(frame.empty)
        self.assertIsNotNone(warning)
        assert warning is not None
        self.assertIn("Kind was not recognized", warning)
        self.assertNotIn(SENTINEL, warning)

    def test_pending_parsing(self) -> None:
        flags = ["true", "TRUE", "yes", "1", "pending", "false", "", "no", "0"]
        rows = [
            _row(**{"Transaction ID": f"p-{index}", "Pending": flag, "Amount": str(index + 1)})
            for index, flag in enumerate(flags)
        ]
        frame = _load(rows).sort_values(COL_ID)
        pending = dict(zip(frame[COL_ID], frame[COL_PENDING]))
        for index, flag in enumerate(flags[:5]):
            self.assertTrue(bool(pending[f"p-{index}"]), flag)
        for index in range(5, len(flags)):
            self.assertFalse(bool(pending[f"p-{index}"]), flags[index])

    def test_exact_duplicate_ids_keep_the_posted_row(self) -> None:
        rows = [
            _row(**{"Transaction ID": "same", "Amount": "5", "Pending": "true", "Date": "2026-11-03"}),
            _row(**{"Transaction ID": "same", "Amount": "9", "Pending": "false", "Date": "2026-11-02"}),
            _row(**{"Transaction ID": "other", "Amount": "4"}),
        ]
        frame = _load(rows)
        same = frame.loc[frame[COL_ID].eq("same")]
        self.assertEqual(len(same), 1)
        self.assertAlmostEqual(float(same.iloc[0][COL_AMOUNT]), 9)
        self.assertFalse(bool(same.iloc[0][COL_PENDING]))
        self.assertEqual(len(frame), 2)

    def test_true_repeats_without_ids_are_preserved(self) -> None:
        rows = [
            _row(**{"Transaction ID": "", "Amount": "6", "Description": "weekly basket"}),
            _row(**{"Transaction ID": "", "Amount": "6", "Description": "weekly basket"}),
            _row(**{"Transaction ID": "", "Amount": "6", "Description": "second trip"}),
        ]
        frame = _load(rows)
        self.assertEqual(len(frame), 3)
        self.assertEqual(int((frame[COL_DESCRIPTION].eq("weekly basket")).sum()), 2)


class ResolveTests(unittest.TestCase):
    def test_gzip_beats_plain_and_round_trips(self) -> None:
        plain = _csv([_row(**{"Merchant": "From Plain", "Amount": "1"})])
        gzipped = _csv([_row(**{"Merchant": "From Gzip", "Amount": "4"})])
        loaded = resolve_jd_cards(
            {JD_ENV: plain, JD_ENV_GZ: _gz(gzipped)},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertFalse(loaded.is_sample)
        self.assertIn(JD_ENV_GZ, loaded.source_label)
        self.assertEqual(loaded.rows.iloc[0][COL_MERCHANT], "From Gzip")
        self.assertAlmostEqual(float(loaded.rows.iloc[0][COL_AMOUNT]), 4)

    def test_plain_beats_secret_file_and_secret_beats_sample(self) -> None:
        plain = _csv([_row(**{"Merchant": "From Plain"})])
        secret = _csv([_row(**{"Merchant": "From Secret"})])
        sample = _csv([_row(**{"Merchant": "From Sample"})])
        with tempfile.TemporaryDirectory() as folder:
            secret_path = Path(folder) / "jd_cards.csv"
            sample_path = Path(folder) / "sample.csv"
            secret_path.write_text(secret, encoding="utf-8")
            sample_path.write_text(sample, encoding="utf-8")
            from_plain = resolve_jd_cards(
                {JD_ENV: plain},
                secret_path=secret_path,
                sample_file=sample_path,
            )
            self.assertEqual(from_plain.rows.iloc[0][COL_MERCHANT], "From Plain")
            self.assertFalse(from_plain.is_sample)
            from_secret = resolve_jd_cards({}, secret_path=secret_path, sample_file=sample_path)
            self.assertEqual(from_secret.rows.iloc[0][COL_MERCHANT], "From Secret")
            self.assertFalse(from_secret.is_sample)
            self.assertIn("jd_cards.csv", from_secret.source_label)
            from_sample = resolve_jd_cards({}, secret_path=MISSING, sample_file=sample_path)
            self.assertEqual(from_sample.rows.iloc[0][COL_MERCHANT], "From Sample")
            self.assertTrue(from_sample.is_sample)
            self.assertEqual(from_sample.source_label, "bundled sample data")

    def test_bad_gzip_warns_and_does_not_crash(self) -> None:
        loaded = resolve_jd_cards(
            {JD_ENV_GZ: base64.b64encode(b"this is not gzip").decode("ascii"), JD_ENV: _csv([_row()])},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertTrue(loaded.rows.empty)
        self.assertIsNotNone(loaded.warning)
        assert loaded.warning is not None
        self.assertIn("could not be decoded", loaded.warning)
        self.assertNotIn("Sample Grocery", loaded.warning)

    def test_blank_gzip_falls_through_to_plain_text(self) -> None:
        loaded = resolve_jd_cards(
            {JD_ENV_GZ: "   ", JD_ENV: _csv([_row(**{"Amount": "7"})])},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertAlmostEqual(float(loaded.rows.iloc[0][COL_AMOUNT]), 7)

    def test_empty_env_with_no_files_is_the_not_configured_note(self) -> None:
        loaded = resolve_jd_cards({}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.rows.empty)
        self.assertEqual(loaded.source_label, "none")
        self.assertFalse(loaded.is_sample)
        self.assertEqual(loaded.warning, NO_JD)

    def test_bundled_sample_file_is_fake_and_dated(self) -> None:
        loaded = resolve_jd_cards({}, secret_path=MISSING, sample_file=SAMPLE_JD)
        self.assertIsNone(loaded.warning)
        self.assertTrue(loaded.is_sample)
        self.assertGreaterEqual(len(loaded.rows), 60)
        self.assertEqual(set(loaded.rows[COL_CARD]), {
            "Sample Card A ending 1111",
            "Sample Card B ending 2222",
            "Sample Store Card ending 3333",
            "Sample Cash ATM",
            CITI_CARD,
        })
        self.assertTrue(set(loaded.rows[COL_KIND]) >= {"Charge", "Credit", "Payment", "ATM"})
        self.assertTrue(bool(loaded.rows[COL_PENDING].any()))
        self.assertTrue((loaded.rows[COL_CATEGORY].eq("")).any())
        start, end = data_window(loaded.rows)
        self.assertEqual(start, date(2026, 9, 6))
        self.assertEqual(end, date(2026, 11, 20))
        self.assertIn(CITI_CARD, set(loaded.rows[COL_CARD]))


class SpendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = _load(
            [
                _row(**{"Transaction ID": "a1", "Card": "Sample Card A ending 1111", "Kind": "Charge", "Amount": "40", "Merchant": "Sample Grocery", "Category": "Groceries"}),
                _row(**{"Transaction ID": "a2", "Card": "Sample Card A ending 1111", "Kind": "Credit", "Amount": "-10", "Merchant": "sample grocery", "Category": "Groceries"}),
                _row(**{"Transaction ID": "a3", "Card": "Sample Card A ending 1111", "Kind": "Payment", "Amount": "-100", "Merchant": "Sample Payment", "Category": "Payment"}),
                _row(**{"Transaction ID": "b1", "Card": "Sample Card B ending 2222", "Kind": "Charge", "Amount": "5", "Merchant": "Sample Boutique", "Category": "Family Shopping:Amazon", "Date": "2026-11-04"}),
                _row(**{"Transaction ID": "b2", "Card": "Sample Card B ending 2222", "Kind": "Charge", "Amount": "5", "Merchant": "Sample Alpha", "Category": "Shopping", "Date": "2026-11-04"}),
                _row(**{"Transaction ID": "atm", "Card": "Sample Cash ATM", "Kind": "ATM", "Amount": "25", "Merchant": "Sample Cash ATM", "Category": "Cash", "Date": "2026-11-03"}),
                _row(**{"Transaction ID": "blank", "Card": "Sample Card B ending 2222", "Kind": "Charge", "Amount": "8", "Merchant": "Sample Market", "Category": "", "Date": "2026-11-05"}),
                _row(**{"Transaction ID": "old", "Card": "Sample Card A ending 1111", "Kind": "Charge", "Amount": "7", "Merchant": "Sample Boutique", "Category": "Shopping", "Date": "2026-10-15"}),
            ]
        )

    def test_net_spend_excludes_payments_and_adds_credits_and_atm(self) -> None:
        period = resolve_period("this-month", date(2026, 11, 12))
        window = filter_period(self.rows, period)
        totals = spend_totals(window)
        self.assertAlmostEqual(totals.charges, 40 + 5 + 5 + 8)
        self.assertAlmostEqual(totals.credits, -10)
        self.assertAlmostEqual(totals.atm, 25)
        self.assertAlmostEqual(totals.net_spend, 40 - 10 + 5 + 5 + 8 + 25)
        self.assertEqual(totals.transactions, 6)
        self.assertNotAlmostEqual(totals.net_spend, totals.net_spend - 100)

    def test_by_card_rows_sum_to_net_spend_and_sort_highest_first(self) -> None:
        period = resolve_period("this-month", date(2026, 11, 12))
        window = filter_period(self.rows, period)
        table = spend_by_card(window)
        self.assertAlmostEqual(float(table["Net spend"].sum()), spend_totals(window).net_spend)
        self.assertEqual(table.iloc[0]["Card"], "Sample Card A ending 1111")
        nets = table["Net spend"].tolist()
        self.assertEqual(nets, sorted(nets, reverse=True))
        self.assertNotIn("Sample Payment", set(table["Card"]))

    def test_category_shares_sum_to_100_and_keep_colons(self) -> None:
        period = resolve_period("this-month", date(2026, 11, 12))
        table = spend_by_category(filter_period(self.rows, period))
        self.assertAlmostEqual(float(table["Share %"].sum()), 100, places=6)
        self.assertIn("Family Shopping:Amazon", set(table["Category"]))
        self.assertIn(UNCATEGORIZED, set(table["Category"]))
        self.assertNotIn("Family Shopping", set(table["Category"]))
        nets = table["Net spend"].tolist()
        self.assertEqual(nets, sorted(nets, reverse=True))

    def test_top_merchants_group_case_insensitively_and_keep_the_first_spelling(self) -> None:
        period = resolve_period("this-month", date(2026, 11, 12))
        table = top_merchants(filter_period(self.rows, period), limit=15)
        grocery = table.loc[table["Merchant"].str.casefold().eq("sample grocery")].iloc[0]
        self.assertEqual(grocery["Merchant"], "Sample Grocery")
        self.assertEqual(int(grocery["Transactions"]), 2)
        self.assertAlmostEqual(float(grocery["Net spend"]), 30)
        self.assertNotIn("Sample Payment", set(table["Merchant"]))
        nets = table["Net spend"].tolist()
        self.assertEqual(nets, sorted(nets, reverse=True))

    def test_merchant_ties_break_on_the_name_and_the_list_stops_at_15(self) -> None:
        rows = []
        for index in range(16):
            rows.append(
                _row(
                    **{
                        "Transaction ID": f"m-{index}",
                        "Merchant": f"Merchant {index:02d}",
                        "Amount": str(16 - index),
                    }
                )
            )
        rows.append(_row(**{"Transaction ID": "tie-z", "Merchant": "Zed Shop", "Amount": "3"}))
        rows.append(_row(**{"Transaction ID": "tie-a", "Merchant": "Amy Shop", "Amount": "3"}))
        table = top_merchants(_load(rows), limit=15)
        self.assertEqual(len(table), 15)
        self.assertNotIn("Merchant 15", set(table["Merchant"]))
        tied = _load(
            [
                _row(**{"Transaction ID": "z", "Merchant": "Zed Shop", "Amount": "4"}),
                _row(**{"Transaction ID": "a", "Merchant": "Amy Shop", "Amount": "4"}),
            ]
        )
        ordered = top_merchants(tied)["Merchant"].tolist()
        self.assertEqual(ordered, ["Amy Shop", "Zed Shop"])

    def test_atm_list_is_only_atm_and_sorts_by_amount(self) -> None:
        table = atm_rows(self.rows)
        self.assertEqual(len(table), 1)
        self.assertAlmostEqual(float(table.iloc[0]["Amount"]), 25)
        more = _load(
            [
                _row(**{"Transaction ID": "c", "Kind": "Charge", "Amount": "100"}),
                _row(**{"Transaction ID": "a1", "Kind": "ATM", "Amount": "10", "Card": "Sample Cash ATM"}),
                _row(**{"Transaction ID": "a2", "Kind": "ATM", "Amount": "30", "Card": "Sample Cash ATM"}),
            ]
        )
        amounts = atm_rows(more)["Amount"].tolist()
        self.assertEqual(amounts, [30, 10])

    def test_filters_search_and_leave_payments_out_until_asked(self) -> None:
        period = resolve_period("this-month", date(2026, 11, 12))
        window = filter_period(self.rows, period)
        shown = apply_filters(window, kinds=list(DEFAULT_KIND_FILTER), query="GROCERY")
        self.assertEqual(len(shown), 2)
        self.assertTrue((shown[COL_MERCHANT].str.casefold() == "sample grocery").all())
        self.assertNotIn(KIND_PAYMENT, set(shown[COL_KIND]))
        payments = apply_filters(window, kinds=[KIND_PAYMENT])
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments.iloc[0][COL_KIND], KIND_PAYMENT)
        amounts = apply_filters(window, kinds=list(DEFAULT_KIND_FILTER))[COL_AMOUNT].tolist()
        self.assertEqual(amounts, sorted(amounts, reverse=True))


class AirlineTests(unittest.TestCase):
    def test_airline_categories_and_names(self) -> None:
        self.assertTrue(is_airline("Travel:Airlines", "Sample Grocery", ""))
        self.assertTrue(is_airline("Airlines", "Sample Grocery", ""))
        self.assertTrue(is_airline("Airfare", "Sample Grocery", "ticket"))
        self.assertTrue(is_airline("AIR FARE", "Sample Grocery", ""))
        self.assertFalse(is_airline("Travel", "Sample Hotel", "sample stay"))
        self.assertTrue(is_airline("Travel", "American Airlines", "sample ticket"))
        self.assertTrue(is_airline("Groceries", "Delta", ""))
        self.assertTrue(is_airline("Groceries", "Sample Grocery", "AA ticket"))
        self.assertFalse(is_airline("Groceries", "AAdvantage", "sample"))
        self.assertFalse(is_airline("Groceries", "deltaforce", ""))
        self.assertTrue(is_airline("", "united airlines", "fare"))
        self.assertTrue(is_airline("Shopping", "Sample Books", "KLM sample fare"))

    def test_citi_subrows_sum_to_the_parent_and_sort_highest_first(self) -> None:
        rows = _load(
            [
                _row(**{"Transaction ID": "air-1", "Card": CITI_CARD, "Kind": "Charge", "Amount": "80", "Merchant": "Delta", "Category": "Travel:Airlines", "Date": "2026-11-02"}),
                _row(**{"Transaction ID": "air-2", "Card": CITI_CARD, "Kind": "Credit", "Amount": "-30", "Merchant": "United Airlines", "Category": "Airfare", "Date": "2026-11-03"}),
                _row(**{"Transaction ID": "other-1", "Card": CITI_CARD, "Kind": "Charge", "Amount": "20", "Merchant": "Sample Grocery", "Category": "Groceries", "Date": "2026-11-04"}),
                _row(**{"Transaction ID": "other-2", "Card": CITI_CARD, "Kind": "Charge", "Amount": "50", "Merchant": "Sample Hotel", "Category": "Travel", "Date": "2026-11-05"}),
                _row(**{"Transaction ID": "pay", "Card": CITI_CARD, "Kind": "Payment", "Amount": "-200", "Merchant": "United", "Description": "United payment", "Date": "2026-11-06"}),
                _row(**{"Transaction ID": "store", "Card": "Sample Store Card ending 3333", "Kind": "Charge", "Amount": "15", "Merchant": "Delta", "Category": "Travel:Airlines", "Date": "2026-11-02"}),
                _row(**{"Transaction ID": "atm", "Card": "Sample Cash ATM", "Kind": "ATM", "Amount": "40", "Date": "2026-11-02"}),
            ]
        )
        table = card_table(rows)
        labels = table["Card"].tolist()
        self.assertEqual(labels[0], CITI_CARD)
        self.assertEqual(labels[1], OTHER_ROW)
        self.assertEqual(labels[2], AIRLINES_ROW)
        parent = table.iloc[0]
        other = table.loc[table["Card"].eq(OTHER_ROW)].iloc[0]
        airlines = table.loc[table["Card"].eq(AIRLINES_ROW)].iloc[0]
        self.assertAlmostEqual(float(other["Net spend"]), 70)
        self.assertAlmostEqual(float(airlines["Net spend"]), 50)
        self.assertGreater(float(other["Net spend"]), float(airlines["Net spend"]))
        for column in ("Charges", "Credits", "ATM", "Net spend", "Transactions"):
            self.assertAlmostEqual(float(parent[column]), float(other[column]) + float(airlines[column]), msg=column)
        parents = table.loc[~table["Card"].map(is_subrow)]
        self.assertAlmostEqual(float(parents["Net spend"].sum()), spend_totals(rows).net_spend)
        self.assertAlmostEqual(float(parents["Net spend"].sum()), 50 + 70 + 15 + 40)
        charges = citi_airline_charges(rows)
        self.assertEqual(charges["Merchant"].tolist(), ["Delta", "United Airlines"])
        self.assertEqual(charges["Amount"].tolist(), [80, -30])
        self.assertAlmostEqual(float(charges["Amount"].sum()), 50)
        self.assertNotIn("Sample Store Card ending 3333", set(charges["Merchant"]))
        self.assertTrue((charges["Merchant"] != "United").all())

    def test_other_is_above_airlines_only_because_its_net_is_higher(self) -> None:
        rows = _load(
            [
                _row(**{"Transaction ID": "air", "Card": CITI_CARD, "Amount": "10", "Merchant": "Southwest", "Category": "Airlines"}),
                _row(**{"Transaction ID": "shop", "Card": CITI_CARD, "Amount": "4", "Merchant": "Sample Grocery", "Category": "Groceries"}),
            ]
        )
        labels = card_table(rows)["Card"].tolist()
        self.assertEqual(labels, [CITI_CARD, AIRLINES_ROW, OTHER_ROW])

    def test_a_non_citi_airline_purchase_does_not_open_a_subrow(self) -> None:
        rows = _load(
            [
                _row(**{"Transaction ID": "store", "Card": "Sample Store Card ending 3333", "Amount": "15", "Merchant": "Delta", "Category": "Travel:Airlines"}),
            ]
        )
        labels = card_table(rows)["Card"].tolist()
        self.assertEqual(labels, ["Sample Store Card ending 3333"])
        self.assertTrue(citi_airline_charges(rows).empty)


class PeriodTests(unittest.TestCase):
    def _rows(self) -> pd.DataFrame:
        return _load(
            [
                _row(**{"Transaction ID": "dec", "Date": "2025-12-31", "Amount": "5"}),
                _row(**{"Transaction ID": "jan", "Date": "2026-01-01", "Amount": "8"}),
                _row(**{"Transaction ID": "jan-late", "Date": "2026-01-16", "Amount": "13"}),
                _row(**{"Transaction ID": "nov", "Date": "2025-11-15", "Amount": "2"}),
                _row(**{"Transaction ID": "leap", "Date": "2024-02-29", "Amount": "4"}),
                _row(**{"Transaction ID": "mar1", "Date": "2024-03-01", "Amount": "6"}),
                _row(**{"Transaction ID": "feb28", "Date": "2025-02-28", "Amount": "7"}),
                _row(**{"Transaction ID": "oct31", "Date": "2026-10-31", "Amount": "9"}),
                _row(**{"Transaction ID": "nov1", "Date": "2026-11-01", "Amount": "11"}),
                _row(**{"Transaction ID": "nov2", "Date": "2026-11-02", "Amount": "12"}),
            ]
        )

    def test_month_boundary_and_the_first_of_the_month(self) -> None:
        rows = self._rows()
        today = date(2026, 11, 1)
        window = filter_period(rows, resolve_period("this-month", today))
        self.assertEqual(set(window[COL_ID]), {"nov1"})
        last = filter_period(rows, resolve_period("last-month", today))
        self.assertIn("oct31", set(last[COL_ID]))
        self.assertNotIn("nov1", set(last[COL_ID]))
        self.assertAlmostEqual(prior_period_net(rows, resolve_period("this-month", today)) or 0, 9)

    def test_december_to_january_rollover(self) -> None:
        rows = self._rows()
        today = date(2026, 1, 15)
        this_month = filter_period(rows, resolve_period("this-month", today))
        self.assertEqual(set(this_month[COL_ID]), {"jan"})
        last = filter_period(rows, resolve_period("last-month", today))
        self.assertIn("dec", set(last[COL_ID]))
        self.assertNotIn("nov", set(last[COL_ID]))
        self.assertAlmostEqual(prior_period_net(rows, resolve_period("this-month", today)) or 0, 5)
        self.assertAlmostEqual(prior_period_net(rows, resolve_period("last-month", today)) or 0, 2)
        first = filter_period(rows, resolve_period("this-month", date(2026, 1, 1)))
        self.assertEqual(set(first[COL_ID]), {"jan"})

    def test_february_leap_year(self) -> None:
        rows = self._rows()
        leap_last = filter_period(rows, resolve_period("last-month", date(2024, 3, 1)))
        self.assertEqual(set(leap_last[COL_ID]), {"leap"})
        leap_this = filter_period(rows, resolve_period("this-month", date(2024, 3, 1)))
        self.assertEqual(set(leap_this[COL_ID]), {"mar1"})
        plain = filter_period(rows, resolve_period("last-month", date(2025, 3, 1)))
        self.assertEqual(set(plain[COL_ID]), {"feb28"})
        self.assertNotIn("leap", set(plain[COL_ID]))

    def test_prior_net_is_only_for_this_month_and_last_month(self) -> None:
        rows = self._rows()
        self.assertIsNone(prior_period_net(rows, resolve_period("ytd", date(2026, 11, 12))))
        self.assertIsNone(prior_period_net(rows, resolve_period("qtd", date(2026, 11, 12))))
        comparison = card_month_comparison(rows, date(2026, 11, 12))
        card = comparison.iloc[0]
        self.assertAlmostEqual(float(card["This month"]), 11 + 12)
        self.assertAlmostEqual(float(card["Last month"]), 9)
        self.assertAlmostEqual(float(card["Change"]), 11 + 12 - 9)


class ClockTests(unittest.TestCase):
    def test_sample_today_is_ignored_unless_the_sample_file_is_the_source(self) -> None:
        pinned = date(2026, 5, 5)
        with patch("kirbancials.clock.phoenix_today", return_value=pinned):
            self.assertEqual(page_today(False, {JD_SAMPLE_TODAY: "2026-11-20"}), pinned)
            self.assertEqual(page_today(True, {JD_SAMPLE_TODAY: "2026-11-20"}), date(2026, 11, 20))
            self.assertEqual(page_today(True, {JD_SAMPLE_TODAY: "not-a-date"}), pinned)

    def test_render_code_calls_phoenix_today(self) -> None:
        text = (ROOT / "kirbancials" / "jd.py").read_text()
        self.assertIn("clock.phoenix_today()", text)
        self.assertNotIn("date.today()", text)
        self.assertNotIn("datetime.now()", text)

    def test_render_period_moves_when_phoenix_today_moves(self) -> None:
        from streamlit.testing.v1 import AppTest

        csv_text = _csv(
            [
                _row(**{"Transaction ID": "apr", "Date": "2026-04-02", "Amount": "10"}),
                _row(**{"Transaction ID": "mar", "Date": "2026-03-31", "Amount": "99"}),
            ]
        )
        script = f"""
import os
from datetime import date
from unittest.mock import patch
os.environ[{JD_ENV!r}] = {csv_text!r}
os.environ.pop({JD_ENV_GZ!r}, None)
os.environ.pop({JD_SAMPLE_TODAY!r}, None)
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 4, 2)):
    from kirbancials.jd import render_jd_page
    render_jd_page()
"""
        april = AppTest.from_string(script, default_timeout=30).run()
        self.assertEqual(list(april.exception), [])
        captions = "\n".join(node.value for node in april.caption)
        self.assertIn("2026-04-01", captions)
        self.assertIn("2026-04-02", captions)
        self.assertEqual(april.metric[0].value, "$10.00")
        self.assertEqual(april.metric[0].delta, "Last month: $99.00")

        script = script.replace("date(2026, 4, 2)", "date(2026, 4, 1)")
        first = AppTest.from_string(script, default_timeout=30).run()
        self.assertEqual(list(first.exception), [])
        captions = "\n".join(node.value for node in first.caption)
        self.assertIn("2026-04-01 – 2026-04-01", captions)
        self.assertEqual(first.metric[0].value, "$0.00")
        self.assertIn(NO_ACTIVITY, captions)


class RenderTests(unittest.TestCase):
    def test_page_shows_metrics_citi_subrows_and_the_airline_total(self) -> None:
        from streamlit.testing.v1 import AppTest

        csv_text = _csv(
            [
                _row(**{"Transaction ID": "air", "Date": "2026-11-02", "Card": CITI_CARD, "Amount": "80", "Merchant": "Delta", "Category": "Travel:Airlines"}),
                _row(**{"Transaction ID": "refund", "Date": "2026-11-03", "Card": CITI_CARD, "Kind": "Credit", "Amount": "-30", "Merchant": "United Airlines", "Category": "Airfare"}),
                _row(**{"Transaction ID": "shop", "Date": "2026-11-04", "Card": CITI_CARD, "Amount": "20", "Merchant": "Sample Grocery", "Category": "Groceries"}),
                _row(**{"Transaction ID": "pay", "Date": "2026-11-05", "Card": CITI_CARD, "Kind": "Payment", "Amount": "-200", "Merchant": "United", "Description": "United payment"}),
                _row(**{"Transaction ID": "atm", "Date": "2026-11-02", "Card": "Sample Cash ATM", "Kind": "ATM", "Amount": "25", "Merchant": "Sample Cash ATM"}),
            ]
        )
        script = f"""
import os
from datetime import date
from unittest.mock import patch
os.environ[{JD_ENV!r}] = {csv_text!r}
os.environ.pop({JD_ENV_GZ!r}, None)
os.environ.pop({JD_SAMPLE_TODAY!r}, None)
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 11, 12)):
    from kirbancials.jd import render_jd_page
    render_jd_page()
"""
        app = AppTest.from_string(script, default_timeout=30).run()
        self.assertEqual(list(app.exception), [])
        self.assertEqual(
            [metric.label for metric in app.metric],
            ["Net spend", "Charges", "Credits", "ATM cash", "Transaction count"],
        )
        self.assertEqual(app.metric[0].value, "$95.00")
        self.assertEqual(app.metric[1].value, "$100.00")
        self.assertEqual(app.metric[2].value, "-$30.00")
        self.assertEqual(app.metric[3].value, "$25.00")
        self.assertEqual(app.metric[4].value, "4")
        cards = app.dataframe[0].value["Card"].tolist()
        self.assertEqual(cards[0], CITI_CARD)
        self.assertIn(AIRLINES_ROW, cards)
        self.assertIn(OTHER_ROW, cards)
        self.assertEqual(cards[-1], "Total")
        citi = app.dataframe[0].value
        parent = citi.loc[citi["Card"].eq(CITI_CARD)].iloc[0]
        self.assertAlmostEqual(float(parent["Net spend"]), 70)
        airlines = app.dataframe[1].value
        self.assertEqual(airlines["Merchant"].iloc[0], "Delta")
        self.assertEqual(airlines["Merchant"].iloc[-1], "Total")
        self.assertAlmostEqual(float(airlines["Amount"].iloc[-1]), 50)
        rendered = "\n".join(node.value for node in app.caption) + "\n".join(node.value for node in app.subheader)
        self.assertNotIn("Credit Limit", rendered)
        self.assertNotIn("Current Balance", rendered)
        self.assertNotIn(NO_CITI_AIRLINES, rendered)

    def test_nothing_configured_shows_only_the_note(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import jd as jd_mod

        sample, secret = jd_mod.SAMPLE_JD, jd_mod.RENDER_JD_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_JD_CARDS_CSV", None)
os.environ.pop("FINANCE_JD_CARDS_CSV_GZ", None)
os.environ.pop("JD_SAMPLE_TODAY", None)
import kirbancials.jd as jd
jd.SAMPLE_JD = Path("/tmp/jd-no-sample-84f8.csv")
jd.RENDER_JD_CSV = Path("/tmp/jd-no-secret-84f8.csv")
jd.render_jd_page()
"""
        try:
            app = AppTest.from_string(script, default_timeout=30).run()
        finally:
            jd_mod.SAMPLE_JD = sample
            jd_mod.RENDER_JD_CSV = secret
        self.assertEqual(list(app.exception), [])
        self.assertEqual([node.value for node in app.info], [NO_JD])
        self.assertEqual(list(app.metric), [])
        self.assertEqual(list(app.dataframe), [])
        self.assertNotIn(SAMPLE_BANNER, [node.value for node in app.warning])

    def test_search_filter_changes_the_row_count(self) -> None:
        from streamlit.testing.v1 import AppTest

        csv_text = _csv(
            [
                _row(**{"Transaction ID": "g", "Date": "2026-11-02", "Amount": "10", "Merchant": "Sample Grocery"}),
                _row(**{"Transaction ID": "b", "Date": "2026-11-03", "Amount": "4", "Merchant": "Sample Boutique"}),
            ]
        )
        script = f"""
import os
from datetime import date
from unittest.mock import patch
import streamlit as st
os.environ[{JD_ENV!r}] = {csv_text!r}
os.environ.pop({JD_ENV_GZ!r}, None)
os.environ.pop({JD_SAMPLE_TODAY!r}, None)
st.session_state["jd_search"] = "boutique"
with patch("kirbancials.clock.phoenix_today", return_value=date(2026, 11, 12)):
    from kirbancials.jd import render_jd_page
    render_jd_page()
"""
        app = AppTest.from_string(script, default_timeout=30).run()
        self.assertEqual(list(app.exception), [])
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn("1 rows", captions)
        self.assertIn("$4.00", captions)


class NavigationTests(unittest.TestCase):
    def test_jd_follows_vwh_and_login_covers_it(self) -> None:
        text = (ROOT / "app.py").read_text()
        pages = [line for line in text.splitlines() if "st.Page(" in line]
        self.assertIn("vwh_pl.py", pages[7])
        self.assertIn("jd.py", pages[8])
        self.assertIn('title="JD"', pages[8])
        self.assertIn('url_path="jd"', pages[8])
        self.assertNotIn("default=True", pages[7])
        sidebar = text.split("with st.sidebar:", 1)[1]
        links = [line for line in sidebar.splitlines() if "st.page_link" in line]
        self.assertIn("vwh_pl.py", links[7])
        self.assertIn("jd.py", links[8])
        self.assertIn('label="JD"', links[8])
        self.assertLess(text.index("require_login()"), text.index("navigation.run()"))
        view = (ROOT / "views" / "jd.py").read_text()
        self.assertIn('render_page_title("JD")', view)
        self.assertIn("render_jd_page", view)
        self.assertNotIn("require_login", view)
        self.assertNotIn("APP_PASSWORD", view)
        self.assertNotIn("<style>", view)
        self.assertEqual(JD_PAGE, "views/jd.py")

    def test_five_thousand_rows_parse(self) -> None:
        rows = [
            _row(**{"Transaction ID": f"n-{index}", "Amount": "1.25", "Date": "2026-11-02"})
            for index in range(5000)
        ]
        frame, warning = parse_jd_cards(_csv(rows))
        self.assertIsNone(warning)
        self.assertEqual(len(frame), 5000)
        self.assertAlmostEqual(spend_totals(frame).net_spend, 6250)


class SampleTodayCommentTests(unittest.TestCase):
    def test_sample_today_is_documented_on_the_sample_path(self) -> None:
        text = (ROOT / "kirbancials" / "jd.py").read_text()
        self.assertIn("JD_SAMPLE_TODAY", text)
        self.assertIn("sample_data/jd_cards.csv", text)
