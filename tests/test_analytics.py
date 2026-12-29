"""Tests for the shared analytics module.

Seams under test: the public functions in analytics.py —
calculate_usage, calculate_teammates, calculate_loadout,
calculate_move_spread, calculate_sets, and calculate_pooled_usage —
plus the usage.py re-export seam that keeps CLI imports green.
"""

import unittest

import analytics
import usage

from analytics import (
    calculate_loadout,
    calculate_move_spread,
    calculate_pooled_usage,
    calculate_sets,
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
    count as-is after stripping surrounding whitespace — garbage
    included."""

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

    def test_padded_values_join_their_unpadded_slices(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": " Focus Sash ",
                        # A padded neutral nature collapses like its
                        # unpadded form.
                        "nature": " Docile",
                    },
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": "Focus Sash",
                        "nature": "Jolly",
                    },
                ],
            },
        ]
        _, sheets_reporting, rows = calculate_loadout(standings, "sneasler", "item")
        self.assertEqual(sheets_reporting, 2)
        self.assertEqual(
            rows,
            [{"value": "Focus Sash", "sheets_with_value": 2, "share_pct": 100.0}],
        )
        _, sheets_reporting, rows = calculate_loadout(standings, "sneasler", "nature")
        self.assertEqual(sheets_reporting, 2)
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Jolly", 1), ("Neutral", 1)],
        )
        # The neutral subrow keeps the exact nature, stripped.
        self.assertEqual(rows[1]["reported"][0]["value"], "Docile")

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


class MoveSpreadAnalyticsTests(unittest.TestCase):
    """calculate_move_spread in analytics.py: move counting is
    membership-based — every usable sheet containing the target
    contributes each distinct move it reports, so shares can sum past
    100%; sheets not reporting any move stay out of the denominator,
    which the spread states as its own sample size, and surrounding
    whitespace is stripped from reported moves."""

    STANDINGS = [
        {
            "placing": 1,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "attacks": ["Fake Out", "Dire Claw", "Tera Blast", "Wave Crash"],
                },
                {"id": "garchomp", "name": "Garchomp", "attacks": ["Earthquake"]},
            ],
        },
        {
            "placing": 2,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "attacks": ["Wave Crash", "Tera Blast", "Dire Claw", "Fake Out"],
                },
            ],
        },
        {
            "placing": 3,
            "decklist": [
                {"id": "sneasler", "name": "Sneasler"},
            ],
        },
        {"placing": 4},
    ]

    def test_membership_counting_divides_by_reporting_sheets(self):
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            self.STANDINGS, "sneasler"
        )
        # Three usable sneasler sheets; the third reports no attacks, so
        # the denominator is 2. Move order on a sheet is irrelevant.
        self.assertEqual((sheets_with_target, sheets_reporting), (3, 2))
        self.assertEqual(
            rows,
            [
                {"value": "Dire Claw", "sheets_with_value": 2, "share_pct": 100.0},
                {"value": "Fake Out", "sheets_with_value": 2, "share_pct": 100.0},
                {"value": "Tera Blast", "sheets_with_value": 2, "share_pct": 100.0},
                {"value": "Wave Crash", "sheets_with_value": 2, "share_pct": 100.0},
            ],
        )

    def test_shares_may_sum_past_100_percent(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "attacks": ["Fake Out", "Dire Claw"]},
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {"id": "sneasler", "attacks": ["Dire Claw", "Tera Blast"]},
                ],
            },
        ]
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            standings, "sneasler"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (2, 2))
        self.assertEqual(
            rows,
            [
                {"value": "Dire Claw", "sheets_with_value": 2, "share_pct": 100.0},
                {"value": "Fake Out", "sheets_with_value": 1, "share_pct": 50.0},
                {"value": "Tera Blast", "sheets_with_value": 1, "share_pct": 50.0},
            ],
        )
        # Membership-based: the shares sum to 200%, which is expected.
        self.assertEqual(sum(row["share_pct"] for row in rows), 200.0)

    def test_duplicate_moves_count_once_per_sheet(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {
                        "id": "sneasler",
                        "attacks": ["Fake Out", "Fake Out", "Dire Claw"],
                    },
                ],
            },
        ]
        _, sheets_reporting, rows = calculate_move_spread(standings, "sneasler")
        self.assertEqual(sheets_reporting, 1)
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Dire Claw", 1), ("Fake Out", 1)],
        )

    def test_unreported_moves_stay_out_of_denominator(self):
        # A sheet with attacks=[] and a sheet with no attacks key report
        # no moves; only the first sheet counts in the denominator.
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "attacks": ["Fake Out"]},
                ],
            },
            {"placing": 2, "decklist": [{"id": "sneasler", "attacks": []}]},
            {"placing": 3, "decklist": [{"id": "sneasler"}]},
        ]
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            standings, "sneasler"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (3, 1))
        self.assertEqual(
            rows,
            [
                {
                    "value": "Fake Out",
                    "sheets_with_value": 1,
                    "share_pct": 100.0,
                }
            ],
        )

    def test_non_list_or_garbage_attacks_are_ignored(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    # A bare string is not a move list.
                    {"id": "sneasler", "attacks": "Fake Out"},
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    # Blank, non-string, and None entries are not moves.
                    {
                        "id": "sneasler",
                        "attacks": ["", "  ", 42, None, "Fake Out"],
                    },
                ],
            },
            {
                "placing": 3,
                "decklist": [
                    # A sheet whose entries are all garbage reports nothing.
                    {"id": "sneasler", "attacks": ["", None]},
                ],
            },
        ]
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            standings, "sneasler"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (3, 1))
        self.assertEqual(
            rows,
            [
                {
                    "value": "Fake Out",
                    "sheets_with_value": 1,
                    "share_pct": 100.0,
                }
            ],
        )

    def test_row_schema_is_pinned(self):
        _, _, rows = calculate_move_spread(self.STANDINGS, "sneasler")
        self.assertEqual(set(rows[0]), {"value", "sheets_with_value", "share_pct"})

    def test_padded_moves_join_their_unpadded_slices(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {
                        "id": "sneasler",
                        "attacks": [" Fake Out ", "Dire Claw"],
                    },
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {
                        "id": "sneasler",
                        "attacks": ["Fake Out", "Dire Claw"],
                    },
                ],
            },
        ]
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            standings, "sneasler"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (2, 2))
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Dire Claw", 2), ("Fake Out", 2)],
        )

    def test_top_cut_limits_cohort(self):
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            self.STANDINGS, "sneasler", top_cut=2
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (2, 2))
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row["sheets_with_value"] == 2 for row in rows))

    def test_target_absent_returns_empty(self):
        self.assertEqual(calculate_move_spread(self.STANDINGS, "mew"), (0, 0, []))

    def test_duplicate_target_slots_count_first_slot_only(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "attacks": ["Fake Out"]},
                    {"id": "sneasler", "attacks": ["Dire Claw"]},
                ],
            },
        ]
        sheets_with_target, sheets_reporting, rows = calculate_move_spread(
            standings, "sneasler"
        )
        self.assertEqual((sheets_with_target, sheets_reporting), (1, 1))
        self.assertEqual(
            rows,
            [
                {
                    "value": "Fake Out",
                    "sheets_with_value": 1,
                    "share_pct": 100.0,
                }
            ],
        )

    def test_invalid_standings_raises(self):
        with self.assertRaises(ValueError):
            calculate_move_spread("not a list", "sneasler")


class SetAnalyticsTests(unittest.TestCase):
    """calculate_sets in analytics.py: a set is the target species plus
    its Item, Ability, Nature, and four Moves; set identity ignores
    reported move order, the five neutral natures collapse into one
    identity, reported components are stripped of surrounding
    whitespace, and every usable sheet containing the target contributes
    exactly one set, so popularity is its share of the target's Usable
    sheets and the shares sum to 100%."""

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
                    "attacks": ["Fake Out", "Dire Claw", "Tera Blast", "Wave Crash"],
                },
                {"id": "garchomp", "name": "Garchomp"},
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
                    "nature": "Jolly",
                    "attacks": ["Wave Crash", "Fake Out", "Dire Claw", "Tera Blast"],
                },
            ],
        },
        {
            "placing": 3,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "item": "Focus Sash",
                    "ability": "Technician",
                    "nature": "Hardy",
                    "attacks": ["Fake Out", "Dire Claw", "Tera Blast", "Wave Crash"],
                },
            ],
        },
        {"placing": 4},
    ]

    def test_set_identity_ignores_move_order(self):
        # The first two sheets differ only in reported move order: they
        # are one set, not two. The third sheet's Hardy nature collapses
        # into the Neutral identity, making it a second set.
        sheets_with_target, rows = calculate_sets(self.STANDINGS, "sneasler")
        self.assertEqual(sheets_with_target, 3)
        self.assertEqual(
            rows,
            [
                {
                    "item": "Focus Sash",
                    "ability": "Technician",
                    "nature": "Jolly",
                    "moves": ["Dire Claw", "Fake Out", "Tera Blast", "Wave Crash"],
                    "sheets_with_set": 2,
                    "share_pct": 66.67,
                },
                {
                    "item": "Focus Sash",
                    "ability": "Technician",
                    "nature": "Neutral",
                    "moves": ["Dire Claw", "Fake Out", "Tera Blast", "Wave Crash"],
                    "sheets_with_set": 1,
                    "share_pct": 33.33,
                },
            ],
        )

    def test_neutral_natures_collapse_within_set_identity(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": "Focus Sash",
                        "ability": "Technician",
                        "nature": "Hardy",
                        "attacks": ["Fake Out", "Dire Claw", "Tera Blast", "Wave Crash"],
                    },
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": "Focus Sash",
                        "ability": "Technician",
                        "nature": "Docile",
                        "attacks": ["Fake Out", "Dire Claw", "Tera Blast", "Wave Crash"],
                    },
                ],
            },
        ]
        sheets_with_target, rows = calculate_sets(standings, "sneasler")
        self.assertEqual(sheets_with_target, 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nature"], "Neutral")
        self.assertEqual(rows[0]["sheets_with_set"], 2)
        self.assertEqual(rows[0]["share_pct"], 100.0)

    def test_unreported_components_form_their_own_identity(self):
        # A bare sheet (no item, ability, nature, or moves) is one set;
        # it is distinct from every set with reported components.
        standings = [
            {"placing": 1, "decklist": [{"id": "sneasler"}]},
            {"placing": 2, "decklist": [{"id": "sneasler"}]},
            {
                "placing": 3,
                "decklist": [
                    {"id": "sneasler", "item": "Focus Sash", "attacks": ["Fake Out"]},
                ],
            },
        ]
        sheets_with_target, rows = calculate_sets(standings, "sneasler")
        self.assertEqual(sheets_with_target, 3)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["sheets_with_set"], 2)
        self.assertIsNone(rows[0]["item"])
        self.assertIsNone(rows[0]["ability"])
        self.assertIsNone(rows[0]["nature"])
        self.assertEqual(rows[0]["moves"], [])
        self.assertEqual(rows[1]["sheets_with_set"], 1)
        self.assertEqual(rows[1]["item"], "Focus Sash")

    def test_denominator_is_sheets_with_target(self):
        # Every usable sheet containing the target contributes exactly
        # one set, so the shares sum to 100% over sheets_with_target.
        _, rows = calculate_sets(self.STANDINGS, "sneasler")
        self.assertAlmostEqual(sum(row["share_pct"] for row in rows), 100.0, places=1)

    def test_row_schema_is_pinned(self):
        _, rows = calculate_sets(self.STANDINGS, "sneasler")
        self.assertEqual(
            set(rows[0]),
            {"item", "ability", "nature", "moves", "sheets_with_set", "share_pct"},
        )

    def test_ties_break_by_components_ascending(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "item": "Focus Sash", "nature": "Jolly"},
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {"id": "sneasler", "item": "Leftovers", "nature": "Jolly"},
                ],
            },
        ]
        _, rows = calculate_sets(standings, "sneasler")
        self.assertEqual([row["item"] for row in rows], ["Focus Sash", "Leftovers"])

    def test_garbage_values_count_as_is(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": "x",
                        "ability": 42,
                        "nature": "   ",
                        "attacks": ["Fake Out"],
                    },
                ],
            },
        ]
        _, rows = calculate_sets(standings, "sneasler")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item"], "x")
        self.assertIsNone(rows[0]["ability"])
        self.assertIsNone(rows[0]["nature"])

    def test_padded_components_join_their_unpadded_set(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": " Focus Sash ",
                        "ability": "Technician",
                        "nature": " Jolly ",
                        "attacks": [" Fake Out ", "Dire Claw"],
                    },
                ],
            },
            {
                "placing": 2,
                "decklist": [
                    {
                        "id": "sneasler",
                        "item": "Focus Sash",
                        "ability": "Technician",
                        "nature": "Jolly",
                        "attacks": ["Dire Claw", "Fake Out"],
                    },
                ],
            },
        ]
        sheets_with_target, rows = calculate_sets(standings, "sneasler")
        # Padded components and move order do not split the identity.
        self.assertEqual(sheets_with_target, 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sheets_with_set"], 2)
        self.assertEqual(rows[0]["moves"], ["Dire Claw", "Fake Out"])

    def test_top_cut_limits_cohort(self):
        sheets_with_target, rows = calculate_sets(
            self.STANDINGS, "sneasler", top_cut=1
        )
        self.assertEqual(sheets_with_target, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nature"], "Jolly")
        self.assertEqual(rows[0]["share_pct"], 100.0)

    def test_target_absent_returns_empty(self):
        self.assertEqual(calculate_sets(self.STANDINGS, "mew"), (0, []))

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
        sheets_with_target, rows = calculate_sets(standings, "sneasler")
        self.assertEqual(sheets_with_target, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item"], "Focus Sash")

    def test_invalid_standings_raises(self):
        with self.assertRaises(ValueError):
            calculate_sets("not a list", "sneasler")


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

    def test_usage_reexports_calculate_move_spread(self):
        self.assertIs(
            usage.calculate_move_spread, analytics.calculate_move_spread
        )

    def test_usage_reexports_calculate_sets(self):
        self.assertIs(usage.calculate_sets, analytics.calculate_sets)


if __name__ == "__main__":
    unittest.main()
