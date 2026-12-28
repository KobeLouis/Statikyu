"""Tests for event selection into the snapshot store and pooled usage queries.

Seams under test: select_events and pooled_usage_from_store in usage.py,
driven by injected fetchers serving tests/fixtures/tournaments.json and
tests/fixtures/standings.json — recorded API response shapes taken from
the Limitless developer docs. The M-B event's standings carry Loadout
fields in the API's decklist-slot shape (issue #9); the other events
predate loadout ingest and keep id/name-only slots. The fetch_* network
seams stay untested offline, matching the existing convention.
"""

import json
import tempfile
import unittest
from pathlib import Path

from storage import (
    get_event_info,
    get_pool_stats,
    get_standings,
    init_db,
    list_event_ids,
)
from usage import extract_regulation, pooled_usage_from_store, select_events

TOURNAMENT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tournaments.json"
STANDINGS_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "standings.json"

# The fixture's single M-C event (Chaos League Sunday Slam #120).
MC_EVENT_ID = "6af8de97b2fccaf0272d2840"


def _load_fixtures():
    """Load the tournament and standings fixture data."""
    tournaments = json.loads(TOURNAMENT_FIXTURE.read_text(encoding="utf-8"))
    standings = json.loads(STANDINGS_FIXTURE.read_text(encoding="utf-8"))
    return tournaments, standings


class _FakeFetchers:
    """Fake fetchers serving the fixture data to both test classes."""

    def __init__(self, tournaments, standings):
        self.tournaments = tournaments
        self.standings_map = standings

    def listing(self, limit, page):
        """Fake fetcher: the full fixture listing on page 1, empty beyond
        it. The real endpoint applies no format filter — organizers file
        most events under CUSTOM — so select_events matches regulation
        tokens in event names; the fake serves the unfiltered listing."""
        if page != 1:
            return []
        return self.tournaments

    def details(self, event_id):
        """Fake fetcher: the fixture's listing entry for that ID."""
        entry = next(e for e in self.tournaments if e["id"] == event_id)
        return {
            "name": entry["name"],
            "date": entry["date"],
            "format": entry["format"],
        }

    def standings(self, event_id):
        """Fake fetcher: the fixture's standings for that ID."""
        return self.standings_map[event_id]

    def periods(self):
        """Fake fetcher: no official schedule. Every fixture event names
        its regulation, so none need date classification."""
        return []


class SelectEventsFixtureTests(unittest.TestCase):
    """select_events with recorded fixture data: every M-D event imports,
    re-selection is idempotent, and the chosen regulation is stored with
    each event's metadata."""

    def setUp(self):
        self.tournaments, self.standings = _load_fixtures()
        self.fetchers = _FakeFetchers(self.tournaments, self.standings)
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()

    def tearDown(self):
        self.db_path.unlink()

    def _select(self, **kwargs):
        """Run select_events with the fake fetchers and the test store."""
        kwargs.setdefault("periods_fetcher", self.fetchers.periods)
        return select_events(
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
            **kwargs
        )

    def test_imports_every_event_in_the_regulation(self):
        summary = self._select(regulation="M-D")
        self.assertEqual(summary["regulation"], "M-D")
        # The fixture holds three M-D events and one M-C event; only the
        # M-D events enter the pool.
        self.assertEqual(summary["event_count"], 3)
        # Worked example from the fixture data: 7 usable sheets
        # (3 + 2 + 2) from 10 eligible entries (4 + 3 + 3).
        self.assertEqual(summary["eligible_entries"], 10)
        self.assertEqual(summary["usable_sheets"], 7)

    def test_import_stores_regulation(self):
        self._select(regulation="M-D")
        conn = init_db(self.db_path)
        try:
            # The regulation comes from each event's name token: the
            # fixture's #121 is filed under format=CUSTOM (as real recent
            # events are) and still stores as M-D.
            md_entries = [
                entry
                for entry in self.tournaments
                if extract_regulation(entry["name"]) == "M-D"
            ]
            self.assertEqual(len(md_entries), 3)
            for entry in md_entries:
                info = get_event_info(conn, entry["id"])
                self.assertIsNotNone(info)
                self.assertEqual(info["regulation"], "M-D")
                self.assertEqual(info["name"], entry["name"])
                self.assertEqual(info["date"], entry["date"])
                # The public tournament URL shape documented in README.md.
                self.assertEqual(
                    info["source_url"],
                    f"https://play.limitlesstcg.com/tournament/{entry['id']}",
                )
        finally:
            conn.close()

    def test_reselecting_does_not_inflate_counts(self):
        """Re-selecting the same events must not inflate the counts:
        select_events is idempotent because ingest_event upserts."""
        first = self._select(regulation="M-D")
        second = self._select(regulation="M-D")
        self.assertEqual(second["event_count"], first["event_count"])
        self.assertEqual(second["usable_sheets"], first["usable_sheets"])
        self.assertEqual(second["rows"], first["rows"])
        conn = init_db(self.db_path)
        try:
            # Worked example from the fixture data: 3 events, 10 entries
            # (4 + 3 + 3), and 10 species rows (6 + 2 + 2).
            stats = get_pool_stats(conn)
            self.assertEqual(stats["event_count"], 3)
            self.assertEqual(stats["entry_count"], 10)
            self.assertEqual(stats["sheet_count"], 10)
        finally:
            conn.close()


class PooledUsageFromStoreTests(unittest.TestCase):
    """pooled_usage_from_store in usage.py: species counts are divided by
    the total usable sheets across the pooled events, not an average of
    per-event percentages, the top cut applies per entry across events,
    and a scoped pool never mixes regulations."""

    def setUp(self):
        self.tournaments, self.standings = _load_fixtures()
        self.fetchers = _FakeFetchers(self.tournaments, self.standings)
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        select_events(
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

    def test_pooled_usage_divides_by_total_usable_sheets(self):
        entries, sheets, rows = pooled_usage_from_store(
            self.conn, regulation="M-D"
        )
        # Worked example from the fixture data: 10 eligible entries
        # (4 + 3 + 3) and 7 usable sheets (3 + 2 + 2) pooled together.
        self.assertEqual((entries, sheets), (10, 7))
        self.assertEqual(len(rows), 3)
        # Sneasler appears on 4 of 7 pooled sheets (chaos-1, chaos-2,
        # poke-1, williams-2); the count/species_id tiebreaker puts the
        # 3-count species garchomp and rillaboom behind it, garchomp
        # first on the species_id tiebreaker.
        self.assertEqual(rows[0]["pokemon_id"], "sneasler")
        self.assertEqual(rows[0]["teams_with_pokemon"], 4)
        self.assertEqual(rows[0]["published_sheets"], 7)
        self.assertEqual(rows[0]["usage_pct"], 57.14)
        self.assertEqual(rows[1]["pokemon_id"], "garchomp")
        self.assertEqual(rows[1]["teams_with_pokemon"], 3)
        self.assertEqual(rows[1]["usage_pct"], 42.86)
        self.assertEqual(rows[2]["pokemon_id"], "rillaboom")
        self.assertEqual(rows[2]["teams_with_pokemon"], 3)
        self.assertEqual(rows[2]["usage_pct"], 42.86)
        # Averaging the per-event percentages for Sneasler (66.67, 50.0,
        # 50.0) would give 55.56, which pooled usage must not produce.
        self.assertNotEqual(rows[0]["usage_pct"], 55.56)

    def test_top_cut_applies_per_entry_across_events(self):
        entries, sheets, rows = pooled_usage_from_store(
            self.conn, top_cut=1, regulation="M-D"
        )
        # Only the top-one finisher of each event enters the pool:
        # 3 eligible entries and 3 usable sheets.
        self.assertEqual((entries, sheets), (3, 3))
        # Rillaboom and Sneasler each appear on 2 of 3 pooled sheets;
        # Garchomp only appears below the top cut, so it drops out.
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["pokemon_id"], "rillaboom")
        self.assertEqual(rows[0]["usage_pct"], 66.67)
        self.assertEqual(rows[1]["pokemon_id"], "sneasler")
        self.assertEqual(rows[1]["usage_pct"], 66.67)
        ids = [row["pokemon_id"] for row in rows]
        self.assertNotIn("garchomp", ids)

    def test_pooling_is_scoped_to_one_regulation(self):
        # Import the fixture's M-C event into the same store, then check
        # that each scoped pool sees only its own regulation's events.
        select_events(
            regulation="M-C",
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            periods_fetcher=self.fetchers.periods,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
        )
        md_entries, md_sheets, _ = pooled_usage_from_store(
            self.conn, regulation="M-D"
        )
        mc_entries, mc_sheets, mc_rows = pooled_usage_from_store(
            self.conn, regulation="M-C"
        )
        all_entries, all_sheets, _ = pooled_usage_from_store(self.conn)
        # The M-D pool is untouched by the M-C import; the M-C pool holds
        # only the M-C event (3 entries, 2 usable sheets).
        self.assertEqual((md_entries, md_sheets), (10, 7))
        self.assertEqual((mc_entries, mc_sheets), (3, 2))
        self.assertEqual((all_entries, all_sheets), (13, 9))
        # Rillaboom and Sneasler each appear on 1 of the 2 M-C sheets.
        by_id = {row["pokemon_id"]: row for row in mc_rows}
        self.assertEqual(by_id["rillaboom"]["usage_pct"], 50.0)
        self.assertEqual(by_id["sneasler"]["usage_pct"], 50.0)
        # list_event_ids mirrors the scoping.
        self.assertEqual(list_event_ids(self.conn, regulation="M-C"), [MC_EVENT_ID])


class LoadoutFixtureTests(unittest.TestCase):
    """The fixture's M-B event carries loadout-bearing standings
    (issue #9): after select_events imports it, get_standings returns
    the loadout fields verbatim, and the pre-change M-D events still
    round-trip as id/name-only slots."""

    MB_EVENT_ID = "deadbeefcafebabe00000001"

    def setUp(self):
        self.tournaments, self.standings = _load_fixtures()
        self.fetchers = _FakeFetchers(self.tournaments, self.standings)
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()

    def tearDown(self):
        self.db_path.unlink()

    def _import(self, regulation):
        """Import one regulation through the fake fetchers; return the
        selection summary and an open connection to the store."""
        summary = select_events(
            regulation=regulation,
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            periods_fetcher=self.fetchers.periods,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
        )
        return summary, init_db(self.db_path)

    def test_loadout_survives_the_import_path(self):
        summary, conn = self._import("M-B")
        try:
            # The fixture holds one M-B event: 3 entries, 3 usable sheets.
            self.assertEqual(summary["event_count"], 1)
            self.assertEqual(
                (summary["eligible_entries"], summary["usable_sheets"]), (3, 3)
            )

            standings = get_standings(conn, self.MB_EVENT_ID)
            self.assertEqual(len(standings), 3)
            by_placing = {entry["placing"]: entry for entry in standings}

            # The first-place sheet carries full loadout on every slot.
            slots = {slot["id"]: slot for slot in by_placing[1]["decklist"]}
            self.assertEqual(
                slots["meganium"],
                {
                    "id": "meganium",
                    "name": "Meganium",
                    "item": "Magearnite",
                    "ability": "Overgrow",
                    "nature": "Hardy",
                    "attacks": [
                        "Synthesis",
                        "Giga Drain",
                        "Reflect",
                        "Light Screen",
                    ],
                },
            )
            # A form variant holds its own stone; tera is never stored.
            self.assertEqual(slots["floette-eternal"]["item"], "Floettite")
            self.assertNotIn("tera", slots["floette-eternal"])

            # The second-place sheet: a suffixed stone, a garbage item,
            # a null ability, and a two-move sheet.
            slots = {slot["id"]: slot for slot in by_placing[2]["decklist"]}
            self.assertEqual(slots["raichu"]["item"], "Raichunite X")
            self.assertEqual(slots["meganium"]["item"], "x")
            self.assertNotIn("ability", slots["meganium"])
            self.assertEqual(
                slots["meganium"]["attacks"], ["Synthesis", "Giga Drain"]
            )

            # The third-place sheet: item and nature reported, ability
            # and moves null — those keys stay absent.
            slots = {slot["id"]: slot for slot in by_placing[3]["decklist"]}
            rillaboom = slots["rillaboom"]
            self.assertEqual(rillaboom["item"], "Leftovers")
            self.assertEqual(rillaboom["nature"], "Adamant")
            self.assertNotIn("ability", rillaboom)
            self.assertNotIn("attacks", rillaboom)
        finally:
            conn.close()

    def test_prechange_events_round_trip_without_loadout(self):
        _, conn = self._import("M-D")
        try:
            md_ids = [
                entry["id"]
                for entry in self.tournaments
                if extract_regulation(entry["name"]) == "M-D"
            ]
            self.assertEqual(len(md_ids), 3)
            # The M-D events predate loadout ingest: their slots must
            # reconstruct exactly as before, id and name only.
            for event_id in md_ids:
                for entry in get_standings(conn, event_id):
                    for slot in entry["decklist"]:
                        self.assertEqual(set(slot), {"id", "name"})
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
