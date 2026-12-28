"""Tests for the shared analytics module.

Seams under test: the public functions in analytics.py —
calculate_usage, calculate_teammates, calculate_loadout, and
calculate_pooled_usage — plus the usage.py re-export seam that keeps
CLI imports green.
"""

import unittest

import analytics
import usage

from analytics import (
    calculate_loadout,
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


class LoadoutAnalyticsTests(unittest.TestCase):
    """calculate_loadout in analytics.py: each attribute gives every
    usable sheet containing the target exactly one slice, sheets not
    reporting the attribute stay out of that attribute's denominator,
    the five neutral natures collapse into one statistical slice while
    its reported subrows keep the exact natures, and reported values
    count as-is — garbage included."""

    STANDINGS = [
        {
            "placing": 1,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "item": "Focus Sash",
                    "ability": "Technician",
                    "nature": "Jolly",
                },
                {
                    "id": "garchomp",
                    "name": "Garchomp",
                    "item": "Choice Band",
                    "ability": "Sand Veil",
                    "nature": "Adamant",
                },
            ],
        },
        {
            "placing": 2,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "item": "Focus Sash",
                    "ability": "Technician",
                    "nature": "Hardy",
                },
            ],
        },
        {
            "placing": 3,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "item": "Leftovers",
                    "nature": "Docile",
                },
            ],
        },
        {"placing": 4, "decklist": [{"id": "garchomp", "name": "Garchomp"}]},
        {"placing": 5},
    ]

    def test_item_spread_divides_by_reporting_sheets(self):
        sheets_with_target, sheets_reporting, rows = calculate_loadout(
            self.STANDINGS, "sneasler", "item"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (3, 3))
        self.assertEqual(
            rows,
            [
                {"value": "Focus Sash", "sheets_with_value": 2, "share_pct": 66.67},
                {"value": "Leftovers", "sheets_with_value": 1, "share_pct": 33.33},
            ],
        )

    def test_slice_row_schema_is_pinned(self):
        _, _, rows = calculate_loadout(self.STANDINGS, "sneasler", "item")
        self.assertEqual(set(rows[0]), {"value", "sheets_with_value", "share_pct"})

    def test_ability_excludes_non_reporting_sheets_from_denominator(self):
        # The third sneasler sheet reports no ability, so the ability
        # denominator is 2, not the 3 sheets containing the target.
        _, sheets_reporting, rows = calculate_loadout(
            self.STANDINGS, "sneasler", "ability"
        )
        self.assertEqual(sheets_reporting, 2)
        self.assertEqual(
            rows,
            [
                {"value": "Technician", "sheets_with_value": 2, "share_pct": 100.0},
            ],
        )

    def test_neutral_natures_group_into_one_slice(self):
        _, _, rows = calculate_loadout(self.STANDINGS, "sneasler", "nature")
        # Hardy and Docile collapse into the Neutral slice; the exact
        # natures survive as reported subrows, and Jolly stands alone.
        self.assertEqual(
            [
                (row["value"], row["sheets_with_value"], row["share_pct"])
                for row in rows
            ],
            [("Neutral", 2, 66.67), ("Jolly", 1, 33.33)],
        )
        neutral = rows[0]
        self.assertEqual(
            [
                (row["value"], row["sheets_with_value"], row["share_pct"])
                for row in neutral["reported"]
            ],
            [("Docile", 1, 33.33), ("Hardy", 1, 33.33)],
        )
        # Slice shares sum to 100% over the reporting sheets.
        self.assertAlmostEqual(sum(row["share_pct"] for row in rows), 100.0, places=1)

    def test_only_nature_slices_carry_reported_subrows(self):
        _, _, rows = calculate_loadout(self.STANDINGS, "sneasler", "item")
        self.assertNotIn("reported", rows[0])

    def test_garbage_values_count_as_is(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "item": "x", "ability": "", "nature": "hardy"},
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {"id": "sneasler", "item": None, "ability": 42, "nature": "   "},
                ],
            },
            {
                "placing": 3,
                "decklist": [
                    {"id": "sneasler", "item": "Focus Sash", "nature": "Hardy"},
                ],
            },
        ]
        # Blank, None, and non-string values stay out of the denominator;
        # "x" and lowercase "hardy" count as their own slices.
        _, sheets_reporting, rows = calculate_loadout(standings, "sneasler", "item")
        self.assertEqual(sheets_reporting, 2)
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Focus Sash", 1), ("x", 1)],
        )
        _, sheets_reporting, rows = calculate_loadout(standings, "sneasler", "ability")
        self.assertEqual((sheets_reporting, rows), (0, []))
        _, sheets_reporting, rows = calculate_loadout(standings, "sneasler", "nature")
        self.assertEqual(sheets_reporting, 2)
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Neutral", 1), ("hardy", 1)],
        )

    def test_top_cut_limits_cohort(self):
        sheets_with_target, sheets_reporting, rows = calculate_loadout(
            self.STANDINGS, "sneasler", "item", top_cut=2
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (2, 2))
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Focus Sash", 2)],
        )

    def test_target_absent_returns_empty(self):
        self.assertEqual(
            calculate_loadout(self.STANDINGS, "mew", "item"), (0, 0, [])
        )

    def test_duplicate_target_slots_count_first_slot_only(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "item": "Focus Sash"},
                    {"id": "sneasler", "item": "Leftovers"},
                ],
            },
        ]
        sheets_with_target, sheets_reporting, rows = calculate_loadout(
            standings, "sneasler", "item"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (1, 1))
        self.assertEqual(
            rows,
            [{"value": "Focus Sash", "sheets_with_value": 1, "share_pct": 100.0}],
        )

    def test_invalid_standings_raises(self):
        with self.assertRaises(ValueError):
            calculate_loadout("not a list", "sneasler", "item")

    def test_unknown_attribute_raises(self):
        with self.assertRaises(ValueError):
            calculate_loadout(self.STANDINGS, "sneasler", "move")


class UsageReExportTests(unittest.TestCase):
    """The CLI seam: usage.py re-exports the shared analytics functions,
    so existing imports (from usage import calculate_usage, ...) keep
    resolving to the same objects the CLI and dashboard share."""

    def test_usage_reexports_calculate_usage(self):
        self.assertIs(usage.calculate_usage, analytics.calculate_usage)

    def test_usage_reexports_calculate_teammates(self):
        self.assertIs(usage.calculate_teammates, analytics.calculate_teammates)

    def test_usage_reexports_calculate_loadout(self):
        self.assertIs(usage.calculate_loadout, analytics.calculate_loadout)


if __name__ == "__main__":
    unittest.main()
