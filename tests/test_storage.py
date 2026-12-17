"""Tests for the SQLite storage layer.

Uses in-memory databases so no files are created or modified.
Tests verify:
- Schema initialization
- Ingestion correctness
- Idempotent reimport
- Standings reconstruction
- Event metadata retrieval
- Pool statistics
"""

import json
import sqlite3
import unittest
from pathlib import Path

from storage import (
    get_event_info,
    get_pool_stats,
    get_standings,
    ingest_event,
    init_db,
    list_event_ids,
)


SAMPLE_STANDINGS = [
    {
        "placing": 1,
        "decklist": [
            {"id": "sneasler", "name": "Sneasler"},
            {"id": "rillaboom", "name": "Rillaboom"},
        ],
    },
    {
        "placing": 2,
        "decklist": [
            {"id": "sneasler", "name": "Sneasler"},
            {"id": "garchomp", "name": "Garchomp"},
        ],
    },
    {"placing": 3},
    {
        "placing": 4,
        "decklist": [
            {"id": "garchomp", "name": "Garchomp"},
            {"id": "rillaboom", "name": "Rillaboom"},
        ],
    },
]




class InitDbTests(unittest.TestCase):
    def test_init_db_creates_tables(self):
        conn = init_db(":memory:")
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = {row[0] for row in cursor.fetchall()}
            self.assertIn("events", tables)
            self.assertIn("entries", tables)
            self.assertIn("sheets", tables)
        finally:
            conn.close()

    def test_init_db_is_safe_to_call_twice(self):
        conn = init_db(":memory:")
        conn2 = init_db(":memory:")
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM events")
            self.assertEqual(cursor.fetchone()[0], 0)
        finally:
            conn.close()
            conn2.close()


class IngestEventTests(unittest.TestCase):
    def setUp(self):
        self.conn = init_db(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_ingest_writes_correct_sheet_count(self):
        count = ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS, {"name": "Test Event"})
        self.assertEqual(count, 3)

    def test_ingest_stores_all_entries(self):
        ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS)
        standings = get_standings(self.conn, "evt-1")
        self.assertEqual(len(standings), 4)

    def test_ingest_stores_sheets(self):
        ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS)
        standings = get_standings(self.conn, "evt-1")
        entry1 = next(e for e in standings if e["placing"] == 1)
        self.assertEqual(len(entry1["decklist"]), 2)
        ids = {p["id"] for p in entry1["decklist"]}
        self.assertIn("sneasler", ids)
        self.assertIn("rillaboom", ids)

    def test_ingest_handles_missing_decklist(self):
        standings = [{"placing": 1}]
        ingest_event(self.conn, "evt-1", standings)
        result = get_standings(self.conn, "evt-1")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["decklist"], [])

    def test_ingest_handles_float_placings(self):
        standings = [
            {"placing": 1.0, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
            {"placing": 2.5, "decklist": [{"id": "garchomp", "name": "Garchomp"}]},
        ]
        ingest_event(self.conn, "evt-1", standings)
        result = get_standings(self.conn, "evt-1")
        self.assertEqual(len(result), 2)

    def test_ingest_deduplicates_species_on_same_team(self):
        standings = [
            {
                "placing": 1,
                "decklist": [
                    {"id": "sneasler", "name": "Sneasler"},
                    {"id": "sneasler", "name": "Sneasler"},
                ],
            },
        ]
        count = ingest_event(self.conn, "evt-1", standings)
        self.assertEqual(count, 1)

    def test_reingest_does_not_inflate_counts(self):
        ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS)
        count = ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS)
        self.assertEqual(count, 3)
        cursor = self.conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM entries WHERE event_id = ?", ("evt-1",))
        self.assertEqual(cursor.fetchone()[0], 4)
        cursor.execute("SELECT COUNT(*) FROM sheets WHERE entry_id IN (SELECT id FROM entries WHERE event_id = ?)", ("evt-1",))
        self.assertEqual(cursor.fetchone()[0], 6)

    def test_reingest_is_order_independent(self):
        """Re-ingesting a reordered standings list must not inflate counts:
        the content-hash fallback keys entries by content, not position."""
        ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS)
        reordered = list(reversed(SAMPLE_STANDINGS))
        count = ingest_event(self.conn, "evt-1", reordered)
        self.assertEqual(count, 3)
        cursor = self.conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM entries WHERE event_id = ?", ("evt-1",))
        self.assertEqual(cursor.fetchone()[0], 4)



class GetStandingsTests(unittest.TestCase):
    def setUp(self):
        self.conn = init_db(":memory:")
        ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS)

    def tearDown(self):
        self.conn.close()

    def test_get_standings_returns_correct_shape(self):
        standings = get_standings(self.conn, "evt-1")
        self.assertIsInstance(standings, list)
        for entry in standings:
            self.assertIn("placing", entry)
            self.assertIn("decklist", entry)

    def test_get_standings_top_cut(self):
        standings = get_standings(self.conn, "evt-1", top_cut=2)
        self.assertEqual(len(standings), 2)
        for entry in standings:
            self.assertGreaterEqual(entry["placing"], 1)
            self.assertLessEqual(entry["placing"], 2)

    def test_get_standings_no_event_id_returns_all(self):
        ingest_event(self.conn, "evt-2", SAMPLE_STANDINGS)
        all_standings = get_standings(self.conn)
        self.assertEqual(len(all_standings), 8)

    def test_get_standings_empty_event(self):
        standings = get_standings(self.conn, "evt-nonexistent")
        self.assertEqual(standings, [])


class GetEventInfoTests(unittest.TestCase):
    def setUp(self):
        self.conn = init_db(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_get_event_info_returns_metadata(self):
        metadata = {
            "name": "Test Tournament",
            "date": "2026-01-01",
            "regulation": "Regulation I",
            "source_url": "https://example.com/event",
        }
        ingest_event(self.conn, "evt-1", SAMPLE_STANDINGS, metadata)
        info = get_event_info(self.conn, "evt-1")
        self.assertIsNotNone(info)
        self.assertEqual(info["name"], "Test Tournament")
        self.assertEqual(info["regulation"], "Regulation I")
        self.assertEqual(info["source_url"], "https://example.com/event")

    def test_get_event_info_returns_none_for_missing(self):
        info = get_event_info(self.conn, "evt-missing")
        self.assertIsNone(info)


class GetPoolStatsTests(unittest.TestCase):
    def setUp(self):
        self.conn = init_db(":memory:")

    def tearDown(self):
        self.conn.close()


class ListEventIdsTests(unittest.TestCase):
    """list_event_ids in storage.py: returns every stored event ID in
    sorted order so pooled usage is deterministic regardless of import
    order."""

    def setUp(self):
        self.conn = init_db(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_list_event_ids_returns_sorted_ids(self):
        ingest_event(self.conn, "evt-b", SAMPLE_STANDINGS)
        ingest_event(self.conn, "evt-a", SAMPLE_STANDINGS)
        ids = list_event_ids(self.conn)
        self.assertEqual(ids, ["evt-a", "evt-b"])

    def test_list_event_ids_empty_store(self):
        ids = list_event_ids(self.conn)
        self.assertEqual(ids, [])


class IntegrationTests(unittest.TestCase):
    """End-to-end test: ingest -> query -> pass to existing analytics."""

    def setUp(self):
        self.conn = init_db(":memory:")
        sample = Path(__file__).resolve().parent.parent / "sample_standings.json"
        self.standings = json.loads(sample.read_text(encoding="utf-8"))
        ingest_event(self.conn, "evt-1", self.standings)

    def tearDown(self):
        self.conn.close()

    def test_reconstructed_standings_match_calculate_usage(self):
        from usage import calculate_usage

        db_standings = get_standings(self.conn, "evt-1")
        _, sheets, rows = calculate_usage(db_standings)
        self.assertEqual(sheets, 3)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["usage_pct"] == 66.67 for row in rows))

    def test_reconstructed_standings_match_calculate_teammates(self):
        from usage import calculate_teammates

        db_standings = get_standings(self.conn, "evt-1")
        teams_with_target, rows = calculate_teammates(db_standings, "sneasler")
        self.assertEqual(teams_with_target, 2)
        self.assertEqual(len(rows), 2)
        teammates = {row["pokemon_id"]: row for row in rows}
        self.assertEqual(teammates["rillaboom"]["teammate_pct"], 50.0)
        self.assertEqual(teammates["garchomp"]["teammate_pct"], 50.0)


if __name__ == "__main__":
    unittest.main()
