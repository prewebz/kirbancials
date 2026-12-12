"""CF2 month-over-month burn. Fixtures are synthetic sample rows, not an account export."""

from __future__ import annotations

import base64
import csv
import gzip
import io
import unittest
from pathlib import Path

from kirbancials.activity import decode_gzip_csv
from kirbancials.cf2 import (
    AVG_COLUMN,
    CF2_ENV,
    CF2_ENV_GZ,
    CF2_PAGE,
    COMPLETE,
    DELTA_COLUMN,
    KPI_COMPARISON_STYLE,
    LAYER_FIXED,
    LAYER_ONE_OFF,
    LAYER_VARIABLE,
    LOW_COVERAGE,
    MOM_COLUMN,
    NO_CF2,
    PARTIAL_MTD,
    SAMPLE_BANNER,
    SAMPLE_CF2,
    SIDE_BUSINESS,
    SIDE_PERSONAL,
    burn_chart,
    burn_frame,
    burn_window,
    category_scorecard,
    core_kpis,
    entity_scorecard,
    layer_total,
    month_heading,
    mover_tables,
    oneoffs_view,
    parse_cf2,
    recurring_view,
    resolve_cf2,
    savings_from_target,
    scorecard,
    side_core,
    slider_spec,
    split_checking,
    status_view,
    variable_baseline,
)
from kirbancials.formatting import format_money

ROOT = Path(__file__).resolve().parents[1]
MISSING = Path("/tmp/cf2-missing-file.csv")
SENTINEL = "ZZ-NOT-A-NUMBER"
GZIP_LIMIT = 60_000


def _block(name: str, header: list[str], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return f"CF2_TABLE,{name}\n{buffer.getvalue().rstrip(chr(10))}"


def _meta(rows: list[list[str]] | None = None) -> str:
    body = rows if rows is not None else [["as_of", "2026-12-10"], ["core_burn", "core burn = Fixed + Variable"]]
    return _block("meta", ["key", "value"], body)


def _status(rows: list[list[str]]) -> str:
    return _block("month_status", ["month", "status", "note"], rows)


def _summary(rows: list[list[str]]) -> str:
    return _block(
        "mom_summary",
        ["month", "side", "entity", "layer", "amount", "txn_count"],
        rows,
    )


def _plan(*blocks: str) -> str:
    return "\n\n".join(blocks) + "\n"


def _gz(text: str) -> str:
    return base64.b64encode(gzip.compress(text.encode("utf-8"))).decode("ascii")


def _sample():
    loaded = resolve_cf2({}, secret_path=MISSING, sample_file=SAMPLE_CF2)
    assert loaded.warning is None, loaded.warning
    return loaded


class ResolveTests(unittest.TestCase):
    def test_gzip_beats_the_sample_and_round_trips(self) -> None:
        raw = SAMPLE_CF2.read_text(encoding="utf-8")
        encoded = _gz(raw)
        self.assertLess(len(encoded), GZIP_LIMIT)
        self.assertEqual(decode_gzip_csv(encoded, CF2_ENV_GZ), raw)
        loaded = resolve_cf2(
            {CF2_ENV_GZ: encoded, CF2_ENV: "CF2_TABLE,meta\nkey,value\nas_of,plain\n"},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertFalse(loaded.is_sample)
        self.assertIn(CF2_ENV_GZ, loaded.source_label)
        self.assertEqual(len(loaded.mom_summary), 37)
        self.assertEqual(loaded.meta["as_of"], "2026-12-10")

    def test_unset_gzip_uses_the_bundled_sample(self) -> None:
        loaded = resolve_cf2({}, secret_path=MISSING, sample_file=SAMPLE_CF2)
        self.assertTrue(loaded.is_sample)
        self.assertEqual(loaded.source_label, "bundled sample data")
        self.assertIsNone(loaded.warning)
        self.assertFalse(loaded.mom_summary.empty)

    def test_plain_text_beats_the_sample(self) -> None:
        plain = _plan(
            _meta([["as_of", "2026-01-01"]]),
            _status([["2026-01", "complete", ""]]),
            _summary([["2026-01", "Personal", "Personal", "Fixed", "12", "1"]]),
        )
        loaded = resolve_cf2({CF2_ENV: plain}, secret_path=MISSING, sample_file=SAMPLE_CF2)
        self.assertFalse(loaded.is_sample)
        self.assertIn(CF2_ENV, loaded.source_label)
        self.assertAlmostEqual(float(loaded.mom_summary.iloc[0]["amount"]), 12)

    def test_blank_gzip_falls_through_to_plain_text(self) -> None:
        plain = _plan(
            _meta(),
            _status([["2026-01", "complete", ""]]),
            _summary([["2026-01", "Business", "Entity A", "Variable", "8", "1"]]),
        )
        loaded = resolve_cf2(
            {CF2_ENV_GZ: "   ", CF2_ENV: plain},
            secret_path=MISSING,
            sample_file=MISSING,
        )
        self.assertIsNone(loaded.warning)
        self.assertAlmostEqual(float(loaded.mom_summary.iloc[0]["amount"]), 8)

    def test_bad_gzip_warns_and_does_not_use_the_sample(self) -> None:
        loaded = resolve_cf2(
            {CF2_ENV_GZ: base64.b64encode(b"this is not gzip").decode("ascii")},
            secret_path=MISSING,
            sample_file=SAMPLE_CF2,
        )
        self.assertTrue(loaded.mom_summary.empty)
        self.assertFalse(loaded.is_sample)
        assert loaded.warning is not None
        self.assertIn("could not be decoded", loaded.warning)
        self.assertNotIn("Entity A", loaded.warning)

    def test_empty_env_with_no_files_is_the_not_configured_note(self) -> None:
        loaded = resolve_cf2({}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.mom_summary.empty)
        self.assertEqual(loaded.source_label, "none")
        self.assertFalse(loaded.is_sample)
        self.assertEqual(loaded.warning, NO_CF2)


class ParseTests(unittest.TestCase):
    def test_sample_has_every_table(self) -> None:
        loaded = _sample()
        self.assertEqual(list(loaded.month_status["status"]), [
            LOW_COVERAGE,
            COMPLETE,
            COMPLETE,
            COMPLETE,
            COMPLETE,
            COMPLETE,
            PARTIAL_MTD,
        ])
        self.assertEqual(loaded.month_status.iloc[0]["month"], "2026-06")
        self.assertEqual(loaded.month_status.iloc[-1]["month"], "2026-12")
        self.assertEqual(len(loaded.mom_summary), 37)
        self.assertEqual(len(loaded.category_mom), 72)
        self.assertEqual(len(loaded.top_movers), 6)
        self.assertEqual(len(loaded.recurring_audit), 6)
        self.assertEqual(len(loaded.oneoffs_log), 2)
        self.assertEqual(len(loaded.checking_summary), 18)
        self.assertEqual(loaded.meta["latest_closed_month"], "2026-11")
        self.assertIn("Fixed + Variable", loaded.meta["core_burn"])
        self.assertIn("synthetic", loaded.meta["generated_at"].casefold())

    def test_category_rows_roll_up_to_the_summary(self) -> None:
        loaded = _sample()
        grouped = loaded.category_mom.groupby(["month", "side", "entity", "layer"], as_index=False)["amount"].sum()
        self.assertEqual(len(grouped), len(loaded.mom_summary))
        for _, row in loaded.mom_summary.iterrows():
            match = grouped.loc[
                grouped["month"].eq(row["month"])
                & grouped["side"].eq(row["side"])
                & grouped["entity"].eq(row["entity"])
                & grouped["layer"].eq(row["layer"])
            ]
            self.assertEqual(len(match), 1)
            self.assertAlmostEqual(float(match.iloc[0]["amount"]), float(row["amount"]), places=2)

    def test_missing_required_table_warns_and_does_not_raise(self) -> None:
        loaded = resolve_cf2({CF2_ENV: _meta()}, secret_path=MISSING, sample_file=MISSING)
        self.assertTrue(loaded.mom_summary.empty)
        assert loaded.warning is not None
        self.assertIn("missing a required table", loaded.warning)
        self.assertIn("mom_summary", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_unreadable_amount_is_dropped_without_the_cell_text(self) -> None:
        text = _plan(
            _meta(),
            _status([["2026-10", "complete", ""]]),
            _summary(
                [
                    ["2026-10", "Personal", "Personal", "Fixed", "40", "1"],
                    ["2026-10", "Personal", "Personal", "Variable", SENTINEL, "2"],
                ]
            ),
        )
        loaded = parse_cf2(text)
        self.assertEqual(len(loaded.mom_summary), 1)
        self.assertAlmostEqual(float(loaded.mom_summary.iloc[0]["amount"]), 40)
        assert loaded.warning is not None
        self.assertIn("dropped", loaded.warning)
        self.assertNotIn(SENTINEL, loaded.warning)

    def test_optional_tables_may_be_absent(self) -> None:
        text = _plan(
            _meta(),
            _status([["2026-10", "complete", ""]]),
            _summary([["2026-10", "Personal", "Personal", "Fixed", "5", "1"]]),
        )
        loaded = parse_cf2(text)
        self.assertIsNone(loaded.warning)
        self.assertTrue(loaded.category_mom.empty)
        self.assertTrue(loaded.top_movers.empty)
        self.assertTrue(loaded.recurring_audit.empty)
        self.assertTrue(loaded.oneoffs_log.empty)
        self.assertTrue(loaded.checking_summary.empty)

    def test_one_off_alias_is_normalized(self) -> None:
        text = _plan(
            _meta(),
            _status([["2026-10", "complete", ""]]),
            _summary([["2026-10", "Personal", "Personal", "One-Offs", "15", "1"]]),
        )
        loaded = parse_cf2(text)
        self.assertEqual(loaded.mom_summary.iloc[0]["layer"], LAYER_ONE_OFF)
        self.assertAlmostEqual(side_core(loaded.mom_summary, "2026-10", SIDE_PERSONAL), 0)
        self.assertAlmostEqual(layer_total(loaded.mom_summary, "2026-10", SIDE_PERSONAL, LAYER_ONE_OFF), 15)


class MonthStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.loaded = _sample()

    def test_trailing_average_uses_only_complete_months_before_the_latest(self) -> None:
        window = burn_window(self.loaded.month_status)
        self.assertEqual(window.latest, "2026-11")
        self.assertEqual(window.previous, "2026-10")
        self.assertEqual(window.trailing, ("2026-08", "2026-09", "2026-10"))
        self.assertNotIn("2026-06", window.trailing)
        self.assertNotIn("2026-11", window.trailing)
        self.assertNotIn("2026-12", window.trailing)
        self.assertNotIn("2026-06", window.visible)
        self.assertNotIn("2026-12", window.visible)
        self.assertEqual(month_heading("2026-06", LOW_COVERAGE), "2026-06 · low coverage")
        self.assertEqual(month_heading("2026-12", PARTIAL_MTD), "2026-12 · month to date")

    def test_toggles_show_incomplete_months_without_changing_the_average(self) -> None:
        hidden = scorecard(self.loaded)
        shown = scorecard(self.loaded, show_low_coverage=True, show_partial_mtd=True)
        self.assertNotIn("2026-06 · low coverage", hidden.columns)
        self.assertNotIn("2026-12 · month to date", hidden.columns)
        self.assertIn("2026-06 · low coverage", shown.columns)
        self.assertIn("2026-12 · month to date", shown.columns)
        hidden_core = hidden.loc[hidden["Line"].eq("Personal · Core")].iloc[0]
        shown_core = shown.loc[shown["Line"].eq("Personal · Core")].iloc[0]
        self.assertAlmostEqual(float(hidden_core[AVG_COLUMN]), float(shown_core[AVG_COLUMN]))
        self.assertAlmostEqual(float(hidden_core[DELTA_COLUMN]), float(shown_core[DELTA_COLUMN]))
        self.assertAlmostEqual(float(shown_core["2026-06 · low coverage"]), 3025.72, places=2)
        self.assertAlmostEqual(float(shown_core["2026-12 · month to date"]), 1311.48, places=2)

    def test_a_low_coverage_month_between_complete_months_stays_out_of_the_average(self) -> None:
        text = _plan(
            _meta(),
            _status(
                [
                    ["2026-08", "complete", ""],
                    ["2026-09", "complete", ""],
                    ["2026-10", "complete", ""],
                    ["2026-11", "low_coverage", "feed was partial"],
                    ["2026-12", "partial_mtd", "open"],
                ]
            ),
            _summary(
                [
                    ["2026-08", "Personal", "Personal", "Fixed", "100", "1"],
                    ["2026-09", "Personal", "Personal", "Fixed", "100", "1"],
                    ["2026-10", "Personal", "Personal", "Fixed", "200", "1"],
                    ["2026-11", "Personal", "Personal", "Fixed", "1000", "1"],
                    ["2026-12", "Personal", "Personal", "Fixed", "50", "1"],
                    ["2026-10", "Personal", "Personal", "One-Off", "9", "1"],
                    ["2026-10", "Business", "Entity A", "Variable", "40", "2"],
                    ["2026-10", "Business", "Entity B", "Fixed", "60", "1"],
                ]
            ),
        )
        loaded = parse_cf2(text)
        window = burn_window(loaded.month_status)
        self.assertEqual(window.latest, "2026-10")
        self.assertEqual(window.trailing, ("2026-08", "2026-09"))
        self.assertNotIn("2026-11", window.trailing)
        self.assertNotIn("2026-12", window.trailing)
        kpis = core_kpis(loaded)
        self.assertAlmostEqual(kpis.personal, 200)
        self.assertAlmostEqual(kpis.personal_average, 100)
        self.assertAlmostEqual(kpis.one_offs, 9)
        self.assertAlmostEqual(kpis.business, 100)
        self.assertAlmostEqual(side_core(loaded.mom_summary, "2026-10", SIDE_PERSONAL), 200)
        entities = entity_scorecard(loaded, SIDE_BUSINESS)
        entity_a = entities.loc[entities["Entity"].eq("Entity A") & entities["Line"].eq("Variable")].iloc[0]
        entity_b = entities.loc[entities["Entity"].eq("Entity B") & entities["Line"].eq("Fixed")].iloc[0]
        self.assertAlmostEqual(float(entity_a["2026-10"]), 40)
        self.assertAlmostEqual(float(entity_b["2026-10"]), 60)
        shown = burn_window(loaded.month_status, show_low_coverage=True, show_partial_mtd=True)
        self.assertEqual(shown.trailing, window.trailing)
        self.assertIn("2026-11", shown.visible)
        self.assertIn("2026-12", shown.visible)


class AggregationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.loaded = _sample()
        self.kpis = core_kpis(self.loaded)

    def test_core_burn_splits_personal_business_and_leaves_one_offs_out(self) -> None:
        self.assertEqual(self.kpis.latest_month, "2026-11")
        self.assertEqual(self.kpis.trailing_months, ("2026-08", "2026-09", "2026-10"))
        self.assertAlmostEqual(self.kpis.personal, 3769.21, places=2)
        self.assertAlmostEqual(self.kpis.personal_average, 3133.93, places=2)
        self.assertAlmostEqual(self.kpis.personal_delta(), 635.28, places=2)
        self.assertAlmostEqual(self.kpis.business, 3537.68, places=2)
        self.assertAlmostEqual(self.kpis.business_average, 4591.60, places=2)
        self.assertAlmostEqual(self.kpis.business_delta(), -1053.92, places=2)
        self.assertAlmostEqual(self.kpis.combined, 7306.89, places=2)
        self.assertAlmostEqual(self.kpis.combined_delta(), -418.64, places=2)
        self.assertAlmostEqual(self.kpis.one_offs, 0)
        self.assertAlmostEqual(side_core(self.loaded.mom_summary, "2026-09", SIDE_PERSONAL), 3072.66, places=2)
        self.assertAlmostEqual(
            layer_total(self.loaded.mom_summary, "2026-09", SIDE_PERSONAL, LAYER_ONE_OFF),
            6500,
        )
        self.assertAlmostEqual(
            layer_total(self.loaded.mom_summary, "2026-10", SIDE_BUSINESS, LAYER_ONE_OFF),
            9000,
        )

    def test_business_entities_add_up_to_the_side(self) -> None:
        entities = entity_scorecard(self.loaded, SIDE_BUSINESS)
        november = "2026-11"
        entity_a = entities.loc[entities["Entity"].eq("Entity A") & entities["Line"].eq("Core")].iloc[0]
        entity_b = entities.loc[entities["Entity"].eq("Entity B") & entities["Line"].eq("Core")].iloc[0]
        total = entities.loc[entities["Entity"].eq("All entities") & entities["Line"].eq("Core")].iloc[0]
        self.assertAlmostEqual(float(entity_a[november]), 937.59, places=2)
        self.assertAlmostEqual(float(entity_b[november]), 2600.09, places=2)
        self.assertAlmostEqual(float(total[november]), self.kpis.business, places=2)
        self.assertAlmostEqual(float(total[AVG_COLUMN]), self.kpis.business_average, places=2)

    def test_category_table_has_a_three_month_average_and_a_closed_month_delta(self) -> None:
        personal = category_scorecard(self.loaded, SIDE_PERSONAL, layer=LAYER_VARIABLE)
        dining = personal.loc[personal["Category"].eq("Dining")].iloc[0]
        self.assertAlmostEqual(float(dining["2026-11"]), 1647.44, places=2)
        self.assertAlmostEqual(float(dining[AVG_COLUMN]), 951.15, places=2)
        self.assertAlmostEqual(float(dining[MOM_COLUMN]), 1647.44 - 887.36, places=2)
        self.assertAlmostEqual(float(dining[DELTA_COLUMN]), 696.29, places=2)
        opened = category_scorecard(
            self.loaded,
            SIDE_PERSONAL,
            layer=LAYER_VARIABLE,
            show_low_coverage=True,
            show_partial_mtd=True,
        )
        dining_open = opened.loc[opened["Category"].eq("Dining")].iloc[0]
        self.assertAlmostEqual(float(dining_open[MOM_COLUMN]), float(dining[MOM_COLUMN]))
        self.assertAlmostEqual(float(dining_open[AVG_COLUMN]), float(dining[AVG_COLUMN]))
        self.assertAlmostEqual(float(dining_open["2026-12 · month to date"]), 400.55, places=2)
        business = category_scorecard(
            self.loaded,
            SIDE_BUSINESS,
            layer=LAYER_FIXED,
            entity="Entity A",
        )
        software = business.loc[business["Category"].eq("Software & Hosting")].iloc[0]
        self.assertAlmostEqual(float(software["2026-11"]), 716.99, places=2)
        self.assertAlmostEqual(float(software[AVG_COLUMN]), 520.73, places=2)
        self.assertNotIn("Entity B", set(business["Entity"]))

    def test_chart_hides_incomplete_months_until_asked(self) -> None:
        frame = burn_frame(self.loaded)
        self.assertEqual(set(frame["Month"]), {"2026-07", "2026-08", "2026-09", "2026-10", "2026-11"})
        self.assertEqual(
            set(frame["Series"]),
            {"Personal Fixed", "Personal Variable", "Business Fixed", "Business Variable"},
        )
        shown = burn_frame(
            self.loaded,
            show_low_coverage=True,
            show_partial_mtd=True,
            include_one_offs=True,
        )
        self.assertIn("2026-06", set(shown["Month"]))
        self.assertIn("2026-12", set(shown["Month"]))
        self.assertIn("Personal One-Off", set(shown["Series"]))
        june = shown.loc[shown["Month"].eq("2026-06") & shown["Series"].eq("Personal Fixed"), "Amount"]
        self.assertAlmostEqual(float(june.iloc[0]), 919.58, places=2)
        low = shown.loc[shown["Month"].eq("2026-06"), "MonthLabel"].iloc[0]
        self.assertIn("low coverage", low)
        chart = burn_chart(frame)
        self.assertIsNotNone(chart)
        assert chart is not None
        spec = chart.to_dict(validate=True)
        blob = str(spec)
        self.assertIn("Personal Fixed", blob)
        self.assertIn("Business Variable", blob)
        self.assertNotIn("2026-06", blob)
        self.assertIsNone(burn_chart(frame.iloc[0:0]))

    def test_top_movers_split_increases_and_decreases(self) -> None:
        personal_up, personal_down = mover_tables(self.loaded.top_movers, SIDE_PERSONAL)
        business_up, business_down = mover_tables(self.loaded.top_movers, SIDE_BUSINESS)
        self.assertEqual(list(personal_up["Category"]), ["Dining", "Shopping"])
        self.assertAlmostEqual(float(personal_up.iloc[0]["Difference"]), 696.29, places=2)
        self.assertAlmostEqual(float(personal_up.iloc[0]["Vs 3-mo"]), 73.2, places=1)
        self.assertEqual(list(personal_down["Category"]), ["Travel"])
        self.assertLess(float(personal_down.iloc[0]["Difference"]), 0)
        self.assertEqual(business_up.iloc[0]["Category"], "Software & Hosting")
        self.assertEqual(business_up.iloc[0]["Entity"], "Entity A")
        self.assertEqual(business_down.iloc[0]["Category"], "Repairs & Maintenance")
        self.assertAlmostEqual(float(business_down.iloc[0]["Difference"]), -1408.19, places=2)

    def test_variable_target_defaults_to_the_three_month_average(self) -> None:
        latest, average = variable_baseline(self.loaded, SIDE_PERSONAL)
        self.assertAlmostEqual(latest, 2847.35, places=2)
        self.assertAlmostEqual(average, 2208.24, places=2)
        spec = slider_spec(latest, average)
        self.assertEqual(spec.default, round(average))
        self.assertLessEqual(spec.default, spec.maximum)
        monthly, annual = savings_from_target(latest, average)
        self.assertAlmostEqual(monthly, latest - average, places=2)
        self.assertAlmostEqual(annual, monthly * 12, places=2)
        self.assertGreater(monthly, 0)
        business_latest, business_average = variable_baseline(self.loaded, SIDE_BUSINESS)
        business_monthly, _ = savings_from_target(business_latest, business_average)
        self.assertLess(business_monthly, 0)

    def test_audits_sort_split_and_label_coverage(self) -> None:
        recurring = recurring_view(self.loaded.recurring_audit)
        self.assertEqual(recurring.iloc[0]["Merchant"], "Sample Mgmt")
        self.assertAlmostEqual(float(recurring.iloc[0]["Annualized"]), 17643.16, places=2)
        self.assertGreaterEqual(float(recurring.iloc[0]["Annualized"]), float(recurring.iloc[-1]["Annualized"]))
        personal = recurring_view(self.loaded.recurring_audit, SIDE_PERSONAL)
        self.assertTrue((personal["Side"] == SIDE_PERSONAL).all())
        self.assertNotIn(SIDE_BUSINESS, set(personal["Side"]))
        included, excluded = split_checking(self.loaded.checking_summary)
        self.assertTrue(excluded["category"].map(lambda value: str(value).startswith("[excluded]")).all())
        self.assertFalse(included["category"].map(lambda value: str(value).startswith("[excluded]")).any())
        november = included.loc[included["month"].eq("2026-11"), "amount"]
        self.assertAlmostEqual(float(november.sum()), 516.38, places=2)
        oneoffs = oneoffs_view(self.loaded.oneoffs_log)
        self.assertEqual(list(oneoffs["Category"]), ["Property Tax", "Wedding Expense"])
        status = status_view(self.loaded.month_status)
        self.assertIn("Low coverage (understated)", set(status["Status"]))
        self.assertIn("Month to date (partial)", set(status["Status"]))
        self.assertIn("Complete", set(status["Status"]))


class RenderTests(unittest.TestCase):
    def test_sample_page_shows_the_banner_and_the_closed_month(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import cf2 as cf2_mod

        loaded = _sample()
        kpis = core_kpis(loaded)
        secret = cf2_mod.RENDER_CF2_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_CF2_CSV", None)
os.environ.pop("FINANCE_CF2_CSV_GZ", None)
import kirbancials.cf2 as cf2
cf2.RENDER_CF2_CSV = Path("/tmp/cf2-no-secret.csv")
cf2.render_cf2()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
        finally:
            cf2_mod.RENDER_CF2_CSV = secret
        self.assertEqual(list(app.exception), [])
        self.assertIn(SAMPLE_BANNER, [node.value for node in app.warning])
        self.assertEqual(
            [metric.label for metric in app.metric[:4]],
            ["Personal core burn", "Business core burn", "Combined core burn", "One-offs"],
        )
        self.assertEqual(app.metric[0].value, format_money(kpis.personal))
        self.assertEqual(app.metric[0].delta, format_money(kpis.personal_delta()))
        self.assertEqual(app.metric[0].delta_description, DELTA_COLUMN)
        self.assertEqual(app.metric[1].value, format_money(kpis.business))
        self.assertEqual(app.metric[1].delta, format_money(kpis.business_delta()))
        self.assertEqual(app.metric[1].delta_description, DELTA_COLUMN)
        self.assertEqual(app.metric[2].value, format_money(kpis.combined))
        self.assertEqual(app.metric[2].delta_description, DELTA_COLUMN)
        self.assertEqual(app.metric[3].value, format_money(0))
        self.assertEqual(app.metric[3].delta, "Kept out of core burn")
        self.assertEqual(app.metric[3].delta_description, "")
        markup = "\n".join(node.value for node in app.html)
        self.assertIn(KPI_COMPARISON_STYLE.strip(), markup)
        self.assertIn("font-size: 1.125rem", markup)
        self.assertIn("stMetricDeltaDescription", markup)
        score = app.dataframe[0].value
        self.assertIn("Personal · Core", score["Line"].tolist())
        self.assertIn("Business · One-offs", score["Line"].tolist())
        self.assertNotIn("2026-06 · low coverage", score.columns)
        self.assertNotIn("2026-12 · month to date", score.columns)
        self.assertIn("2026-11", score.columns)
        self.assertEqual(
            [node.value for node in app.subheader],
            [
                "Month-over-month burn",
                "Burn scorecard",
                "Personal and business",
                "Top movers",
                "Variable spend target",
            ],
        )
        self.assertEqual([tab.label for tab in app.tabs], ["Personal", "Business"])
        self.assertEqual(
            [item.label for item in app.expander],
            [
                "Recurring cost audit",
                "Checking Outflows (BOA 9554)",
                "One-offs excluded from core burn",
                "Data coverage and notes",
            ],
        )
        toggles = {item.label: item.value for item in app.toggle}
        self.assertFalse(toggles["Show low-coverage months"])
        self.assertFalse(toggles["Show month-to-date"])
        self.assertFalse(toggles["Include one-offs in the chart"])
        self.assertEqual(app.slider[0].value, 2208)
        captions = "\n".join(node.value for node in app.caption)
        self.assertIn("fixed plus variable", captions.casefold())
        self.assertIn("low-coverage", captions.casefold())
        self.assertIn("bundled sample data", captions)
        self.assertNotIn(SENTINEL, captions)

    def test_nothing_configured_shows_only_the_note(self) -> None:
        from streamlit.testing.v1 import AppTest

        from kirbancials import cf2 as cf2_mod

        sample, secret = cf2_mod.SAMPLE_CF2, cf2_mod.RENDER_CF2_CSV
        script = """
import os
from pathlib import Path
os.environ.pop("FINANCE_CF2_CSV", None)
os.environ.pop("FINANCE_CF2_CSV_GZ", None)
import kirbancials.cf2 as cf2
cf2.SAMPLE_CF2 = Path("/tmp/cf2-no-sample.csv")
cf2.RENDER_CF2_CSV = Path("/tmp/cf2-no-secret.csv")
cf2.render_cf2()
"""
        try:
            app = AppTest.from_string(script, default_timeout=60).run()
        finally:
            cf2_mod.SAMPLE_CF2 = sample
            cf2_mod.RENDER_CF2_CSV = secret
        self.assertEqual(list(app.exception), [])
        self.assertEqual([node.value for node in app.info], [NO_CF2])
        self.assertEqual(list(app.metric), [])
        self.assertNotIn(SAMPLE_BANNER, [node.value for node in app.warning])


class NavigationTests(unittest.TestCase):
    def test_cf2_follows_cf_planning_and_login_covers_it(self) -> None:
        text = (ROOT / "app.py").read_text(encoding="utf-8")
        pages = [line for line in text.splitlines() if "st.Page(" in line]
        self.assertIn("cf_planning.py", pages[5])
        self.assertIn("cf2.py", pages[6])
        self.assertIn('title="CF Analysis"', pages[6])
        self.assertIn('url_path="cf2"', pages[6])
        self.assertNotIn("default=True", pages[6])
        self.assertIn("recurring.py", pages[7])
        self.assertIn("vwh_pl.py", pages[8])
        sidebar = text.split("with st.sidebar:", 1)[1]
        links = [line for line in sidebar.splitlines() if "st.page_link" in line]
        self.assertIn("cf_planning.py", links[5])
        self.assertIn("cf2.py", links[6])
        self.assertIn('label="CF Analysis"', links[6])
        self.assertLess(text.index("require_login()"), text.index("navigation.run()"))
        view = (ROOT / "views" / "cf2.py").read_text(encoding="utf-8")
        self.assertIn('render_page_title("CF Analysis")', view)
        self.assertIn("render_cf2", view)
        self.assertNotIn("require_login", view)
        self.assertNotIn("APP_PASSWORD", view)
        self.assertNotIn("<style>", view)
        self.assertEqual(CF2_PAGE, "views/cf2.py")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("FINANCE_CF2_CSV_GZ", readme)
        self.assertIn("CF2_TABLE,", readme)
        self.assertIn("Do not commit the live file", readme)
