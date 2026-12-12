"""Cash income parsing, periods, net, and unknown source ids.

Fixtures are fake round numbers. They are not account exports.
"""

from __future__ import annotations

import unittest
from datetime import date

import pandas as pd

from kirbancials.data import FinanceDataError
from kirbancials.income import (
    IncomeLine,
    deposits_for_source,
    income_lines,
    income_table,
    is_lbsf_income_line,
    lbsf_income_total,
    load_income,
    net_excluding_lbsf,
    net_profit,
    resolve_income,
)
from kirbancials.periods import resolve_period
from kirbancials.sources import INCOME_SOURCES, income_source_by_id
from kirbancials.spend import expense_lines, income_for_source, total_income

TODAY = date(2026, 11, 12)

# Clearly fake deposits. November 13 is after TODAY, so This month excludes it.
FAKE_INCOME = """Transaction ID,Date,Source,Description,Amount
fake-chip-oct,2026-10-03,chipotle_nnn,October sample rent,1000
fake-chip-nov,2026-11-01,chipotle_nnn,November sample rent,1000
fake-chip-today,2026-11-12,chipotle_nnn,November sample adjustment,25
fake-chip-later,2026-11-13,chipotle_nnn,After the sample today,999
fake-water-nov,2026-11-05,waterleaf_pem,Sample quarterly deposit,500
fake-side-nov,2026-11-06,side_gig,Sample side deposit,40
fake-side-sep,2026-09-01,side_gig,Old sample side deposit,7
"""


def _deposits(text: str = FAKE_INCOME) -> pd.DataFrame:
    origin = resolve_income({"FINANCE_INCOME_CSV": text})
    assert origin is not None
    return load_income(origin)


class IncomeRegistryTests(unittest.TestCase):
    def test_registry_lists_chipotle_and_waterleaf(self) -> None:
        self.assertEqual(
            [(source.id, source.name, source.frequency) for source in INCOME_SOURCES],
            [
                ("chipotle_nnn", "Chipotle NNN", "Monthly"),
                ("waterleaf_pem", "Waterleaf Apts (PEM Residential)", "Quarterly"),
                ("mf3distro", "MF3Distro", "Irregular"),
                ("nexus_ffb_loan", "Nexus Academy - FFB loan cover", "Monthly"),
                ("nexus_distributions", "Nexus Academy - Profit distributions", "Irregular"),
                ("nexus_wc_loan", "Nexus Academy - Working capital loan repayment", "Irregular"),
                ("vwh_kline", "VWH rents", "Monthly"),
                ("LBSF Interest", "LBSF Interest", "Monthly"),
                ("LBSF Principal (LTCG)", "LBSF Principal (LTCG)", "Monthly"),
            ],
        )
        chipotle = income_source_by_id("chipotle_nnn")
        waterleaf = income_source_by_id("waterleaf_pem")
        mf3distro = income_source_by_id("mf3distro")
        ffb = income_source_by_id("nexus_ffb_loan")
        distributions = income_source_by_id("nexus_distributions")
        working_capital = income_source_by_id("nexus_wc_loan")
        self.assertIsNotNone(chipotle)
        self.assertIsNotNone(waterleaf)
        self.assertIsNotNone(mf3distro)
        self.assertIsNotNone(ffb)
        self.assertIsNotNone(distributions)
        self.assertIsNotNone(working_capital)
        assert (
            chipotle is not None
            and waterleaf is not None
            and mf3distro is not None
            and ffb is not None
            and distributions is not None
            and working_capital is not None
        )
        self.assertEqual(chipotle.frequency, "Monthly")
        self.assertEqual(waterleaf.frequency, "Quarterly")
        self.assertEqual(mf3distro.frequency, "Irregular")
        self.assertEqual(mf3distro.name, "MF3Distro")
        self.assertEqual(ffb.name, "Nexus Academy - FFB loan cover")
        self.assertEqual(ffb.frequency, "Monthly")
        self.assertEqual(distributions.name, "Nexus Academy - Profit distributions")
        self.assertEqual(distributions.frequency, "Irregular")
        self.assertEqual(working_capital.name, "Nexus Academy - Working capital loan repayment")
        self.assertEqual(working_capital.frequency, "Irregular")
        self.assertTrue(ffb.expect_only_if_paid_this_month)
        vwh = income_source_by_id("vwh_kline")
        lbsf_i = income_source_by_id("LBSF Interest")
        lbsf_p = income_source_by_id("LBSF Principal (LTCG)")
        self.assertIsNotNone(vwh)
        self.assertIsNotNone(lbsf_i)
        self.assertIsNotNone(lbsf_p)
        self.assertEqual(vwh.name, "VWH rents")
        self.assertEqual(lbsf_i.frequency, "Monthly")
        self.assertEqual(lbsf_p.frequency, "Monthly")
        self.assertIsNone(income_source_by_id("nexus_academy"))
        self.assertIsNone(income_source_by_id("side_gig"))
        shown = {
            line.source_id: line
            for line in income_lines(pd.DataFrame(), resolve_period("this-month", TODAY))
        }
        self.assertEqual(shown["nexus_ffb_loan"].label, "Nexus Academy - FFB loan cover (Monthly)")
        self.assertEqual(shown["nexus_distributions"].label, "Nexus Academy - Profit distributions (Irregular)")
        self.assertEqual(
            shown["nexus_wc_loan"].label,
            "Nexus Academy - Working capital loan repayment (Irregular)",
        )
        self.assertEqual(shown["nexus_ffb_loan"].total, 0.0)


class IncomeParsingTests(unittest.TestCase):
    def test_plain_csv_parses_amounts_descriptions_and_duplicate_ids(self) -> None:
        text = """Transaction ID,Date,Source,Description,Amount
id-1,2026-11-03,chipotle_nnn,"Sample, rent",1500.50
id-1,2026-11-04,chipotle_nnn,Ignored duplicate,9
,2026-11-03,waterleaf_pem,Blank id kept,2
,2026-11-03,waterleaf_pem,Second blank id,3
id-blank-source,2026-11-03,,Dropped blank source,10
id-bad-date,not-a-date,chipotle_nnn,Dropped bad date,10
id-bad-amount,2026-11-03,chipotle_nnn,Dropped bad amount,nope
"""
        frame = _deposits("\ufeff" + text)
        self.assertEqual(
            list(zip(frame["Source"], frame["Description"], frame["Amount"], strict=True)),
            [
                ("chipotle_nnn", "Sample, rent", 1500.50),
                ("waterleaf_pem", "Blank id kept", 2.0),
                ("waterleaf_pem", "Second blank id", 3.0),
            ],
        )
        self.assertEqual(frame["Date"].dt.strftime("%Y-%m-%d").tolist(), ["2026-11-03"] * 3)
        self.assertTrue(pd.api.types.is_numeric_dtype(frame["Amount"]))

        table = income_table(frame)
        self.assertEqual(list(table.columns), ["Date", "Description", "Amount"])
        self.assertTrue(pd.api.types.is_numeric_dtype(table["Amount"]))
        self.assertEqual(table["Description"].tolist()[0], "Sample, rent")

    def test_missing_column_raises(self) -> None:
        origin = resolve_income({"FINANCE_INCOME_CSV": "Date,Amount\n2026-11-01,10\n"})
        self.assertIsNotNone(origin)
        with self.assertRaises(FinanceDataError):
            load_income(origin)

    def test_header_only_csv_has_no_deposits(self) -> None:
        frame = _deposits("Transaction ID,Date,Source,Description,Amount\n")
        self.assertTrue(frame.empty)
        period = resolve_period("this-month", TODAY)
        self.assertEqual(total_income(frame, period), 0)


class MissingIncomeEnvTests(unittest.TestCase):
    def test_missing_or_blank_env_is_zero(self) -> None:
        self.assertIsNone(resolve_income({}))
        self.assertIsNone(resolve_income({"FINANCE_INCOME_CSV": ""}))
        self.assertIsNone(resolve_income({"FINANCE_INCOME_CSV": "  \n"}))
        self.assertIsNone(resolve_income({"OTHER": "Transaction ID,Date,Source,Description,Amount\n"}))

        frame = load_income(None)
        self.assertTrue(frame.empty)
        period = resolve_period("this-month", TODAY)
        lines = income_lines(frame, period)
        self.assertEqual(
            [line.source_id for line in lines],
            ["chipotle_nnn", "waterleaf_pem", "mf3distro", "nexus_ffb_loan", "nexus_distributions", "nexus_wc_loan", "vwh_kline", "LBSF Interest", "LBSF Principal (LTCG)"],
        )
        self.assertEqual([line.total for line in lines], [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        self.assertEqual(total_income(frame, period), 0)
        self.assertEqual(total_income(), 0)
        self.assertEqual(income_for_source("chipotle_nnn"), 0)
        self.assertEqual(net_profit(total_income(), 180), -180)


class IncomePeriodTests(unittest.TestCase):
    def test_totals_follow_the_cash_date(self) -> None:
        deposits = _deposits()
        this_month = resolve_period("this-month", TODAY)
        last_month = resolve_period("last-month", TODAY)
        ytd = resolve_period("ytd", TODAY)
        all_time = resolve_period("all-time", TODAY)

        this_lines = {line.source_id: line for line in income_lines(deposits, this_month)}
        self.assertEqual(this_lines["chipotle_nnn"].label, "Chipotle NNN (Monthly)")
        self.assertEqual(this_lines["chipotle_nnn"].total, 1025)
        self.assertEqual(
            this_lines["waterleaf_pem"].label,
            "Waterleaf Apts (PEM Residential) (Quarterly)",
        )
        self.assertEqual(this_lines["waterleaf_pem"].total, 500)
        self.assertEqual(this_lines["side_gig"].total, 40)
        self.assertEqual(total_income(deposits, this_month), 1565)
        self.assertEqual(income_for_source("chipotle_nnn", deposits, this_month), 1025)

        chipotle_rows = deposits_for_source(deposits, "chipotle_nnn", this_month)
        shown_dates = pd.to_datetime(income_table(chipotle_rows)["Date"]).dt.strftime("%Y-%m-%d")
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(income_table(chipotle_rows)["Date"]))
        self.assertEqual(shown_dates.tolist(), ["2026-11-12", "2026-11-01"])
        self.assertEqual(chipotle_rows["Amount"].tolist(), [25, 1000])
        self.assertNotIn("2026-11-13", shown_dates.tolist())

        last_lines = {line.source_id: line for line in income_lines(deposits, last_month)}
        self.assertEqual(last_lines["chipotle_nnn"].total, 1000)
        self.assertEqual(last_lines["waterleaf_pem"].total, 0)
        self.assertNotIn("side_gig", last_lines)
        self.assertEqual(total_income(deposits, last_month), 1000)

        self.assertEqual(total_income(deposits, ytd), 2572)
        self.assertEqual(total_income(deposits, all_time), 3571)

    def test_unknown_source_id_is_kept_under_the_raw_id(self) -> None:
        deposits = _deposits()
        period = resolve_period("this-month", TODAY)
        lines = income_lines(deposits, period)
        self.assertEqual(
            [line.source_id for line in lines],
            [
                "chipotle_nnn",
                "waterleaf_pem",
                "mf3distro",
                "nexus_ffb_loan",
                "nexus_distributions",
                "nexus_wc_loan",
                "vwh_kline",
                "LBSF Interest",
                "LBSF Principal (LTCG)",
                "side_gig",
            ],
        )
        unknown = lines[-1]
        self.assertEqual(unknown.name, "side_gig")
        self.assertEqual(unknown.frequency, "")
        self.assertEqual(unknown.label, "side_gig")
        self.assertEqual(unknown.total, 40)
        self.assertEqual(total_income(deposits, period), sum(line.total for line in lines))
        self.assertEqual(income_for_source("side_gig", deposits, period), 40)

        ytd_ids = [line.source_id for line in income_lines(deposits, resolve_period("ytd", TODAY))]
        self.assertEqual(ytd_ids.count("side_gig"), 1)


class IncomeNetTests(unittest.TestCase):
    def test_net_is_income_minus_expenses_and_spend_is_unchanged(self) -> None:
        deposits = _deposits()
        period = resolve_period("this-month", TODAY)
        transactions = pd.DataFrame(
            [
                {
                    "Account": "Citi AAdvantage card ending 7690",
                    "Date": date(2026, 11, 2),
                    "Amount": 80,
                    "Pending": False,
                    "Category": "Shopping",
                    "Merchant": "Sample Store",
                    "Description": "goods",
                }
            ]
        )
        before = expense_lines(transactions, pd.DataFrame(), period)
        income = total_income(deposits, period)
        after = expense_lines(transactions, pd.DataFrame(), period)
        self.assertEqual([line.total for line in before], [line.total for line in after])
        expenses = sum(line.total for line in after)
        self.assertEqual(expenses, 80)
        citi = next(line for line in after if line.source_id == "citi")
        self.assertEqual(citi.total, 80)
        self.assertEqual(income, 1565)
        self.assertEqual(net_profit(income, expenses), 1485)
        self.assertEqual(net_profit(0, expenses), -80)


class LbsfNetTests(unittest.TestCase):
    """Fake round deposits. LBSF is identified by the income line name."""

    def test_name_contains_lbsf_and_other_income_stays(self) -> None:
        lines = [
            IncomeLine("chipotle_nnn", "Chipotle NNN", "Monthly", 1000),
            IncomeLine("lbsf_interest", "LBSF Interest", "Monthly", 250),
            IncomeLine("lbsf_principal", "LBSF Principal", "LTCG", 400),
            IncomeLine("contains", "Partner LBSF note", "", 15),
            IncomeLine("lower", "lbsf distribution", "", 5),
            IncomeLine("side", "side_gig", "", 40),
            IncomeLine("plain", "Interest", "Monthly", 9),
            IncomeLine("prefixed_id", "LBSF", "", 0),
        ]
        self.assertEqual(lines[2].label, "LBSF Principal (LTCG)")
        self.assertTrue(is_lbsf_income_line(lines[1]))
        self.assertTrue(is_lbsf_income_line(lines[2]))
        self.assertTrue(is_lbsf_income_line(lines[3]))
        self.assertTrue(is_lbsf_income_line(lines[4]))
        self.assertTrue(is_lbsf_income_line(lines[7]))
        self.assertFalse(is_lbsf_income_line(lines[0]))
        self.assertFalse(is_lbsf_income_line(lines[5]))
        self.assertFalse(is_lbsf_income_line(lines[6]))
        # The source id is not the match. A non-LBSF name stays even if the id says LBSF.
        self.assertFalse(is_lbsf_income_line(IncomeLine("LBSF Interest", "Sample payroll", "Monthly", 80)))
        self.assertEqual(lbsf_income_total(lines), 670)
        income = sum(line.total for line in lines)
        expenses = 80
        self.assertEqual(net_profit(income, expenses), income - expenses)
        self.assertEqual(net_excluding_lbsf(income, expenses, lines), income - 670 - expenses)
        self.assertEqual(net_excluding_lbsf(income, expenses, []), net_profit(income, expenses))

    def test_negative_lbsf_is_removed_from_income_only(self) -> None:
        lines = [
            IncomeLine("rent", "Sample rent", "Monthly", 1000),
            IncomeLine("reversal", "LBSF Interest", "", -100),
        ]
        income = sum(line.total for line in lines)
        self.assertEqual(income, 900)
        # Dropping the reversal leaves the rent, then subtracts expenses.
        self.assertEqual(net_excluding_lbsf(income, 50, lines), 950)

    def test_period_keeps_only_lbsf_inside_the_selected_dates(self) -> None:
        deposits = _deposits(
            """Transaction ID,Date,Source,Description,Amount
fake-rent,2026-11-01,chipotle_nnn,Sample rent,1000
fake-int,2026-11-02,LBSF Interest,Sample interest,250
fake-prin,2026-11-03,LBSF Principal (LTCG),Sample principal,400
fake-old,2026-10-15,LBSF Interest,Old sample interest,999
fake-other,2026-11-04,side_gig,Sample side,40
fake-later,2026-11-13,LBSF Interest,After the sample today,70
"""
        )
        this_month = resolve_period("this-month", TODAY)
        lines = income_lines(deposits, this_month)
        by_name = {line.name: line.total for line in lines}
        self.assertEqual(by_name["LBSF Interest"], 250)
        self.assertEqual(by_name["LBSF Principal (LTCG)"], 400)
        self.assertEqual(by_name["Chipotle NNN"], 1000)
        self.assertEqual(by_name["side_gig"], 40)
        income = total_income(deposits, this_month)
        self.assertEqual(income, sum(line.total for line in lines))
        self.assertEqual(income, 1690)
        expenses = 80
        net = net_profit(income, expenses)
        self.assertEqual(net, 1610)
        self.assertEqual(lbsf_income_total(lines), 650)
        self.assertEqual(net_excluding_lbsf(income, expenses, lines), 960)

        last_month = resolve_period("last-month", TODAY)
        last_lines = income_lines(deposits, last_month)
        last_income = total_income(deposits, last_month)
        self.assertEqual(last_income, 999)
        self.assertEqual(lbsf_income_total(last_lines), 999)
        self.assertEqual(net_excluding_lbsf(last_income, 0, last_lines), 0)


if __name__ == "__main__":
    unittest.main()
