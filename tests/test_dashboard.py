"""Parity and latest-regulation tests for the dashboard's data layer.

Seams under test: the dashboard-facing functions in usage.py
(pooled_usage_for_events, teammates_from_store, latest_regulation) and
the storage helpers they lean on (list_recent_events), driven by the
same fixtures the selection tests use. The Streamlit presentation in
app.py is manual-tested; these tests assert the data the dashboard
shows matches the CLI for the same selection, per the MVP design in
issue #8. The fetch_* network seams stay untested offline, matching
the existing convention.
"""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError

from analytics import calculate_teammates
from storage import get_standings, init_db, ingest_event, list_event_ids
from usage import (
    DEFAULT_REGULATION,
    latest_regulation,
    pooled_usage_for_events,
    select_events,
    teammates_from_store,
)
from tests.test_import import _FakeFetchers, _load_fixtures


class LatestRegulationTests(unittest.TestCase):
    """latest_regulation: the official schedule first, then detection
    over the regulation tokens recent event names carry, then the store
    fallback, then the default. Expected values come from the fixture
    data, not from the implementation."""

    def setUp(self):
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        self.conn = init_db(self.db_path)
        self.tournaments, self.standings = _load_fixtures()
        self.fetchers = _FakeFetchers(self.tournaments, self.standings)

    def tearDown(self):
        self.conn.close()
        self.db_path.unlink()

    def _detect(self, listing):
        """Run latest_regulation against a fake listing, on the test store."""
        return latest_regulation(
            conn=self.conn,
            listing_fetcher=lambda limit: listing,
            periods_fetcher=self.fetchers.periods,
        )

    def test_detects_the_majority_regulation(self):
        # The fixture listing holds three M-D events and one M-C event.
        result = self._detect(self.tournaments)
        self.assertEqual(result["regulation"], "M-D")
        self.assertEqual(result["source"], "detection")
        self.assertIn("3 of 4", result["evidence"])
        # The evidence names the newest M-D event so the UI can show it.
        self.assertIn("Chaos League Sunday Slam #121", result["evidence"])
        self.assertIn("2026-12-13", result["evidence"])

    def test_small_window_uses_every_event(self):
        # Fewer events than the window: all of them count, nothing is
        # padded or skipped (the Q13 rule).
        result = self._detect(self.tournaments[:2])
        self.assertEqual(result["regulation"], "M-D")
        self.assertIn("2 of 2", result["evidence"])

    def test_tie_breaks_toward_the_newer_event(self):
        # The format field is irrelevant: the names carry the tokens.
        listing = [
            {"id": "a", "format": "CUSTOM", "name": "Older Tour (M-D)", "date": "2026-10-01T00:00:00.000Z"},
            {"id": "b", "format": "CUSTOM", "name": "Newer Tour (M-B)", "date": "2026-12-01T00:00:00.000Z"},
        ]
        result = self._detect(listing)
        self.assertEqual(result["regulation"], "M-B")

    def test_single_event_wins_uncontested(self):
        result = self._detect([self.tournaments[3]])  # the fixture's M-C event
        self.assertEqual(result["regulation"], "M-C")
        self.assertIn("1 of 1", result["evidence"])

    def test_events_without_tokens_are_skipped(self):
        # Unnamed events neither vote nor dilute the count.
        listing = [
            {"id": "a", "name": "Champions Collective #22", "date": "2026-12-20T00:00:00.000Z"},
            {"id": "b", "name": "Reg M-D Cup", "date": "2026-12-19T00:00:00.000Z"},
            {"id": "c", "name": "Weekly Practice", "date": "2026-12-18T00:00:00.000Z"},
        ]
        result = self._detect(listing)
        self.assertEqual(result["regulation"], "M-D")
        self.assertIn("1 of 1", result["evidence"])

    def test_name_token_beats_the_format_field(self):
        # Real-world case: "Alpensee Tour (Reg M-D) #88" is filed under
        # format=M-C; the name token wins, and the event beside it that
        # names no regulation is skipped.
        listing = [
            {"id": "a", "format": "M-C", "name": "Alpensee Tour (Reg M-D) #88", "date": "2026-12-14T00:00:00.000Z"},
            {"id": "b", "format": "M-C", "name": "Torneo - Juntada fin de año", "date": "2026-12-20T00:00:00.000Z"},
        ]
        result = self._detect(listing)
        self.assertEqual(result["regulation"], "M-D")
        self.assertIn("1 of 1", result["evidence"])

    def test_empty_listing_falls_back_to_the_newest_stored_event(self):
        select_events(
            regulation="M-D",
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            periods_fetcher=self.fetchers.periods,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
        )
        result = self._detect([])
        self.assertEqual(result["regulation"], "M-D")
        self.assertEqual(result["source"], "stored-event")
        # The newest stored M-D event is Chaos League Sunday Slam #121.
        self.assertIn("Chaos League Sunday Slam #121", result["evidence"])

    def test_stored_event_without_regulation_walks_back(self):
        # The newest stored event carries no regulation; the walk-back
        # finds the next-newest one that does.
        ingest_event(
            self.conn,
            "newest-event",
            [],
            {"name": "Newest", "date": "2026-12-13T00:00:00.000Z"},
        )
        ingest_event(
            self.conn,
            "older-event",
            [],
            {"name": "Older", "date": "2026-11-01T00:00:00.000Z", "regulation": "M-C"},
        )
        result = self._detect([])
        self.assertEqual(result["regulation"], "M-C")
        self.assertEqual(result["source"], "stored-event")
        self.assertIn("Older", result["evidence"])

    def test_empty_store_and_empty_listing_default_to_md(self):
        result = self._detect([])
        self.assertEqual(result["regulation"], DEFAULT_REGULATION)
        self.assertEqual(result["source"], "default")

    def test_network_failure_falls_back_to_the_store(self):
        def broken(limit):
            raise URLError("connection refused")

        result = latest_regulation(
            conn=self.conn,
            listing_fetcher=broken,
            periods_fetcher=self.fetchers.periods,
        )
        self.assertEqual(result["source"], "default")
        self.assertEqual(result["regulation"], DEFAULT_REGULATION)

    def test_malformed_listings_fall_back(self):
        for bad in ("not a list", [{"id": "x"}], [{"format": 7}]):
            result = self._detect(bad)
            self.assertEqual(result["source"], "default", msg=repr(bad))

    def test_schedule_is_the_first_source(self):
        # The official schedule answers "what is current" without asking
        # the listing at all.
        periods = [
            {
                "regulation": "M-D",
                "run": 1,
                "start": datetime(2000, 1, 1, tzinfo=timezone.utc),
                "end": datetime(2099, 12, 31, tzinfo=timezone.utc),
            },
        ]

        def exploding(limit):
            raise AssertionError(
                "the listing must not be fetched when the schedule hits"
            )

        result = latest_regulation(
            conn=self.conn,
            listing_fetcher=exploding,
            periods_fetcher=lambda: periods,
        )
        self.assertEqual(result["regulation"], "M-D")
        self.assertEqual(result["source"], "schedule")
        self.assertIn("Bulbapedia", result["evidence"])

    def test_unreachable_schedule_falls_back_to_detection(self):
        def broken():
            raise URLError("connection refused")

        result = latest_regulation(
            conn=self.conn,
            listing_fetcher=lambda limit: self.tournaments,
            periods_fetcher=broken,
        )
        self.assertEqual(result["regulation"], "M-D")
        self.assertEqual(result["source"], "detection")

    def test_past_the_last_listed_run_falls_through_to_detection(self):
        # All the schedule's runs ended in the past: it has not caught up
        # with the newest regulation, so detection decides.
        periods = [
            {
                "regulation": "M-C",
                "run": 1,
                "start": datetime(2020, 1, 1, tzinfo=timezone.utc),
                "end": datetime(2020, 6, 1, tzinfo=timezone.utc),
            },
        ]
        result = latest_regulation(
            conn=self.conn,
            listing_fetcher=lambda limit: self.tournaments,
            periods_fetcher=lambda: periods,
        )
        self.assertEqual(result["source"], "detection")

    def test_instant_between_listed_runs_uses_the_gap_rule(self):
        # Now sits between M-C's end (2020) and a later listed run's end
        # (2099): the schedule is complete there, so the gap rule decides
        # — the run that most recently ended.
        periods = [
            {
                "regulation": "M-C",
                "run": 1,
                "start": datetime(2020, 1, 1, tzinfo=timezone.utc),
                "end": datetime(2020, 6, 1, tzinfo=timezone.utc),
            },
            {
                "regulation": "M-E",
                "run": 1,
                "start": datetime(2090, 1, 1, tzinfo=timezone.utc),
                "end": datetime(2099, 1, 1, tzinfo=timezone.utc),
            },
        ]
        result = latest_regulation(
            conn=self.conn,
            listing_fetcher=lambda limit: self.tournaments,
            periods_fetcher=lambda: periods,
        )
        self.assertEqual(result["source"], "schedule")
        self.assertEqual(result["regulation"], "M-C")

    def test_schedule_before_its_first_run_falls_through(self):
        # Now falls before the schedule's first run; no run has ended
        # yet, so detection decides.
        periods = [
            {
                "regulation": "M-C",
                "run": 1,
                "start": datetime(2099, 1, 1, tzinfo=timezone.utc),
                "end": datetime(2099, 6, 1, tzinfo=timezone.utc),
            },
        ]
        result = latest_regulation(
            conn=self.conn,
            listing_fetcher=lambda limit: self.tournaments,
            periods_fetcher=lambda: periods,
        )
        self.assertEqual(result["source"], "detection")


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


if __name__ == "__main__":
    unittest.main()
