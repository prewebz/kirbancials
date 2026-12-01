"""Dashboard clock stays on America/Phoenix, which does not observe DST."""

from __future__ import annotations

import unittest
from datetime import date

import pandas as pd

from kirbancials.activity import format_synced, latest_account_balances
from kirbancials.clock import phoenix_date, to_phoenix

class ClockTests(unittest.TestCase):
    def test_to_phoenix_converts_utc_and_offset_stamps(self) -> None:
        utc = pd.Timestamp("2026-12-01T01:06:00Z")
        local = to_phoenix(utc)
        self.assertEqual(str(local.tz), "America/Phoenix")
        self.assertEqual(local.strftime("%Y-%m-%d %H:%M"), "2026-11-30 18:06")

    def test_phoenix_date_does_not_roll_an_evening_offset_stamp(self) -> None:
        # 6:06 PM Phoenix is already Dec 1 in UTC.
        stamp = pd.Timestamp("2026-11-30T18:06:11.902479-07:00")
        self.assertEqual(stamp.tz_convert("UTC").date(), date(2026, 12, 1))
        self.assertEqual(phoenix_date(stamp), date(2026, 11, 30))

    def test_format_synced_labels_mst(self) -> None:
        stamp = pd.Timestamp("2026-12-01T01:06:00Z")
        self.assertEqual(format_synced(stamp), "2026-11-30 18:06 MST")

    def test_latest_balance_as_of_uses_phoenix_date(self) -> None:
        rows = pd.DataFrame(
            {
                "Account": ["Example checking ending 0000"],
                "As Of": ["2026-11-30T18:06:11-07:00"],
                "Current Balance": [1.0],
                "Account Type": ["checking"],
            }
        )
        found = latest_account_balances(rows)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].as_of, date(2026, 11, 30))


if __name__ == "__main__":
    unittest.main()
