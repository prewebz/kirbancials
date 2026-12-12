"""Outlier month notes. Fixtures are fake round numbers, not a property export."""

from __future__ import annotations

import os
import unittest

from kirbancials.vwh import VWH_ENV, empty_rows, resolve_vwh
from kirbancials.vwh_trend import outlier_month_notes

HEADER = "Month,Property ID,Address,Section,Account Number,Account Name,Amount,Source"

MAY_TAX = (
    "Property taxes ($2,000.00) drove most of the expense spike."
)
JUNE_VACANCY = (
    "Income dipped — only 2 of 3 properties collected rent (1 Sample St had $0 rent)."
)
JULY_REPAIRS = (
    "Repairs were $1,300.00, led by 2 Sample St ($800.00) and 3 Sample St ($400.00)."
)
AUGUST_COMBINED = (
    "Property taxes ($5,250.00, including $200.00 prior-year and $50.00 in penalties)"
    " drove most of the expense spike. "
    "Repairs were $1,500.00, led by 1 Sample St ($900.00) and 2 Sample St ($500.00). "
    "Income dipped — only 2 of 3 properties collected rent (1 Sample St had $0 rent)."
)


def _line(
    month: str,
    property_id: str,
    address: str,
    section: str,
    number: str,
    name: str,
    amount: object,
    source: str = "Kline P&L",
) -> str:
    return f"{month},{property_id},{address},{section},{number},{name},{amount},{source}"


def _rent(month: str, property_id: str, address: str, amount: object) -> str:
    return _line(month, property_id, address, "Income", "4300", "Property Income", amount)


def _repairs(
    month: str,
    property_id: str,
    address: str,
    amount: object,
    source: str = "Kline P&L",
) -> str:
    return _line(
        month,
        property_id,
        address,
        "Expense",
        "5200",
        "Property Repairs & Maintenance Expenses",
        amount,
        source,
    )


def _load(lines: list[str]):
    loaded = resolve_vwh({VWH_ENV: HEADER + "\n" + "\n".join(lines) + "\n"})
    assert loaded.warning is None, loaded.warning
    return loaded.rows


def _notes(lines: list[str], property_id: str | None = None):
    return outlier_month_notes(_load(lines), property_id)


def _portfolio() -> list[str]:
    """Eight months, three houses. May and August carry tax. June and August miss rent.

    July's repair bill is a Bank row plus a Kline row, so both sources count.
    August also has prior-year tax and a below-the-line penalty.
    """
    houses = (("VWH1", "1 Sample St"), ("VWH2", "2 Sample St"), ("VWH3", "3 Sample St"))
    lines: list[str] = []
    for month_number in range(1, 9):
        month = f"2026-{month_number:02d}"
        for property_id, address in houses:
            if property_id == "VWH1" and month == "2026-06":
                lines.append(_rent(month, property_id, address, 0))
            elif property_id == "VWH1" and month == "2026-08":
                pass
            else:
                lines.append(_rent(month, property_id, address, 1000))
            repair = 100
            source = "Kline P&L"
            if month == "2026-07" and property_id == "VWH2":
                lines.append(_repairs(month, property_id, address, 50))
                lines.append(_repairs(month, property_id, address, 750, "Bank"))
                continue
            if month == "2026-07" and property_id == "VWH3":
                repair = 400
            if month == "2026-08" and property_id == "VWH1":
                repair = 900
            if month == "2026-08" and property_id == "VWH2":
                repair = 500
            lines.append(_repairs(month, property_id, address, repair, source))
    lines.append(
        _line("2026-05", "VWH1", "1 Sample St", "Expense", "BANK-TAX", "Property Tax", 2000, "Bank")
    )
    lines.append(
        _line("2026-08", "VWH1", "1 Sample St", "Expense", "BANK-TAX", "Property Tax", 5000, "Bank")
    )
    lines.append(
        _line(
            "2026-08",
            "VWH1",
            "1 Sample St",
            "Expense",
            "BANK-TAX-PY",
            "Property Tax - Prior Year (delinquent)",
            200,
            "Bank",
        )
    )
    lines.append(
        _line(
            "2026-08",
            "VWH1",
            "1 Sample St",
            "Below the line",
            "BANK-TAX-PEN",
            "Tax Penalties (excluded)",
            50,
            "Bank",
        )
    )
    return lines


class OutlierNoteTests(unittest.TestCase):
    def test_tax_repairs_vacancy_and_a_combined_month(self) -> None:
        notes = _notes(_portfolio())
        self.assertEqual(
            [(note.month, note.label, note.text) for note in notes],
            [
                ("2026-08", "August 2026", AUGUST_COMBINED),
                ("2026-07", "July 2026", JULY_REPAIRS),
                ("2026-06", "June 2026", JUNE_VACANCY),
                ("2026-05", "May 2026", MAY_TAX),
            ],
        )
        self.assertNotIn("January 2026", [note.label for note in notes])

    def test_one_house_uses_that_house_only(self) -> None:
        notes = _notes(_portfolio(), "VWH1")
        by_month = {note.month: note.text for note in notes}
        self.assertEqual(list(by_month), ["2026-08", "2026-06", "2026-05"])
        self.assertEqual(
            by_month["2026-08"],
            "Property taxes ($5,250.00, including $200.00 prior-year and $50.00 in penalties)"
            " drove most of the expense spike. "
            "Repairs were $900.00, led by 1 Sample St. "
            "Income dipped — 1 Sample St collected no rent.",
        )
        self.assertEqual(by_month["2026-06"], "Income dipped — 1 Sample St collected no rent.")
        self.assertEqual(by_month["2026-05"], MAY_TAX)
        quiet = _notes(_portfolio(), "VWH2")
        self.assertEqual([note.month for note in quiet], ["2026-08", "2026-07"])
        self.assertEqual(quiet[0].text, "Repairs were $500.00, led by 2 Sample St.")
        self.assertEqual(quiet[1].text, "Repairs were $800.00, led by 2 Sample St.")

    def test_income_dip_without_a_vacancy(self) -> None:
        lines = []
        for month, amount in (
            ("2026-01", 1000),
            ("2026-02", 1000),
            ("2026-03", 1000),
            ("2026-04", 1000),
            ("2026-05", 1000),
            ("2026-06", 1000),
            ("2026-07", 700),
        ):
            lines.append(_rent(month, "VWH1", "1 Sample St", amount))
            lines.append(_repairs(month, "VWH1", "1 Sample St", 10))
        notes = _notes(lines)
        self.assertEqual([note.month for note in notes], ["2026-07"])
        self.assertEqual(
            notes[0].text,
            "Income dipped to $700.00, below the typical $1,000.00.",
        )

    def test_thresholds_are_strict(self) -> None:
        at_repair = []
        over_repair = []
        at_income = []
        under_income = []
        for month_number in range(1, 5):
            month = f"2026-{month_number:02d}"
            at_repair.append(_repairs(month, "VWH1", "1 Sample St", 100))
            at_repair.append(_rent(month, "VWH1", "1 Sample St", 1000))
            over_repair.append(_repairs(month, "VWH1", "1 Sample St", 100))
            over_repair.append(_rent(month, "VWH1", "1 Sample St", 1000))
            at_income.append(_rent(month, "VWH1", "1 Sample St", 1000))
            under_income.append(_rent(month, "VWH1", "1 Sample St", 1000))
        at_repair.append(_repairs("2026-05", "VWH1", "1 Sample St", 140))
        at_repair.append(_rent("2026-05", "VWH1", "1 Sample St", 1000))
        over_repair.append(_repairs("2026-05", "VWH1", "1 Sample St", "140.01"))
        over_repair.append(_rent("2026-05", "VWH1", "1 Sample St", 1000))
        at_income.append(_rent("2026-05", "VWH1", "1 Sample St", 850))
        under_income.append(_rent("2026-05", "VWH1", "1 Sample St", "849.99"))
        self.assertEqual(_notes(at_repair), ())
        self.assertEqual(_notes(at_income), ())
        repair_notes = _notes(over_repair)
        income_notes = _notes(under_income)
        self.assertEqual([note.month for note in repair_notes], ["2026-05"])
        self.assertIn("Repairs were $140.01", repair_notes[0].text)
        self.assertEqual(
            income_notes[0].text,
            "Income dipped to $849.99, below the typical $1,000.00.",
        )

    def test_tax_months_do_not_set_the_baseline(self) -> None:
        income_lines = []
        for month, amount, tax in (
            ("2026-01", 1000, 0),
            ("2026-02", 1000, 0),
            ("2026-03", 100, 5000),
            ("2026-04", 100, 5000),
            ("2026-05", 100, 5000),
            ("2026-06", 100, 5000),
            ("2026-07", 600, 0),
        ):
            income_lines.append(_rent(month, "VWH1", "1 Sample St", amount))
            income_lines.append(_repairs(month, "VWH1", "1 Sample St", 10))
            if tax:
                income_lines.append(
                    _line(month, "VWH1", "1 Sample St", "Expense", "BANK-TAX", "Property Tax", tax, "Bank")
                )
        income_notes = {note.month: note.text for note in _notes(income_lines)}
        self.assertEqual(
            income_notes["2026-07"],
            "Income dipped to $600.00, below the typical $1,000.00.",
        )
        self.assertIn("Property taxes", income_notes["2026-03"])

        repair_lines = []
        for month, repair, tax in (
            ("2026-01", 100, 0),
            ("2026-02", 100, 0),
            ("2026-03", 100, 0),
            ("2026-04", 10000, 100),
            ("2026-05", 10000, 100),
            ("2026-06", 10000, 100),
            ("2026-07", 400, 0),
        ):
            repair_lines.append(_rent(month, "VWH1", "1 Sample St", 1000))
            repair_lines.append(_repairs(month, "VWH1", "1 Sample St", repair))
            if tax:
                repair_lines.append(
                    _line(month, "VWH1", "1 Sample St", "Expense", "BANK-TAX", "Property Tax", tax, "Bank")
                )
        repair_notes = {note.month: note.text for note in _notes(repair_lines)}
        self.assertEqual(repair_notes["2026-07"], "Repairs were $400.00, led by 1 Sample St.")
        self.assertIn("Property taxes were $100.00", repair_notes["2026-04"])

    def test_prior_year_and_penalties(self) -> None:
        def steady(extra: str | None) -> list[str]:
            lines = []
            for month_number in range(1, 4):
                month = f"2026-{month_number:02d}"
                lines.append(_rent(month, "VWH1", "1 Sample St", 1000))
                lines.append(_repairs(month, "VWH1", "1 Sample St", 100))
            lines.append(_rent("2026-04", "VWH1", "1 Sample St", 1000))
            lines.append(_repairs("2026-04", "VWH1", "1 Sample St", 100))
            if extra:
                lines.append(extra)
            return lines

        small = _line(
            "2026-04",
            "VWH1",
            "1 Sample St",
            "Expense",
            "BANK-TAX-PY",
            "Property Tax - Prior Year (delinquent)",
            10,
            "Bank",
        )
        large = _line(
            "2026-04",
            "VWH1",
            "1 Sample St",
            "Expense",
            "BANK-TAX-PY",
            "Property Tax - Prior Year (delinquent)",
            400,
            "Bank",
        )
        penalty = _line(
            "2026-04",
            "VWH1",
            "1 Sample St",
            "Below the line",
            "BANK-TAX-PEN",
            "Tax Penalties (excluded)",
            80,
            "Bank",
        )
        self.assertEqual(_notes(steady(small)), ())
        prior_notes = _notes(steady(large))
        self.assertEqual([note.month for note in prior_notes], ["2026-04"])
        self.assertEqual(
            prior_notes[0].text,
            "Prior-year property taxes ($400.00) drove most of the expense spike.",
        )
        penalty_notes = _notes(steady(penalty))
        self.assertEqual(
            penalty_notes[0].text,
            "Tax penalties ($80.00) were charged this month.",
        )

    def test_shared_address_and_a_long_vacancy_list(self) -> None:
        shared = []
        for month_number in range(1, 5):
            month = f"2026-{month_number:02d}"
            for property_id in ("VWH1", "VWH9"):
                shared.append(_rent(month, property_id, "1 Sample St", 500))
        shared.append(_rent("2026-05", "VWH1", "1 Sample St", 0))
        shared.append(_rent("2026-05", "VWH9", "1 Sample St", 0))
        shared_notes = _notes(shared)
        self.assertEqual([note.month for note in shared_notes], ["2026-05"])
        self.assertEqual(
            shared_notes[0].text,
            "Income dipped — none of the 2 properties collected rent"
            " (1 Sample St (VWH1) and 1 Sample St (VWH9) had $0 rent).",
        )

        houses = [(f"VWH{index}", f"{index} Sample St") for index in range(1, 7)]
        crowded: list[str] = []
        for month_number in range(1, 5):
            month = f"2026-{month_number:02d}"
            for property_id, address in houses:
                crowded.append(_rent(month, property_id, address, 100))
                crowded.append(_repairs(month, property_id, address, 10))
        for property_id, address in houses:
            amount = 100 if property_id == "VWH1" else 0
            crowded.append(_rent("2026-05", property_id, address, amount))
            crowded.append(_repairs("2026-05", property_id, address, 10))
        crowded_notes = _notes(crowded)
        self.assertEqual([note.month for note in crowded_notes], ["2026-05"])
        self.assertEqual(
            crowded_notes[0].text,
            "Income dipped — only 1 of 6 properties collected rent"
            " (2 Sample St, 3 Sample St, 4 Sample St, 5 Sample St, and 1 more had $0 rent).",
        )

    def test_a_growing_roll_is_not_an_income_dip(self) -> None:
        lines = []
        for month_number in range(1, 8):
            month = f"2026-{month_number:02d}"
            lines.append(_rent(month, "VWH1", "1 Sample St", 1000))
            lines.append(_rent(month, "VWH2", "2 Sample St", 1000))
            if month_number >= 4:
                lines.append(_rent(month, "VWH3", "3 Sample St", 1000))
        self.assertEqual(_notes(lines), ())

    def test_empty_and_unparsed_cells_stay_out_of_the_note(self) -> None:
        self.assertEqual(outlier_month_notes(empty_rows()), ())
        self.assertEqual(outlier_month_notes(_load([]), "  "), ())
        lines = _portfolio()
        lines.append("2026-08,VWH1,1 Sample St,Expense,BANK-TAX,Property Tax,SECRET-CELL,Bank")
        loaded = resolve_vwh({VWH_ENV: HEADER + "\n" + "\n".join(lines) + "\n"})
        self.assertIsNotNone(loaded.warning)
        blob = " ".join(note.text for note in outlier_month_notes(loaded.rows))
        self.assertNotIn("SECRET", blob)
        self.assertIn("Property taxes ($5,250.00", blob)


def _page(text: str | None, *, house: str | None = None) -> str:
    if text is None:
        assign = 'os.environ.pop("FINANCE_VWH_PL_CSV", None)'
        body = """
from kirbancials.vwh import render_vwh_pl
render_vwh_pl()
"""
    else:
        assign = f"os.environ[{VWH_ENV!r}] = {text!r}"
        # The portfolio table links to the multipage app, which this harness
        # does not register. Draw the trend block the page draws.
        if house:
            body = f"""
from kirbancials.vwh import resolve_vwh, _render_property_trending, _trend
loaded = resolve_vwh()
_render_property_trending(loaded.rows, _trend().resolve_vwh_tax(), {house!r})
"""
        else:
            body = """
from kirbancials.vwh import resolve_vwh, _render_trending, _trend
loaded = resolve_vwh()
_render_trending(loaded.rows, _trend().resolve_vwh_tax())
"""
    return f"""
import os
{assign}
{body}
"""


class OutlierRenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._env = os.environ.copy()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)

    def test_notes_sit_under_the_monthly_trend(self) -> None:
        from streamlit.testing.v1 import AppTest

        lines = []
        for month_number in range(1, 4):
            month = f"2026-{month_number:02d}"
            lines.append(_rent(month, "VWH1", "1 Sample St", 1000))
            lines.append(_repairs(month, "VWH1", "1 Sample St", 20))
        lines.append(_rent("2026-04", "VWH1", "1 Sample St", 1000))
        lines.append(_repairs("2026-04", "VWH1", "1 Sample St", 20))
        lines.append(
            _line("2026-04", "VWH1", "1 Sample St", "Expense", "BANK-TAX", "Property Tax", 800, "Bank")
        )
        text = HEADER + "\n" + "\n".join(lines) + "\n"
        app = AppTest.from_string(_page(text), default_timeout=60).run()
        self.assertEqual(list(app.exception), [])
        markdown = [node.value for node in app.markdown]
        self.assertIn("**Monthly trend**", markdown)
        self.assertIn("**Outlier Month Notes**", markdown)
        self.assertGreater(
            markdown.index("**Outlier Month Notes**"),
            markdown.index("**Monthly trend**"),
        )
        self.assertTrue(any("April 2026" in value for value in markdown))
        self.assertTrue(
            any("Property taxes ($800.00) drove most of the expense spike." in value for value in markdown)
        )
        captions = [node.value for node in app.caption]
        self.assertTrue(any("What pushed expenses up or income down" in value for value in captions))

        house = AppTest.from_string(_page(text, house="VWH1"), default_timeout=60).run()
        self.assertEqual(list(house.exception), [])
        house_markdown = [node.value for node in house.markdown]
        self.assertIn("**Outlier Month Notes**", house_markdown)
        self.assertTrue(
            any("drove most of the expense spike" in value for value in house_markdown)
        )

    def test_empty_portfolio_has_no_notes_section(self) -> None:
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(_page(None), default_timeout=30).run()
        self.assertEqual(list(app.exception), [])
        blob = " ".join(node.value for node in app.markdown)
        self.assertNotIn("Outlier Month Notes", blob)
        self.assertTrue(any(node.value == "No VWH P&L data yet" for node in app.info))
