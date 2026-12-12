"""Recurring cancel audit. Fixtures are synthetic sample rows, not an account export."""

from __future__ import annotations

import base64
import csv
import gzip
import io
import unittest
from pathlib import Path

from kirbancials.activity import decode_gzip_csv
from kirbancials.formatting import format_money
from kirbancials.recurring import (
    EDITOR_KEY,
    FLAG_CORE,
    FLAG_REVIEW,
    KIND_BILL,
    KIND_SUBSCRIPTION,
    NO_RECURRING,
    RECURRING_ENV,
    RECURRING_ENV_GZ,
    RECURRING_PAGE,
    SAMPLE_BANNER,
    SAMPLE_RECURRING,
    SIDE_BUSINESS,
    SIDE_PERSONAL,
    apply_cancel_edits,
    attention_items,
    cancel_savings,
    filter_items,
    is_attention_note,
    owner_breakdown,
    parse_recurring,
    recurring_kpis,
    resolve_recurring,
    savings_banner,
    sort_items,
)

ROOT = Path(__file__).resolve().parents[1]
MISSING = Path("/tmp/recurring-missing-file.csv")
SENTINEL = "ZZ-NOT-A-NUMBER"
GZIP_LIMIT = 60_000

ITEM_HEADER = [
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
]


def _block(name: str, header: list[str], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return f"RECURRING_TABLE,{name}\n{buffer.getvalue().rstrip(chr(10))}"


def _meta(rows: list[list[str]] | None = None) -> str:
    body = rows if rows is not None else [["as_of", "2026-12-10"], ["notes", "synthetic"]]
    return _block("meta", ["key", "value"], body)


def _items(rows: list[list[str]]) -> str:
    return _block("items", ITEM_HEADER, rows)


def _summary(rows: list[list[str]] | None = None) -> str:
    body = rows if rows is not None else []
    return _block(
        "summary_by_owner",
        ["side", "owner_or_entity", "kind", "item_count", "monthly_total", "annualized_total"],
        body,
    )


def _item(
    item_id: str = "R1",
    side: str = "Personal",
    owner: str = "Person A",
    kind: str = "Subscription",
    category: str = "Streaming",
    merchant: str = "Sample Stream",
    account: str = "Card A",
    frequency: str = "Monthly",
    months: str = "3",
    txn_count: str = "3",
    last_date: str = "2026-11-01",
    last_amount: str = "10",
    monthly: str = "10",
    annual: str = "120",
    flag: str = "Review",
    notes: str = "",
) -> list[str]:
    return [
        item_id,
        side,
        owner,
        kind,
        category,
        merchant,
        account,
        frequency,
        months,
        txn_count,
        last_date,
        last_amount,
        monthly,
        annual,
        flag,
        notes,
    ]


def _plan(*blocks: str) -> str:
    return "\n\n".join(blocks) + "\n"


def _gz(text: str) -> str:
    return base64.b64encode(gzip.compress(text.encode("utf-8"))).decode("ascii")


def _sample():
    loaded = resolve_recurring({}, secret_path=MISSING, sample_file=SAMPLE_RECURRING)
    assert loaded.warning is None, loaded.warning
    return loaded


class ResolveTests(unittest.TestCase):
    def test_gzip_beats_the_sample_and_round_trips(self) -> None:
        raw = SAMPLE_RECURRING.read_text(encoding="utf-8")
        encoded = _gz(raw)
        self.assertLess(len(encoded), GZIP_LIMIT)
        self.assertEqual(decode_gzip_csv(encoded, RECURRING_ENV_GZ), raw)
        loaded = resolve_recurring(
            {RECURRING_ENV_GZ: encoded, RECURRING_ENV: "RECURRING_TABLE,meta\nkey,value\nas_of,plain\n"},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertFalse(loaded.is_sample)
        self.assertIn(RECURRING_ENV_GZ, loaded.source_label)
        self.assertEqual(len(loaded.items), 16)
        self.assertEqual(loaded.meta["as_of"], "2026-12-10")

    def test_unset_gzip_uses_the_bundled_sample(self) -> None:
        loaded = resolve_recurring({}, secret_path=MISSING, sample_file=SAMPLE_RECURRING)
        self.assertTrue(loaded.is_sample)
        self.assertEqual(loaded.source_label, "bundled sample data")
        self.assertIsNone(loaded.warning)
        self.assertFalse(loaded.items.empty)

    def test_plain_text_beats_the_sample(self) -> None:
        plain = _plan(
            _meta([["as_of", "2026-01-01"]]),
            _items([_item(monthly="12", annual="144")]),
            _summary(),
        )
        loaded = resolve_recurring({RECURRING_ENV: plain}, secret_path=MISSING, sample_file=SAMPLE_RECURRING)
        self.assertFalse(loaded.is_sample)
        self.assertIn(RECURRING_ENV, loaded.source_label)
        self.assertAlmostEqual(float(loaded.items.iloc[0]["monthly_avg"]), 12)

    def test_blank_gzip_falls_through_to_plain_text(self) -> None:
        plain = _plan(
            _meta(),
            _items([_item(side="Business", owner="Entity A", monthly="8", annual="96")]),
            _summary(),
        )
        loaded = resolve_recurring(
            {RECURRING_ENV_GZ: "   ", RECURRING_ENV: plain},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertAlmostEqual(float(loaded.items.iloc[0]["monthly_avg"]), 8)

    def test_bad_gzip_warns_and_does_not_use_the_sample(self) -> None:
        loaded = resolve_recurring(
            {RECURRING_ENV_GZ: base64.b64encode(b"this is not gzip").decode("ascii")},
            secret_path=MISSING,
            sample_file=SAMPLE_RECURRING,
        )
        self.assertTrue(loaded.items.empty)
        self.assertFalse(loaded.is_sample)
        assert loaded.warning is not None
        self.assertIn("could not be decoded", loaded.warning)
        self.assertNotIn("Person A", loaded.warning)

    def test_empty_env_with_no_files_is_the_not_configured_note(self) -> None:
        loaded = resolve_recurring({}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.items.empty)
        self.assertEqual(loaded.source_label, "none")
        self.assertFalse(loaded.is_sample)
        self.assertEqual(loaded.warning, NO_RECURRING)


class ParseTests(unittest.TestCase):
    def test_sample_marker_tables(self) -> None:
        loaded = _sample()
        self.assertEqual(len(loaded.items), 16)
        self.assertEqual(len(loaded.summary_by_owner), 6)
        self.assertEqual(loaded.meta["as_of"], "2026-12-10")
        self.assertIn("synthetic", loaded.meta["generated_at"].casefold())
        self.assertIn("fake", loaded.meta["notes"].casefold())
        self.assertEqual(set(loaded.items["side"]), {SIDE_PERSONAL, SIDE_BUSINESS})
        self.assertEqual(set(loaded.items["kind"]), {KIND_SUBSCRIPTION, KIND_BILL})
        self.assertEqual(set(loaded.items["frequency"]), {"Monthly", "Quarterly", "Annual"})
        self.assertEqual(set(loaded.items["review_flag"]), {FLAG_REVIEW, FLAG_CORE})

    def test_summary_matches_the_items(self) -> None:
        loaded = _sample()
        breakdown = owner_breakdown(loaded.items)
        self.assertEqual(len(breakdown), len(loaded.summary_by_owner))
        for _, row in loaded.summary_by_owner.iterrows():
            match = breakdown.loc[
                breakdown["Side"].eq(row["side"])
                & breakdown["Owner / Entity"].eq(row["owner_or_entity"])
                & breakdown["Kind"].eq(row["kind"])
            ]
            self.assertEqual(len(match), 1)
            self.assertEqual(int(match.iloc[0]["Items"]), int(row["item_count"]))
            self.assertAlmostEqual(float(match.iloc[0]["Monthly"]), float(row["monthly_total"]), places=2)
            self.assertAlmostEqual(float(match.iloc[0]["Annualized"]), float(row["annualized_total"]), places=2)

    def test_missing_required_table_warns_and_does_not_raise(self) -> None:
        loaded = resolve_recurring({RECURRING_ENV: _meta()}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.items.empty)
        assert loaded.warning is not None
        self.assertIn("missing a required table", loaded.warning)
        self.assertIn("items", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_unreadable_amount_is_dropped_without_the_cell_text(self) -> None:
        text = _plan(
            _meta(),
            _items(
                [
                    _item(item_id="R1", monthly="40", annual="480"),
                    _item(item_id="R2", merchant=SENTINEL, monthly=SENTINEL, annual="12"),
                ]
            ),
            _summary(),
        )
        loaded = parse_recurring(text)
        self.assertEqual(len(loaded.items), 1)
        self.assertEqual(loaded.items.iloc[0]["id"], "R1")
        assert loaded.warning is not None
        self.assertIn("dropped", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_labels_are_normalized(self) -> None:
        text = _plan(
            _meta(),
            _items([_item(side="personal", kind="subscription", frequency="quarterly", flag="core")]),
            _summary([["business", "Entity A", "Recurring Bill", "1", "10", "120"]]),
        )
        loaded = parse_recurring(text)
        self.assertEqual(loaded.items.iloc[0]["side"], SIDE_PERSONAL)
        self.assertEqual(loaded.items.iloc[0]["kind"], KIND_SUBSCRIPTION)
        self.assertEqual(loaded.items.iloc[0]["frequency"], "Quarterly")
        self.assertEqual(loaded.items.iloc[0]["review_flag"], FLAG_CORE)
        self.assertEqual(loaded.summary_by_owner.iloc[0]["side"], SIDE_BUSINESS)
        self.assertEqual(loaded.summary_by_owner.iloc[0]["kind"], KIND_BILL)


class FilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.loaded = _sample()

    def test_personal_and_business_split(self) -> None:
        personal = filter_items(self.loaded.items, side=SIDE_PERSONAL)
        business = filter_items(self.loaded.items, side=SIDE_BUSINESS)
        self.assertEqual(len(personal), 11)
        self.assertEqual(len(business), 5)
        self.assertTrue((personal["side"] == SIDE_PERSONAL).all())
        self.assertNotIn(SIDE_BUSINESS, set(personal["side"]))
        self.assertTrue((business["side"] == SIDE_BUSINESS).all())
        self.assertNotIn(SIDE_PERSONAL, set(business["side"]))

    def test_subscriptions_stay_apart_from_bills(self) -> None:
        subscriptions = filter_items(self.loaded.items, subscriptions_only=True)
        bills = filter_items(self.loaded.items, subscriptions_only=False)
        bills = bills.loc[bills["kind"].eq(KIND_BILL)]
        self.assertEqual(len(subscriptions), 11)
        self.assertTrue((subscriptions["kind"] == KIND_SUBSCRIPTION).all())
        self.assertEqual(len(bills), 5)
        self.assertNotIn(KIND_SUBSCRIPTION, set(bills["kind"]))
        personal_bills = filter_items(self.loaded.items, side=SIDE_PERSONAL)
        personal_bills = personal_bills.loc[personal_bills["kind"].eq(KIND_BILL)]
        self.assertEqual(set(personal_bills["owner_or_entity"]), {"Household"})

    def test_review_flag_and_merchant_search(self) -> None:
        flagged = filter_items(self.loaded.items, review_only=True)
        self.assertTrue((flagged["review_flag"] == FLAG_REVIEW).all())
        self.assertEqual(len(flagged), 10)
        found = filter_items(self.loaded.items, merchant="  fitness ")
        self.assertEqual(list(found["merchant"]), ["Sample Fitness Club"])
        self.assertTrue(filter_items(self.loaded.items, merchant="no-such-merchant").empty)

    def test_owner_summaries_for_personal_subscriptions(self) -> None:
        personal = filter_items(self.loaded.items, side=SIDE_PERSONAL, subscriptions_only=True)
        breakdown = owner_breakdown(personal)
        person_a = breakdown.loc[breakdown["Owner / Entity"].eq("Person A")].iloc[0]
        person_b = breakdown.loc[breakdown["Owner / Entity"].eq("Person B")].iloc[0]
        self.assertEqual(int(person_a["Items"]), 5)
        self.assertAlmostEqual(float(person_a["Monthly"]), 98.67, places=2)
        self.assertAlmostEqual(float(person_a["Annualized"]), 1184.00, places=2)
        self.assertEqual(int(person_b["Items"]), 3)
        self.assertAlmostEqual(float(person_b["Monthly"]), 66.67, places=2)
        self.assertAlmostEqual(float(person_b["Annualized"]), 800.00, places=2)
        self.assertNotIn("Household", set(breakdown["Owner / Entity"]))

    def test_default_kpis_and_sort_put_review_ahead_of_a_larger_core_bill(self) -> None:
        subscriptions = filter_items(self.loaded.items, subscriptions_only=True)
        kpis = recurring_kpis(subscriptions)
        self.assertAlmostEqual(kpis.personal_annual, 1984.00, places=2)
        self.assertAlmostEqual(kpis.personal_monthly, 165.34, places=2)
        self.assertAlmostEqual(kpis.business_annual, 960.00, places=2)
        self.assertAlmostEqual(kpis.business_monthly, 80.00, places=2)
        self.assertEqual(kpis.review_count, 10)
        self.assertAlmostEqual(kpis.review_annual, 2464.00, places=2)
        personal = sort_items(filter_items(subscriptions, side=SIDE_PERSONAL))
        self.assertEqual(personal.iloc[0]["merchant"], "Card annual / membership fee")
        self.assertAlmostEqual(float(personal.iloc[0]["annualized_est"]), 500.00, places=2)
        self.assertGreaterEqual(
            float(personal.iloc[0]["annualized_est"]),
            float(personal.iloc[-1]["annualized_est"]),
        )
        business = sort_items(filter_items(subscriptions, side=SIDE_BUSINESS))
        self.assertEqual(
            list(business["merchant"]),
            ["Sample AI Assistant", "Sample Design App", "Sample Hosting"],
        )
        self.assertEqual(list(business["review_flag"]), [FLAG_REVIEW, FLAG_REVIEW, FLAG_CORE])

    def test_attention_notes_name_duplicate_cards(self) -> None:
        self.assertTrue(is_attention_note("possible duplicate - also billed on: Card A"))
        self.assertTrue(is_attention_note("stale charge, possibly-canceled"))
        self.assertFalse(is_attention_note("overlapping tools"))
        self.assertFalse(is_attention_note(""))
        attention = attention_items(self.loaded.items)
        self.assertEqual(set(attention["id"]), {"R006", "R007"})
        self.assertTrue(attention["notes"].map(lambda value: "duplicate" in str(value).casefold()).all())


class CancelSavingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.items = _sample().items

    def test_two_checked_rows_sum_monthly_and_annualized(self) -> None:
        savings = cancel_savings(self.items, ["R002", "R006"])
        self.assertEqual(savings.count, 2)
        self.assertAlmostEqual(savings.monthly, 21.67, places=2)
        self.assertAlmostEqual(savings.annual, 260.00, places=2)
        banner = savings_banner(savings)
        assert banner is not None
        self.assertEqual(banner, "Selected to Cancel: 2 items · $21.67/mo · $260.00/yr saved")

    def test_unknown_and_empty_selections_are_zero(self) -> None:
        empty = cancel_savings(self.items, [])
        self.assertEqual(empty.count, 0)
        self.assertEqual(empty.monthly, 0)
        self.assertEqual(empty.annual, 0)
        self.assertIsNone(savings_banner(empty))
        missing = cancel_savings(self.items, ["NOPE"])
        self.assertEqual(missing.count, 0)
        self.assertEqual(missing.annual, 0)

    def test_edits_overlay_the_frozen_base_by_row_position(self) -> None:
        checked = apply_cancel_edits(["R008", "R005"], [False, False], {0: {"Cancel?": True}})
        self.assertEqual(checked, {"R008": True, "R005": False})
        savings = cancel_savings(self.items, [item_id for item_id, on in checked.items() if on])
        self.assertEqual(savings.count, 1)
        self.assertAlmostEqual(savings.monthly, 41.67, places=2)
        self.assertAlmostEqual(savings.annual, 500.00, places=2)
        self.assertEqual(
            savings_banner(savings),
            "Selected to Cancel: 1 item · $41.67/mo · $500.00/yr saved",
        )
        flipped = apply_cancel_edits(
            ["R008", "R005"],
            [True, False],
            {0: {"Cancel?": False}, 1: {"Cancel?": True}, 9: {"Notes": "ignore"}},
        )
        self.assertEqual(flipped, {"R008": False, "R005": True})
        moved = cancel_savings(self.items, [item_id for item_id, on in flipped.items() if on])
        self.assertAlmostEqual(moved.annual, 480.00, places=2)
        self.assertAlmostEqual(moved.monthly, 40.00, places=2)


class RenderTests(unittest.TestCase):
    def test_sample_page_defaults_to_subscriptions_and_lists_personal_first(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import recurring as recurring_mod

        loaded = _sample()
        kpis = recurring_kpis(filter_items(loaded.items, subscriptions_only=True))
        secret = recurring_mod.RENDER_RECURRING_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_RECURRING_CSV", None)
os.environ.pop("FINANCE_RECURRING_CSV_GZ", None)
import kirbancials.recurring as recurring
recurring.RENDER_RECURRING_CSV = Path("/tmp/recurring-no-secret.csv")
recurring.render_recurring()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
        finally:
            recurring_mod.RENDER_RECURRING_CSV = secret
        self.assertEqual(list(app.exception), [])
        self.assertIn(SAMPLE_BANNER, [node.value for node in app.warning])
        self.assertEqual(
            [metric.label for metric in app.metric],
            [
                "Personal Recurring",
                "Business Recurring",
                "Flagged for Review",
                "Selected to Cancel (Savings)",
            ],
        )
        self.assertEqual(app.metric[0].value, format_money(kpis.personal_annual))
        self.assertEqual(app.metric[0].delta, f"{format_money(kpis.personal_monthly)} / month")
        self.assertEqual(app.metric[1].value, format_money(kpis.business_annual))
        self.assertEqual(app.metric[2].value, str(kpis.review_count))
        self.assertEqual(app.metric[2].delta, f"{format_money(kpis.review_annual)} / year")
        self.assertEqual(app.metric[3].value, format_money(0))
        toggles = {item.label: item.value for item in app.toggle}
        self.assertTrue(toggles["Subscriptions only"])
        self.assertFalse(toggles["Flagged for Review only"])
        self.assertEqual(app.text_input[0].label, "Merchant")
        self.assertEqual([tab.label for tab in app.tabs], ["Personal", "Business", "All"])
        editor = app.data_editor[0].value
        self.assertEqual(list(editor.columns), [
            "Cancel?",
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
        ])
        self.assertEqual(editor.iloc[0]["Merchant"], "Card annual / membership fee")
        self.assertFalse(bool(editor.iloc[0]["Cancel?"]))
        self.assertIn("possible duplicate", " ".join(editor["Notes"].astype(str)).casefold())
        self.assertEqual(list(app.success), [])
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn("Subscriptions only", captions)
        self.assertIn("bundled sample data", captions)
        self.assertNotIn(SENTINEL, captions)
        expanders = [item.label for item in app.expander]
        self.assertEqual(expanders, ["Possible duplicates and notes (2)"])

    def test_checking_a_row_updates_savings_and_unchecking_clears_it(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import recurring as recurring_mod

        secret = recurring_mod.RENDER_RECURRING_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_RECURRING_CSV", None)
os.environ.pop("FINANCE_RECURRING_CSV_GZ", None)
import kirbancials.recurring as recurring
recurring.RENDER_RECURRING_CSV = Path("/tmp/recurring-no-secret.csv")
recurring.render_recurring()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
            app.session_state[EDITOR_KEY] = {
                "edited_rows": {0: {"Cancel?": True}},
                "added_rows": [],
                "deleted_rows": [],
            }
            app.run()
            self.assertEqual(list(app.exception), [])
            self.assertEqual(app.metric[3].value, format_money(500))
            self.assertEqual(app.metric[3].delta, f"{format_money(41.67)} / month")
            self.assertEqual(
                [node.value for node in app.success],
                ["Selected to Cancel: 1 item · $41.67/mo · $500.00/yr saved"],
            )
            # The checkbox base stays unchecked. The editor state carries the tick,
            # so a later clear is a real edit instead of a second copy of the same tick.
            self.assertFalse(bool(app.data_editor[0].value.iloc[0]["Cancel?"]))
            app.session_state[EDITOR_KEY] = {"edited_rows": {}, "added_rows": [], "deleted_rows": []}
            app.run()
            self.assertEqual(list(app.exception), [])
            self.assertEqual(app.metric[3].value, format_money(0))
            self.assertEqual(list(app.success), [])
        finally:
            recurring_mod.RENDER_RECURRING_CSV = secret

    def test_a_check_survives_an_owner_filter_that_hides_the_row(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import recurring as recurring_mod

        secret = recurring_mod.RENDER_RECURRING_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_RECURRING_CSV", None)
os.environ.pop("FINANCE_RECURRING_CSV_GZ", None)
import kirbancials.recurring as recurring
recurring.RENDER_RECURRING_CSV = Path("/tmp/recurring-no-secret.csv")
recurring.render_recurring()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
            app.session_state[EDITOR_KEY] = {
                "edited_rows": {0: {"Cancel?": True}},
                "added_rows": [],
                "deleted_rows": [],
            }
            app.run()
            app.session_state["recurring_owner_personal"] = "Person B"
            app.run()
            self.assertEqual(list(app.exception), [])
            self.assertEqual(app.metric[3].value, format_money(500))
            merchants = set(app.data_editor[0].value["Merchant"])
            self.assertNotIn("Card annual / membership fee", merchants)
            self.assertIn("Sample Fitness Club", merchants)
            captions = "\n".join(node.value for node in app.caption)
            self.assertIn("hidden by this tab or filter", captions)
        finally:
            recurring_mod.RENDER_RECURRING_CSV = secret

    def test_nothing_configured_shows_only_the_note(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import recurring as recurring_mod

        sample, secret = recurring_mod.SAMPLE_RECURRING, recurring_mod.RENDER_RECURRING_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_RECURRING_CSV", None)
os.environ.pop("FINANCE_RECURRING_CSV_GZ", None)
import kirbancials.recurring as recurring
recurring.SAMPLE_RECURRING = Path("/tmp/recurring-no-sample.csv")
recurring.RENDER_RECURRING_CSV = Path("/tmp/recurring-no-secret.csv")
recurring.render_recurring()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
        finally:
            recurring_mod.SAMPLE_RECURRING = sample
            recurring_mod.RENDER_RECURRING_CSV = secret
        self.assertEqual(list(app.exception), [])
        self.assertEqual([node.value for node in app.info], [NO_RECURRING])
        self.assertEqual(list(app.metric), [])
        self.assertNotIn(SAMPLE_BANNER, [node.value for node in app.warning])


class NavigationTests(unittest.TestCase):
    def test_recurring_follows_cf_analysis_and_login_covers_it(self) -> None:
        text = (ROOT / "app.py").read_text(encoding="utf-8")
        pages = [line for line in text.splitlines() if "st.Page(" in line]
        self.assertIn("cf2.py", pages[6])
        self.assertIn("recurring.py", pages[7])
        self.assertIn('title="Recurring"', pages[7])
        self.assertIn('url_path="recurring"', pages[7])
        self.assertNotIn("default=True", pages[7])
        self.assertIn("vwh_pl.py", pages[8])
        sidebar = text.split("with st.sidebar:", 1)[1]
        links = [line for line in sidebar.splitlines() if "st.page_link" in line]
        self.assertIn("cf2.py", links[6])
        self.assertIn("recurring.py", links[7])
        self.assertIn('label="Recurring"', links[7])
        self.assertLess(text.index("require_login()"), text.index("navigation.run()"))
        view = (ROOT / "views" / "recurring.py").read_text(encoding="utf-8")
        self.assertIn('render_page_title("Recurring")', view)
        self.assertIn("render_recurring", view)
        self.assertNotIn("require_login", view)
        self.assertNotIn("APP_PASSWORD", view)
        self.assertNotIn("<style>", view)
        self.assertEqual(RECURRING_PAGE, "views/recurring.py")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("FINANCE_RECURRING_CSV_GZ", readme)
        self.assertIn("RECURRING_TABLE,", readme)
        self.assertIn("Do not commit the live file", readme)
