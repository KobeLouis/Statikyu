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
import tempfile
import unittest
from pathlib import Path

from storage import (
    _LOADOUT_COLUMNS,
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

# Standings whose decklist slots carry the API's Loadout fields (issue
# #9). The slots mirror the Limitless API's recorded decklist-slot shape:
# id, name, item, ability, nature, attacks, tera. Unreported attributes
# arrive as null or with the key absent; anomalous values (item "x", the
# Meganium's "Magearnite") count as reported.
LOADOUT_STANDINGS = [
    {
        "placing": 1,
        "participant_id": "loadout-1",
        "decklist": [
            {
                "id": "meganium",
                "name": "Meganium",
                "item": "Magearnite",
                "ability": "Overgrow",
                "nature": "Hardy",
                "attacks": ["Synthesis", "Giga Drain", "Reflect", "Light Screen"],
                "tera": None,
            },
            {
                "id": "raichu",
                "name": "Raichu",
                "item": "Raichunite X",
                "ability": None,
                "nature": "Jolly",
                "attacks": ["Boomburst", "Volt Tackle"],
                "tera": None,
            },
            {
                "id": "rillaboom",
                "name": "Rillaboom",
                "item": None,
                "ability": None,
                "nature": None,
                "attacks": None,
                "tera": None,
            },
        ],
    },
    {
        "placing": 2,
        "participant_id": "loadout-2",
        "decklist": [
            {"id": "sneasler", "name": "Sneasler"},
            {
                "id": "meganium",
                "name": "Meganium",
                "item": "x",
                "nature": "Docile",
                "attacks": ["Synthesis", "Giga Drain"],
            },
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


class LoadoutTests(unittest.TestCase):
    """ingest_event + get_standings: the reported Loadout — item,
    ability, nature, and moves — survives the trip through the store
    verbatim, unreported attributes reconstruct as absent, and tera is
    never stored (issue #9)."""

    def setUp(self):
        self.conn = init_db(":memory:")

    def tearDown(self):
        self.conn.close()

    def _slots(self, placing):
        """The decklist slots of one entry, keyed by species ID."""
        standings = get_standings(self.conn, "evt-1")
        entry = next(e for e in standings if e["placing"] == placing)
        return {slot["id"]: slot for slot in entry["decklist"]}

    def test_loadout_round_trips_verbatim(self):
        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        meganium = self._slots(1)["meganium"]
        self.assertEqual(
            meganium,
            {
                "id": "meganium",
                "name": "Meganium",
                "item": "Magearnite",
                "ability": "Overgrow",
                "nature": "Hardy",
                "attacks": ["Synthesis", "Giga Drain", "Reflect", "Light Screen"],
            },
        )

    def test_unreported_attributes_are_omitted_from_reconstruction(self):
        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        raichu = self._slots(1)["raichu"]
        # ability reported as null: absent from the slot, not None.
        self.assertNotIn("ability", raichu)
        self.assertEqual(raichu["item"], "Raichunite X")
        # A two-move sheet reconstructs as the two moves reported.
        self.assertEqual(raichu["attacks"], ["Boomburst", "Volt Tackle"])
        # A slot reporting nothing reconstructs as id/name only.
        rillaboom = self._slots(1)["rillaboom"]
        self.assertEqual(rillaboom, {"id": "rillaboom", "name": "Rillaboom"})
        # A pre-change slot (id/name only) round-trips unchanged.
        sneasler = self._slots(2)["sneasler"]
        self.assertEqual(sneasler, {"id": "sneasler", "name": "Sneasler"})

    def test_anomalous_values_are_stored_as_reported(self):
        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        meganium = self._slots(2)["meganium"]
        # The garbage item counts as reported, no legality checking.
        self.assertEqual(meganium["item"], "x")
        # The ability key was absent from the input slot.
        self.assertNotIn("ability", meganium)
        self.assertEqual(meganium["nature"], "Docile")
        self.assertEqual(meganium["attacks"], ["Synthesis", "Giga Drain"])

    def test_tera_is_never_reconstructed(self):
        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        for placing in (1, 2):
            for slot in self._slots(placing).values():
                self.assertNotIn("tera", slot)

    def test_analytics_still_count_loadout_bearing_sheets(self):
        from analytics import calculate_usage

        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        _, sheets, rows = calculate_usage(get_standings(self.conn, "evt-1"))
        self.assertEqual(sheets, 2)
        self.assertEqual(
            {row["pokemon_id"] for row in rows},
            {"meganium", "raichu", "rillaboom", "sneasler"},
        )

    def test_reingest_with_loadout_is_idempotent(self):
        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        first = get_standings(self.conn, "evt-1")
        ingest_event(self.conn, "evt-1", LOADOUT_STANDINGS)
        second = get_standings(self.conn, "evt-1")
        self.assertEqual(first, second)
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) FROM sheets WHERE entry_id IN "
            "(SELECT id FROM entries WHERE event_id = ?)",
            ("evt-1",),
        )
        # 3 species on the first sheet, 2 on the second.
        self.assertEqual(cursor.fetchone()[0], 5)


class MigrationTests(unittest.TestCase):
    """init_db over a pre-loadout database: the sheets table gains the
    loadout columns, old id/name-only sheets reconstruct unchanged, and
    new ingest writes loadout into the migrated store (issue #9)."""

    # The pre-change schema (events, entries, and the id/name-only
    # sheets table), pinned here so the migration test upgrades a real
    # pre-loadout database rather than a fresh one.
    OLD_SCHEMA = """
    CREATE TABLE IF NOT EXISTS events (
        event_id TEXT PRIMARY KEY,
        name TEXT,
        date TEXT,
        regulation TEXT,
        source_url TEXT,
        fetched_at TEXT
    );

    CREATE TABLE IF NOT EXISTS entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT NOT NULL REFERENCES events(event_id),
        participant_id TEXT,
        placing INTEGER,
        UNIQUE(event_id, participant_id)
    );

    CREATE TABLE IF NOT EXISTS sheets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_id INTEGER NOT NULL REFERENCES entries(id),
        pokemon_id TEXT NOT NULL,
        pokemon_name TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_entries_placing ON entries(event_id, placing);
    CREATE INDEX IF NOT EXISTS idx_sheets_entry ON sheets(entry_id);
    CREATE INDEX IF NOT EXISTS idx_sheets_pokemon ON sheets(pokemon_id);
    """

    def setUp(self):
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        # Build a database with the pre-change schema and old-format data.
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(self.OLD_SCHEMA)
        conn.execute(
            "INSERT INTO events (event_id, name) VALUES ('old-evt', 'Old Event')"
        )
        conn.execute(
            "INSERT INTO entries (event_id, participant_id, placing) "
            "VALUES ('old-evt', 'old-1', 1)"
        )
        entry_id = conn.execute("SELECT id FROM entries").fetchone()[0]
        conn.execute(
            "INSERT INTO sheets (entry_id, pokemon_id, pokemon_name) "
            "VALUES (?, 'sneasler', 'Sneasler')",
            (entry_id,),
        )
        conn.execute(
            "INSERT INTO sheets (entry_id, pokemon_id, pokemon_name) "
            "VALUES (?, 'rillaboom', 'Rillaboom')",
            (entry_id,),
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        Path(self.db_path).unlink()

    def test_old_sheets_reconstruct_without_loadout(self):
        conn = init_db(self.db_path)
        try:
            standings = get_standings(conn, "old-evt")
            # Slots ordered by species ID, as get_standings has always
            # returned them: id/name only, no loadout keys.
            self.assertEqual(
                standings,
                [
                    {
                        "placing": 1,
                        "decklist": [
                            {"id": "rillaboom", "name": "Rillaboom"},
                            {"id": "sneasler", "name": "Sneasler"},
                        ],
                    }
                ],
            )
        finally:
            conn.close()

    def test_migrated_store_accepts_loadout_ingest(self):
        conn = init_db(self.db_path)
        try:
            # Re-ingest the same event with loadout-bearing standings.
            ingest_event(
                conn,
                "old-evt",
                [
                    {
                        "placing": 1,
                        "participant_id": "old-1",
                        "decklist": [
                            {
                                "id": "sneasler",
                                "name": "Sneasler",
                                "item": "Focus Sash",
                                "ability": "Technician",
                                "nature": "Jolly",
                                "attacks": [
                                    "Close Combat",
                                    "Dire Claw",
                                    "False Swipe",
                                    "Protect",
                                ],
                                "tera": None,
                            }
                        ],
                    }
                ],
            )
            standings = get_standings(conn, "old-evt")
            slot = standings[0]["decklist"][0]
            self.assertEqual(slot["item"], "Focus Sash")
            self.assertEqual(slot["ability"], "Technician")
            self.assertEqual(slot["nature"], "Jolly")
            self.assertEqual(len(slot["attacks"]), 4)
        finally:
            conn.close()

    def test_init_db_migration_is_idempotent(self):
        init_db(self.db_path).close()
        conn = init_db(self.db_path)  # second run must not error
        try:
            standings = get_standings(conn, "old-evt")
            self.assertEqual(len(standings), 1)
            self.assertEqual(len(standings[0]["decklist"]), 2)
        finally:
            conn.close()

    def test_loadout_columns_match_the_fresh_schema(self):
        # _LOADOUT_COLUMNS and schema.sql spell the loadout columns in
        # two places (CODING_STANDARDS rule 4). This pins them together:
        # a column added to one and missed in the other fails here,
        # instead of leaving migrated databases differing from fresh.
        conn = init_db(":memory:")
        try:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(sheets)")
            fresh = {row[1] for row in cursor.fetchall()}
        finally:
            conn.close()
        base = {"id", "entry_id", "pokemon_id", "pokemon_name"}
        self.assertEqual(fresh - base, set(_LOADOUT_COLUMNS))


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
