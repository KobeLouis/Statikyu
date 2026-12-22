"""Tests for the multi-event selection flags on the CLI.

Seams under test: select_events in usage.py, driven by injected fetchers
serving inline tournament and standings data in the shape of the Limitless
API responses, plus the CLI dispatch in usage.main driven by mocked
sys.argv, mocked select_events, and a captured stdout. The fetch_* network
seams stay untested offline, matching the existing convention.

Existing flags are covered too: --from-file, --top-cut, --limit, and --csv
keep working alongside the new --regulation and --events flags.
"""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import usage
from usage import DEFAULT_DB_PATH, DEFAULT_REGULATION, select_events

# Inline tournament entries: two M-D events plus one M-C event, mirroring
# the fixture shape but keyed to the IDs the selection tests need.
TOURNAMENT_LIST = [
    {
        "id": "md-evt-1",
        "game": "VGC",
        "format": "M-D",
        "name": "Chaos League Sunday Slam #121",
        "date": "2026-11-15T12:00:00.000Z",
    },
    {
        "id": "md-evt-2",
        "game": "VGC",
        "format": "M-D",
        "name": "Pokestoppable #13",
        "date": "2026-11-22T13:00:00.000Z",
    },
    {
        "id": "mc-evt-1",
        "game": "VGC",
        "format": "M-C",
        "name": "Chaos League Sunday Slam #120",
        "date": "2026-03-15T17:00:00.000Z",
    },
]

# Inline standings keyed by tournament ID. Usable sheets: 3 (md-evt-1), 2
# (md-evt-2), 2 (mc-evt-1). Eligible entries: 4, 3, 3.
STANDINGS_MAP = {
    "md-evt-1": [
        {"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}, {"id": "rillaboom", "name": "Rillaboom"}]},
        {"placing": 2, "decklist": [{"id": "sneasler", "name": "Sneasler"}, {"id": "archaludon", "name": "Archaludon"}]},
        {"placing": 3},
        {"placing": 4, "decklist": [{"id": "garchomp", "name": "Garchomp"}, {"id": "rillaboom", "name": "Rillaboom"}]},
    ],
    "md-evt-2": [
        {"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
        {"placing": 2, "decklist": [{"id": "garchomp", "name": "Garchomp"}]},
        {"placing": 3},
    ],
    "mc-evt-1": [
        {"placing": 1, "decklist": [{"id": "rillaboom", "name": "Rillaboom"}]},
        {"placing": 2, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
        {"placing": 3},
    ],
}


class _FakeFetchers:
    """Fake fetchers serving the inline data to both test classes."""

    def __init__(self, tournaments, standings):
        self.tournaments = tournaments
        self.standings_map = standings

    def listing(self, regulation, limit, page):
        """Fake fetcher: inline data on page 1, empty beyond it."""
        return self.tournaments if page == 1 else []

    def details(self, event_id):
        """Fake fetcher: the inline listing entry for that ID."""
        entry = next(e for e in self.tournaments if e["id"] == event_id)
        return {
            "name": entry["name"],
            "date": entry["date"],
            "format": entry["format"],
        }

    def standings(self, event_id):
        """Fake fetcher: the inline standings for that ID."""
        return self.standings_map[event_id]
class SelectEventsTests(unittest.TestCase):
    """select_events in usage.py: --regulation picks the regulation and
    --events selects by name. Selection pages through the listing, keeps
    only entries whose format matches the regulation, ingests each
    selected event, and pools usage from the stored sheets. Expected
    counts come from the inline data, not from the implementation."""

    def setUp(self):
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        self.fetchers = _FakeFetchers(TOURNAMENT_LIST, STANDINGS_MAP)

    def tearDown(self):
        self.db_path.unlink()

    def _select(self, **kwargs):
        """Run select_events with the fake fetchers and the test store."""
        return select_events(
            db_path=self.db_path,
            listing_fetcher=self.fetchers.listing,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
            **kwargs
        )

    def test_select_events_imports_every_event_in_the_regulation(self):
        summary = self._select(regulation=DEFAULT_REGULATION)
        # Both M-D events are selected and the M-C event is not, so the
        # counts come from md-evt-1 and md-evt-2 only.
        self.assertEqual(summary["regulation"], DEFAULT_REGULATION)
        self.assertEqual(summary["event_count"], 2)
        self.assertEqual(summary["eligible_entries"], 7)
        self.assertEqual(summary["usable_sheets"], 5)
        # Sneasler appears on 3 of 5 pooled sheets (60.0), Garchomp and
        # Rillaboom each on 2 (40.0). Garchomp leads the tie on the
        # species_id tiebreaker.
        self.assertEqual(summary["rows"][0]["pokemon_id"], "sneasler")
        self.assertEqual(summary["rows"][0]["usage_pct"], 60.0)
        self.assertEqual(summary["rows"][1]["pokemon_id"], "garchomp")
        self.assertEqual(summary["rows"][2]["pokemon_id"], "rillaboom")
        self.assertEqual(summary["rows"][1]["usage_pct"], 40.0)

    def test_select_events_imports_only_the_named_events(self):
        summary = self._select(names=["Pokestoppable #13"])
        self.assertEqual(summary["event_count"], 1)
        self.assertEqual(summary["eligible_entries"], 3)
        self.assertEqual(summary["usable_sheets"], 2)
        # One sheet holds Sneasler, the other holds Garchomp, so each is
        # 50.0 of 2 pooled sheets; Garchomp leads on the species_id
        # tiebreaker.
        self.assertEqual(summary["rows"][0]["pokemon_id"], "garchomp")
        self.assertEqual(summary["rows"][0]["usage_pct"], 50.0)
        self.assertEqual(summary["rows"][1]["pokemon_id"], "sneasler")
        self.assertEqual(summary["rows"][1]["usage_pct"], 50.0)

    def test_selection_pools_usage_not_average(self):
        summary = self._select(regulation=DEFAULT_REGULATION)
        # Averaging the per-event percentages for Sneasler (66.67 from
        # md-evt-1 and 50.0 from md-evt-2) would give 58.33; pooled usage
        # divides by the total usable sheets instead.
        self.assertEqual(summary["rows"][0]["usage_pct"], 60.0)
        self.assertNotEqual(summary["rows"][0]["usage_pct"], 58.33)


    def test_top_cut_applies_per_entry_across_events(self):
        summary = self._select(regulation=DEFAULT_REGULATION, top_cut=1)
        # Only the top-one finisher of each event enters the pool: 2
        # eligible entries and 2 usable sheets. Sneasler appears on both
        # of them (100.0), Rillaboom only on the first (50.0).
        self.assertEqual(summary["eligible_entries"], 2)
        self.assertEqual(summary["usable_sheets"], 2)
        self.assertEqual(len(summary["rows"]), 2)
        self.assertEqual(summary["rows"][0]["pokemon_id"], "sneasler")
        self.assertEqual(summary["rows"][0]["usage_pct"], 100.0)
        self.assertEqual(summary["rows"][1]["pokemon_id"], "rillaboom")
        self.assertEqual(summary["rows"][1]["usage_pct"], 50.0)

    def test_selection_stores_the_chosen_regulation(self):
        from storage import get_event_info, init_db

        self._select(regulation="M-C")
        conn = init_db(self.db_path)
        try:
            # The M-C selection keeps only the M-C entry, so its metadata
            # records the chosen regulation and its source URL.
            by_name = {entry["name"]: entry for entry in self.fetchers.tournaments}
            entry = by_name["Chaos League Sunday Slam #120"]
            info = get_event_info(conn, entry["id"])
            self.assertIsNotNone(info)
            self.assertEqual(info["regulation"], "M-C")
            self.assertEqual(
                info["source_url"],
                f"https://play.limitlesstcg.com/tournament/{entry['id']}",
            )
            # The M-D events are not selected under the M-C regulation.
            md = by_name["Chaos League Sunday Slam #121"]
            self.assertIsNone(get_event_info(conn, md["id"]))
        finally:
            conn.close()

    def test_reselecting_does_not_inflate_counts(self):
        from storage import get_pool_stats, init_db

        first = self._select(regulation=DEFAULT_REGULATION)
        second = self._select(regulation=DEFAULT_REGULATION)
        self.assertEqual(second["event_count"], first["event_count"])
        self.assertEqual(second["usable_sheets"], first["usable_sheets"])
        self.assertEqual(second["rows"], first["rows"])
        conn = init_db(self.db_path)
        try:
            # Worked example from the inline data: 2 events, 7 entries
            # (4 + 3), and 8 species rows (6 + 2).
            stats = get_pool_stats(conn)
            self.assertEqual(stats["event_count"], 2)
            self.assertEqual(stats["entry_count"], 7)
            self.assertEqual(stats["sheet_count"], 8)
        finally:
            conn.close()

    def test_selection_paging_fetches_every_page(self):
        self.pages_fetched: list[int] = []

        def paged(regulation, limit, page):
            self.pages_fetched.append(page)
            if page == 1:
                return self.fetchers.tournaments[:1]
            if page == 2:
                return self.fetchers.tournaments[1:]
            return []

        summary = select_events(
            regulation=DEFAULT_REGULATION,
            db_path=self.db_path,
            listing_fetcher=paged,
            details_fetcher=self.fetchers.details,
            standings_fetcher=self.fetchers.standings,
        )
        # Both M-D events live on pages 1 and 2, so selection fetches both
        # pages and then fetches page 3 to find the listing exhausted.
        self.assertEqual(self.pages_fetched, [1, 2, 3])
        self.assertEqual(summary["event_count"], 2)

    def test_unmatched_name_raises_valueerror(self):
        with self.assertRaises(ValueError) as ctx:
            self._select(names=["Nonexistent Event"])
        self.assertIn("Nonexistent Event", str(ctx.exception))

    def test_invalid_regulation_raises_valueerror(self):
        with self.assertRaises(ValueError):
            select_events(regulation="", db_path=self.db_path)
        with self.assertRaises(ValueError):
            select_events(regulation="not a string", db_path=self.db_path)

    def test_invalid_names_raise_valueerror(self):
        with self.assertRaises(ValueError):
            self._select(names=["", "Pokestoppable #13"])
        with self.assertRaises(ValueError):
            self._select(names="not a list")

    def test_listing_entry_missing_id_raises(self):
        self.fetchers.tournaments = [{"name": "Pokestoppable #13"}]
        with self.assertRaises(ValueError):
            self._select()

    def test_listing_that_is_not_a_list_raises(self):
        def broken(regulation, limit, page):
            return "not a list" if page == 1 else []

        with self.assertRaises(ValueError):
            select_events(
                regulation=DEFAULT_REGULATION,
                db_path=self.db_path,
                listing_fetcher=broken,
                details_fetcher=self.fetchers.details,
                standings_fetcher=self.fetchers.standings,
            )

class CliDispatchTests(unittest.TestCase):
    """usage.main dispatch: --regulation and --events trigger the
    multi-event selection path, and --from-file, --top-cut, --limit, and
    --csv keep working alongside them. Output is asserted against a
    mocked selection summary, so the test stays offline."""

    def setUp(self):
        self.summary = {
            "regulation": "M-C",
            "event_count": 2,
            "eligible_entries": 7,
            "usable_sheets": 5,
            "rows": [
                {"pokemon": "Sneasler", "teams_with_pokemon": 3, "usage_pct": 60.0},
                {"pokemon": "Garchomp", "teams_with_pokemon": 2, "usage_pct": 40.0},
                {"pokemon": "Rillaboom", "teams_with_pokemon": 2, "usage_pct": 40.0},
            ],
        }
        fd = tempfile.NamedTemporaryFile(suffix=".csv", delete=False)
        self.csv_path = Path(fd.name)
        fd.close()

    def tearDown(self):
        self.csv_path.unlink()

    def _run(self, argv):
        """Run usage.main with mocked argv, selection, CSV export, stdout."""
        with mock.patch("sys.argv", ["usage.py"] + argv), \
             mock.patch.object(usage, "select_events", return_value=self.summary) as select, \
             mock.patch.object(usage, "write_csv") as write, \
             mock.patch("sys.stdout", io.StringIO()) as stdout:
            usage.main()
        return select, write, stdout.getvalue()

    def test_events_flag_selects_by_name(self):
        select, _, output = self._run(["--events", "Pokestoppable #13"])
        self.assertEqual(select.call_args.kwargs["names"], ["Pokestoppable #13"])
        self.assertEqual(select.call_args.kwargs["regulation"], DEFAULT_REGULATION)
        self.assertIn("M-D | All standings entries | pooled usage", output)
        self.assertIn("5 usable team sheets from 2 events", output)

    def test_regulation_flag_picks_the_regulation(self):
        select, _, output = self._run(["--regulation", "M-C"])
        self.assertEqual(select.call_args.kwargs["regulation"], "M-C")
        self.assertIsNone(select.call_args.kwargs["names"])
        self.assertIn("M-C | All standings entries | pooled usage", output)

    def test_events_and_regulation_together(self):
        select, _, output = self._run(
            ["--regulation", "M-C", "--events", "Chaos League Sunday Slam #120"]
        )
        self.assertEqual(
            select.call_args.kwargs["names"], ["Chaos League Sunday Slam #120"]
        )
        self.assertEqual(select.call_args.kwargs["regulation"], "M-C")
        self.assertIn("M-C | All standings entries | pooled usage", output)

    def test_selection_writes_to_the_default_store(self):
        select, _, _ = self._run(["--events", "Pokestoppable #13"])
        self.assertEqual(select.call_args.kwargs["db_path"], DEFAULT_DB_PATH)

    def test_top_cut_flag_reaches_the_selection(self):
        select, _, output = self._run(["--events", "Pokestoppable #13", "--top-cut", "4"])
        self.assertEqual(select.call_args.kwargs["top_cut"], 4)
        self.assertIn("Top 4 | pooled usage", output)

    def test_limit_flag_truncates_terminal_rows(self):
        _, _, output = self._run(["--regulation", "M-C", "--limit", "1"])
        self.assertIn("Sneasler", output)
        self.assertNotIn("Garchomp", output)

    def test_csv_flag_writes_the_full_ranking(self):
        _, write, output = self._run(["--regulation", "M-C", "--csv", str(self.csv_path)])
        self.assertEqual(write.call_args.args[1], self.summary["rows"])
        self.assertIn("Saved 3 rows", output)

    def test_empty_rows_skip_the_csv_export(self):
        self.summary["rows"] = []
        _, write, output = self._run(["--regulation", "M-C", "--csv", str(self.csv_path)])
        self.assertEqual(write.call_args_list, [])
        self.assertIn("No usage to report", output)

    def test_from_file_flag_keeps_working(self):
        sample = Path(__file__).resolve().parent.parent / "sample_standings.json"
        standings = json.loads(sample.read_text(encoding="utf-8"))
        # The single-event path is untouched by the selection flags, so
        # select_events is never called and the usage analysis runs on the
        # local file instead: 3 usable sheets from 4 eligible entries.
        with mock.patch("sys.argv", ["usage.py", "--from-file", str(sample)]), \
             mock.patch.object(usage, "select_events") as select, \
             mock.patch("sys.stdout", io.StringIO()) as stdout:
            usage.main()
        self.assertEqual(select.call_args_list, [])
        self.assertIn("All standings entries", stdout.getvalue())
        self.assertIn(
            "3 usable team sheets from 4 eligible standings entries", stdout.getvalue()
        )

    def test_bare_events_flag_is_a_usage_error(self):
        # nargs="+" rejects a bare --events instead of silently falling
        # through to single-event mode.
        with mock.patch("sys.argv", ["usage.py", "--events"]), \
             mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                usage.main()
        self.assertEqual(ctx.exception.code, 2)

    def test_selection_flags_conflict_with_from_file(self):
        sample = Path(__file__).resolve().parent.parent / "sample_standings.json"
        # --from-file is ignored alongside the selection flags, so the CLI
        # rejects the combination instead of silently dropping the file.
        with mock.patch(
            "sys.argv", ["usage.py", "--from-file", str(sample), "--regulation", "M-C"]
        ), \
             mock.patch("sys.stderr", io.StringIO()) as stderr, \
             mock.patch.object(usage, "select_events") as select:
            with self.assertRaises(SystemExit) as ctx:
                usage.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(select.call_args_list, [])
        self.assertIn("cannot be combined", stderr.getvalue())

    def test_selection_flags_conflict_with_event(self):
        with mock.patch(
            "sys.argv", ["usage.py", "--event", "abc123", "--events", "Pokestoppable #13"]
        ), \
             mock.patch("sys.stderr", io.StringIO()) as stderr, \
             mock.patch.object(usage, "select_events") as select:
            with self.assertRaises(SystemExit) as ctx:
                usage.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(select.call_args_list, [])
        self.assertIn("cannot be combined", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

