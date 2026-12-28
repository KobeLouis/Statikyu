"""Tests for the shared analytics module.

Seams under test: the public functions in analytics.py —
calculate_usage, calculate_teammates, and calculate_pooled_usage —
plus the usage.py re-export seam that keeps CLI imports green.
"""

import unittest

import analytics
import usage

from analytics import (
    calculate_pooled_usage,
    calculate_teammates,
    calculate_usage,
)


class TeammatesAnalyticsTests(unittest.TestCase):
    """calculate_teammates in analytics.py: teammate percentages divide
    by the usable sheets containing the target, the target itself is
    excluded, and rankings are deterministic."""

    STANDINGS = [
        {
            "placing": 1,
            "decklist": [
                {"id": "sneasler", "name": "Sneasler"},
                {"id": "garchomp", "name": "Garchomp"},
                {"id": "rillaboom", "name": "Rillaboom"},
            ],
        },
        {"placing": 2, "decklist": [{"id": "sneasler", "name": "Sneasler"}, {"id": "garchomp", "name": "Garchomp"}]},
        {"placing": 3},
    ]

    def test_teammates_divides_by_teams_with_target(self):
        teams_with_target, rows = calculate_teammates(self.STANDINGS, "sneasler")
        self.assertEqual(teams_with_target, 2)
        self.assertEqual(len(rows), 2)
        teammates = {row["pokemon_id"]: row for row in rows}
        self.assertEqual(teammates["garchomp"]["teams_with_teammate"], 2)
        self.assertEqual(teammates["garchomp"]["teammate_pct"], 100.0)
        self.assertEqual(teammates["rillaboom"]["teams_with_teammate"], 1)
        self.assertEqual(teammates["rillaboom"]["teammate_pct"], 50.0)

    def test_teammate_row_schema_is_pinned(self):
        _, rows = calculate_teammates(self.STANDINGS, "sneasler")
        self.assertEqual(
            set(rows[0]),
            {"pokemon_id", "pokemon", "teams_with_teammate", "teammate_pct"},
        )

    def test_teammates_excludes_target_from_list(self):
        _, rows = calculate_teammates(self.STANDINGS, "sneasler")
        ids = [row["pokemon_id"] for row in rows]
        self.assertNotIn("sneasler", ids)

    def test_missing_sheet_teams_do_not_count(self):
        standings = [{"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}]}]
        teams_with_target, rows = calculate_teammates(standings, "sneasler")
        self.assertEqual(teams_with_target, 1)
        self.assertEqual(rows, [])

    def test_top_cut_limits_cohort(self):
        teams_with_target, rows = calculate_teammates(self.STANDINGS, "sneasler", top_cut=1)
        self.assertEqual(teams_with_target, 1)
        self.assertEqual(len(rows), 2)
        teammates = {row["pokemon_id"]: row for row in rows}
        self.assertEqual(teammates["garchomp"]["teammate_pct"], 100.0)
        self.assertEqual(teammates["rillaboom"]["teammate_pct"], 100.0)

    def test_invalid_standings_raises(self):
        with self.assertRaises(ValueError):
            calculate_teammates("not a list", "sneasler")


class UsageAnalyticsTests(unittest.TestCase):
    """calculate_usage in analytics.py: usable sheets are the denominator,
    a species counts at most once per team, and rankings are deterministic
    (count descending, then species_id ascending)."""

    STANDINGS = [
        {
            "placing": 1,
            "decklist": [
                {"id": "sneasler", "name": "Sneasler"},
                {"id": "garchomp", "name": "Garchomp"},
            ],
        },
        {"placing": 2, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
        {"placing": 3},
    ]

    def test_usage_divides_by_usable_sheets(self):
        entries, sheets, rows = calculate_usage(self.STANDINGS)
        self.assertEqual((entries, sheets), (3, 2))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["pokemon_id"], "sneasler")
        self.assertEqual(rows[0]["pokemon"], "Sneasler")
        self.assertEqual(rows[0]["teams_with_pokemon"], 2)
        self.assertEqual(rows[0]["published_sheets"], 2)
        self.assertEqual(rows[0]["usage_pct"], 100.0)
        self.assertEqual(rows[1]["pokemon_id"], "garchomp")
        self.assertEqual(rows[1]["teams_with_pokemon"], 1)
        self.assertEqual(rows[1]["usage_pct"], 50.0)

    def test_missing_sheet_does_not_enter_denominator(self):
        standings = [{"placing": 1, "decklist": []}]
        self.assertEqual(calculate_usage(standings), (1, 0, []))

    def test_duplicate_species_counts_only_once(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "name": "Sneasler"},
                    {"id": "sneasler", "name": "Sneasler"},
                ],
            },
        ]
        _, _, rows = calculate_usage(standings)
        self.assertEqual(rows[0]["teams_with_pokemon"], 1)

    def test_top_cut_limits_cohort(self):
        entries, sheets, rows = calculate_usage(self.STANDINGS, top_cut=1)
        self.assertEqual((entries, sheets), (1, 1))
        # Both species count once on the single usable sheet, so the
        # tiebreaker (species_id ascending) puts garchomp ahead.
        self.assertEqual(rows[0]["pokemon_id"], "garchomp")
        self.assertEqual(rows[0]["usage_pct"], 100.0)
        self.assertEqual(rows[1]["pokemon_id"], "sneasler")
        self.assertEqual(rows[1]["usage_pct"], 100.0)

    def test_invalid_standings_raises(self):
        with self.assertRaises(ValueError):
            calculate_usage("not a list")


class PooledUsageTests(unittest.TestCase):
    """Pooled usage divides species counts by total usable sheets
    across all events, not an average of per-event percentages."""

    def test_pooled_usage_divides_by_total_usable_sheets(self):
        first_event = [
            {"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
            {"placing": 2, "decklist": [{"id": "garchomp", "name": "Garchomp"}]},
        ]
        second_event = [
            {"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
            {"placing": 2},
            {"placing": 3},
        ]
        entries, sheets, rows = calculate_pooled_usage([first_event, second_event])
        self.assertEqual((entries, sheets), (5, 3))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["pokemon_id"], "sneasler")
        self.assertEqual(rows[0]["teams_with_pokemon"], 2)
        self.assertEqual(rows[0]["published_sheets"], 3)
        self.assertEqual(rows[0]["usage_pct"], 66.67)
        self.assertEqual(rows[1]["pokemon_id"], "garchomp")
        self.assertEqual(rows[1]["teams_with_pokemon"], 1)
        self.assertEqual(rows[1]["usage_pct"], 33.33)
        # Averaging the per-event percentages (50.0 and 100.0) would give
        # 75.0, which pooled usage must not produce.
        self.assertNotEqual(rows[0]["usage_pct"], 75.0)


class UsageReExportTests(unittest.TestCase):
    """The CLI seam: usage.py re-exports the shared analytics functions,
    so existing imports (from usage import calculate_usage, ...) keep
    resolving to the same objects the CLI and dashboard share."""

    def test_usage_reexports_calculate_usage(self):
        self.assertIs(usage.calculate_usage, analytics.calculate_usage)

    def test_usage_reexports_calculate_teammates(self):
        self.assertIs(usage.calculate_teammates, analytics.calculate_teammates)


if __name__ == "__main__":
    unittest.main()
