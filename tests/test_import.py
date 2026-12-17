"""Tests for multi-event import and pooled usage from the snapshot store.

Seams under test: import_events and pooled_usage_from_store in usage.py,
driven by injected fetchers serving tests/fixtures/tournaments.json and
tests/fixtures/standings.json — recorded API response shapes taken from
the Limitless developer docs. The fetch_* network seams stay untested
offline, matching the existing convention.
"""

import json
import tempfile
import unittest
from pathlib import Path

from storage import get_event_info, get_pool_stats, init_db
from usage import import_events, pooled_usage_from_store

TOURNAMENT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tournaments.json"
STANDINGS_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "standings.json"

MD_EVENT_NAMES = [
    "Chaos League Sunday Slam #121",
    "Pokestoppable #13",
    "Williams VGC Online #9",
]


class ImportEventsTests(unittest.TestCase):
    """import_events in usage.py: every requested M-D event name resolves
    to its tournament ID, its details and standings are ingested via
    storage.ingest_event, and the event's format is stored as its
    regulation."""

    def setUp(self):
        self.tournaments = json.loads(
            TOURNAMENT_FIXTURE.read_text(encoding="utf-8")
        )
        self.standings = json.loads(
            STANDINGS_FIXTURE.read_text(encoding="utf-8")
        )
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()

    def tearDown(self):
        self.db_path.unlink()

    def _listing(self, limit: int, page: int) -> list[dict]:
        """Fake fetcher: fixture on page 1, empty beyond it."""
        return self.tournaments if page == 1 else []

    def _details(self, event_id: str) -> dict:
        """Fake fetcher: the fixture's listing entry for that ID."""
        entry = next(e for e in self.tournaments if e["id"] == event_id)
        return {
            "name": entry["name"],
            "date": entry["date"],
            "format": entry["format"],
        }

    def _standings(self, event_id: str) -> list[dict]:
        """Fake fetcher: the fixture's standings for that ID."""
        return self.standings[event_id]

    def test_imports_all_resolved_md_events(self):
        summary = import_events(
            MD_EVENT_NAMES,
            self.db_path,
            fetch_listing=self._listing,
            fetch_details=self._details,
            fetch_standings=self._standings,
        )
        # Expected IDs come from the fixture, an independent source of
        # truth, not from the implementation.
        self.assertEqual(
            summary["imported"],
            {
                "Chaos League Sunday Slam #121": "0123456789abcdef0123",
                "Pokestoppable #13": "abcdef01234567890123",
                "Williams VGC Online #9": "f0e9d8c7b6a543210987",
            },
        )
        # Usable sheets: 3 + 2 + 2 = 7, the entries in each event with
        # a valid decklist (worked example from the fixture data).
        self.assertEqual(summary["event_count"], 3)
        self.assertEqual(summary["usable_sheets"], 7)

    def test_import_stores_format_as_regulation(self):
        import_events(
            MD_EVENT_NAMES,
            self.db_path,
            fetch_listing=self._listing,
            fetch_details=self._details,
            fetch_standings=self._standings,
        )
        conn = init_db(self.db_path)
        try:
            by_name = {entry["name"]: entry for entry in self.tournaments}
            for name in MD_EVENT_NAMES:
                entry = by_name[name]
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

    def test_reimport_does_not_inflate_counts(self):
        """Re-importing the same events must not inflate the counts:
        import_events is idempotent because ingest_event upserts."""
        first = import_events(
            MD_EVENT_NAMES,
            self.db_path,
            fetch_listing=self._listing,
            fetch_details=self._details,
            fetch_standings=self._standings,
        )
        second = import_events(
            MD_EVENT_NAMES,
            self.db_path,
            fetch_listing=self._listing,
            fetch_details=self._details,
            fetch_standings=self._standings,
        )
        self.assertEqual(second["event_count"], first["event_count"])
        self.assertEqual(second["usable_sheets"], first["usable_sheets"])
        # Worked example from the fixture data: 3 events, 10 entries
        # (4 + 3 + 3), and 10 species rows (6 + 2 + 2).
        conn = init_db(self.db_path)
        try:
            stats = get_pool_stats(conn)
            self.assertEqual(stats["event_count"], 3)
            self.assertEqual(stats["entry_count"], 10)
            self.assertEqual(stats["sheet_count"], 10)
        finally:
            conn.close()

    def test_invalid_names_raise_valueerror(self):
        with self.assertRaises(ValueError):
            import_events(
                "not a list",
                self.db_path,
                fetch_listing=self._listing,
                fetch_details=self._details,
                fetch_standings=self._standings,
            )


class PooledUsageFromStoreTests(unittest.TestCase):
    """pooled_usage_from_store in usage.py: species counts are divided by
    the total usable sheets across every stored event, not an average of
    per-event percentages, and the top cut applies per entry across
    events."""

    def setUp(self):
        self.tournaments = json.loads(
            TOURNAMENT_FIXTURE.read_text(encoding="utf-8")
        )
        self.standings = json.loads(
            STANDINGS_FIXTURE.read_text(encoding="utf-8")
        )
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        import_events(
            MD_EVENT_NAMES,
            self.db_path,
            fetch_listing=self._listing,
            fetch_details=self._details,
            fetch_standings=self._standings,
        )
        self.conn = init_db(self.db_path)

    def tearDown(self):
        self.conn.close()
        self.db_path.unlink()

    def _listing(self, limit: int, page: int) -> list[dict]:
        """Fake fetcher: fixture on page 1, empty beyond it."""
        return self.tournaments if page == 1 else []

    def _details(self, event_id: str) -> dict:
        """Fake fetcher: the fixture's listing entry for that ID."""
        entry = next(e for e in self.tournaments if e["id"] == event_id)
        return {
            "name": entry["name"],
            "date": entry["date"],
            "format": entry["format"],
        }

    def _standings(self, event_id: str) -> list[dict]:
        """Fake fetcher: the fixture's standings for that ID."""
        return self.standings[event_id]

    def test_pooled_usage_divides_by_total_usable_sheets(self):
        entries, sheets, rows = pooled_usage_from_store(self.conn)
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
        self.assertEqual(rows[0]["published_teams"], 7)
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
        entries, sheets, rows = pooled_usage_from_store(self.conn, top_cut=1)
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


if __name__ == "__main__":
    unittest.main()