"""Parity tests for the dashboard's data layer.

Seams under test: the dashboard-facing functions in usage.py
(pooled_usage_for_events, teammates_from_store, loadout_from_store)
and the storage helpers they lean on (list_event_ids), driven by the
same fixtures the selection tests use. The Streamlit presentation in app.py is
manual-tested; these tests assert the data the dashboard shows
matches the CLI for the same selection, per the MVP design in issue
#8. The fetch_* network seams stay untested offline, matching the
existing convention.
"""

import tempfile
import unittest
from pathlib import Path

from analytics import LOADOUT_ATTRIBUTES, calculate_loadout, calculate_teammates
from storage import get_standings, init_db, ingest_event, list_event_ids
from usage import (
    loadout_from_store,
    pooled_usage_for_events,
    select_events,
    teammates_from_store,
)
from tests.test_import import _FakeFetchers, _load_fixtures


class DashboardParityTests(unittest.TestCase):
    """The dashboard's data functions return the same rows the CLI's
    selection path returns for the same stored selection."""

    def setUp(self):
        self.tournaments, self.standings = _load_fixtures()
        self.fetchers = _FakeFetchers(self.tournaments, self.standings)
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        self.summary = select_events(
            regulation="M-D",
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            periods_fetcher=self.fetchers.periods,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
        )
        self.conn = init_db(self.db_path)

    def tearDown(self):
        self.conn.close()
        self.db_path.unlink()

    def _ids_for(self, *names):
        return [entry["id"] for entry in self.tournaments if entry["name"] in names]

    def test_full_regulation_matches_the_cli_summary(self):
        # The dashboard's default selection (every event in the
        # regulation) must equal what the CLI's --regulation M-D prints.
        ids = list_event_ids(self.conn, regulation="M-D")
        eligible, sheets, rows = pooled_usage_for_events(self.conn, ids)
        self.assertEqual(
            (eligible, sheets),
            (self.summary["eligible_entries"], self.summary["usable_sheets"]),
        )
        self.assertEqual(rows, self.summary["rows"])

    def test_event_subset_matches_a_named_selection(self):
        # Narrowing to two events must equal the CLI's --events run for
        # the same two names, and must be a smaller pool than the full
        # regulation.
        names = ["Chaos League Sunday Slam #121 (M-D)", "Pokestoppable #13 (M-D)"]
        subset_summary = select_events(
            names=names,
            regulation="M-D",
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            periods_fetcher=self.fetchers.periods,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
        )
        ids = self._ids_for(*names)
        eligible, sheets, rows = pooled_usage_for_events(self.conn, ids)
        self.assertEqual(rows, subset_summary["rows"])
        self.assertEqual(
            (eligible, sheets),
            (subset_summary["eligible_entries"], subset_summary["usable_sheets"]),
        )
        self.assertLess(sheets, self.summary["usable_sheets"])

    def test_top_cut_matches_the_cli(self):
        # Any cut applies per entry across events on both sides: with no
        # cut the fixture pools 10 entries and 7 usable sheets; with a
        # top-1 cut, the three first-place finishers pool to 3 and 3.
        ids = list_event_ids(self.conn, regulation="M-D")
        eligible, sheets, _ = pooled_usage_for_events(self.conn, ids, top_cut=8)
        self.assertEqual((eligible, sheets), (10, 7))
        eligible, sheets, rows = pooled_usage_for_events(self.conn, ids, top_cut=1)
        self.assertEqual((eligible, sheets), (3, 3))
        self.assertEqual([row["pokemon_id"] for row in rows], ["rillaboom", "sneasler"])

    def test_teammates_match_calculate_teammates(self):
        # The teammate panel delegates to the same analytics the CLI's
        # --teammates flag uses, over the same stored sheets.
        ids = list_event_ids(self.conn, regulation="M-D")
        flat = [
            entry for event_id in ids for entry in get_standings(self.conn, event_id)
        ]
        expected_target, expected_rows = calculate_teammates(flat, "sneasler")
        target, rows = teammates_from_store(self.conn, ids, "sneasler")
        self.assertEqual((target, rows), (expected_target, expected_rows))
        # Worked example from the fixture: Sneasler appears on 4 of the
        # 7 pooled sheets; its teammates are Rillaboom and Garchomp,
        # each on 1 of those 4 (25.0).
        self.assertEqual(target, 4)
        by_id = {row["pokemon_id"]: row for row in rows}
        self.assertEqual(by_id["garchomp"]["teams_with_teammate"], 1)
        self.assertEqual(by_id["garchomp"]["teammate_pct"], 25.0)
        self.assertEqual(by_id["rillaboom"]["teams_with_teammate"], 1)

    def test_empty_selection_pools_nothing(self):
        eligible, sheets, rows = pooled_usage_for_events(self.conn, [])
        self.assertEqual((eligible, sheets, rows), (0, 0, []))


class LoadoutStoreTests(unittest.TestCase):
    """The loadout seam for the dashboard: loadout_from_store flattens
    the stored events and delegates to analytics.calculate_loadout, so
    the dashboard's loadout panel matches the CLI's --loadout analysis
    for the same sheets. The storage round trip keeps reported values
    verbatim (garbage included) and drops unreported attributes, so
    both sides exclude the same sheets from each denominator."""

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
        {
            "placing": 4,
            "decklist": [
                {
                    "id": "sneasler",
                    "name": "Sneasler",
                    "item": "",
                    "nature": "hardy",
                },
            ],
        },
    ]

    def setUp(self):
        self.conn = init_db(":memory:")
        ingest_event(self.conn, "evt-1", self.STANDINGS, {"name": "Loadout Event"})

    def tearDown(self):
        self.conn.close()

    def test_loadout_matches_calculate_loadout_for_every_attribute(self):
        for attribute in LOADOUT_ATTRIBUTES:
            with self.subTest(attribute=attribute):
                expected = calculate_loadout(self.STANDINGS, "sneasler", attribute)
                actual = loadout_from_store(self.conn, ["evt-1"], "sneasler", attribute)
                self.assertEqual(actual, expected)

    def test_denominators_exclude_missing_attributes_through_the_round_trip(self):
        # Worked example: sneasler sits on all 4 stored sheets; item is
        # reported on 3 (the blank item stays out of the denominator,
        # matching analytics), ability on 2 (sheets 3 and 4 report none),
        # and nature on all 4 (lowercase "hardy" counts as its own slice,
        # not as neutral).
        target, reporting, rows = loadout_from_store(
            self.conn, ["evt-1"], "sneasler", "item"
        )
        self.assertEqual((target, reporting), (4, 3))
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Focus Sash", 2), ("Leftovers", 1)],
        )
        _, reporting, rows = loadout_from_store(
            self.conn, ["evt-1"], "sneasler", "ability"
        )
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Technician", 2)],
        )
        self.assertEqual(reporting, 2)
        _, reporting, rows = loadout_from_store(
            self.conn, ["evt-1"], "sneasler", "nature"
        )
        self.assertEqual(reporting, 4)
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows],
            [("Neutral", 2), ("Jolly", 1), ("hardy", 1)],
        )
        self.assertEqual(
            [(row["value"], row["sheets_with_value"]) for row in rows[0]["reported"]],
            [("Docile", 1), ("Hardy", 1)],
        )

    def test_top_cut_applies_per_entry(self):
        target, reporting, rows = loadout_from_store(
            self.conn, ["evt-1"], "sneasler", "item", top_cut=2
        )
        self.assertEqual((target, reporting), (2, 2))
        self.assertEqual(
            rows,
            [
                {"value": "Focus Sash", "sheets_with_value": 2, "share_pct": 100.0},
            ],
        )


if __name__ == "__main__":
    unittest.main()
