"""Tests for the multi-event selection flags on the CLI.

Seams under test: select_events in usage.py, driven by injected fetchers
serving inline tournament and standings data in the shape of the Limitless
API responses, plus the CLI dispatch in usage.main driven by mocked
sys.argv, mocked select_events, and a captured stdout. The fetch_* network
seams stay untested offline, matching the existing convention.

Existing flags are covered too: --from-file, --top-cut, --limit, --csv,
--loadout, and --sets keep working alongside the new --regulation and
--events flags.
"""

import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.error import URLError

import usage
from regulations import Detection, RegulationPeriod
from storage import DEFAULT_DB_PATH
from usage import DEFAULT_REGULATION, select_events

# Inline tournament entries: two M-D events plus one M-C event, mirroring
# the fixture shape but keyed to the IDs the selection tests need. The
# regulation lives in each name (M-D/M-C tokens); #121's format field is
# CUSTOM like real recent events, proving selection reads names, not format.
TOURNAMENT_LIST = [
    {
        "id": "md-evt-1",
        "game": "VGC",
        "format": "CUSTOM",
        "name": "Chaos League Sunday Slam #121 (M-D)",
        "date": "2026-11-15T12:00:00.000Z",
    },
    {
        "id": "md-evt-2",
        "game": "VGC",
        "format": "M-D",
        "name": "Pokestoppable #13 (M-D)",
        "date": "2026-11-22T13:00:00.000Z",
    },
    {
        "id": "mc-evt-1",
        "game": "VGC",
        "format": "M-C",
        "name": "Chaos League Sunday Slam #120 (M-C)",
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

    def listing(self, limit, page):
        """Fake fetcher: the full inline listing on page 1, empty beyond it."""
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

    def periods(self):
        """Fake fetcher: no official schedule; the inline data names
        every event's regulation, so none need date classification."""
        return []


class SelectEventsTests(unittest.TestCase):
    """select_events in usage.py: --regulation picks the regulation and
    --events selects by name. Selection pages through the listing, keeps
    only entries whose name carries the regulation token, ingests each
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
        kwargs.setdefault("periods_fetcher", self.fetchers.periods)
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
        # The selection echoes the event IDs it ingested, so callers can
        # re-query the store for exactly those events.
        self.assertEqual(summary["event_ids"], ["md-evt-1", "md-evt-2"])

    def test_select_events_imports_only_the_named_events(self):
        summary = self._select(names=["Pokestoppable #13 (M-D)"])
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
            entry = by_name["Chaos League Sunday Slam #120 (M-C)"]
            info = get_event_info(conn, entry["id"])
            self.assertIsNotNone(info)
            self.assertEqual(info["regulation"], "M-C")
            self.assertEqual(
                info["source_url"],
                f"https://play.limitlesstcg.com/tournament/{entry['id']}",
            )
            # The M-D events are not selected under the M-C regulation.
            md = by_name["Chaos League Sunday Slam #121 (M-D)"]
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

        def paged(limit, page):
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
            periods_fetcher=self.fetchers.periods,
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
        # The inline listing is fully scanned, so the error must not
        # hint at a scan-cap truncation.
        self.assertNotIn("scan stopped", str(ctx.exception))

    def test_unmatched_name_under_the_scan_cap_hints_at_truncation(self):
        # The scan stops after MAX_LISTING_SCAN events; a name that
        # matches nothing then hints the listing was truncated instead
        # of claiming the event is absent.
        crowded = [
            {
                "id": f"filler-{i}",
                "name": f"Filler {i} (M-D)",
                "date": "2026-01-01T00:00:00.000Z",
            }
            for i in range(usage.MAX_LISTING_SCAN)
        ]

        def paged(limit, page):
            return crowded[(page - 1) * usage.LISTING_LIMIT : page * usage.LISTING_LIMIT]

        with self.assertRaises(ValueError) as ctx:
            select_events(
                regulation="M-D",
                names=["Nonexistent Event"],
                db_path=self.db_path,
                listing_fetcher=paged,
                periods_fetcher=self.fetchers.periods,
                details_fetcher=self.fetchers.details,
                standings_fetcher=self.fetchers.standings,
            )
        message = str(ctx.exception)
        self.assertIn("Nonexistent Event", message)
        self.assertIn(str(usage.MAX_LISTING_SCAN), message)

    def test_details_without_name_fall_back_to_the_listing_name(self):
        from storage import get_event_info, init_db

        # A details response lacking a name must not store None: the
        # listing entry's name is the fallback.
        def nameless_details(event_id):
            entry = next(e for e in self.fetchers.tournaments if e["id"] == event_id)
            return {"date": entry["date"], "format": entry["format"]}

        self.fetchers.details = nameless_details
        self._select(regulation="M-D")
        conn = init_db(self.db_path)
        try:
            by_name = {entry["name"]: entry for entry in self.fetchers.tournaments}
            entry = by_name["Pokestoppable #13 (M-D)"]
            info = get_event_info(conn, entry["id"])
            self.assertIsNotNone(info)
            self.assertEqual(info["name"], entry["name"])
        finally:
            conn.close()

    def test_invalid_regulation_raises_valueerror(self):
        with self.assertRaises(ValueError):
            select_events(regulation="", db_path=self.db_path)
        with self.assertRaises(ValueError):
            select_events(regulation="not a string", db_path=self.db_path)

    def test_invalid_names_raise_valueerror(self):
        with self.assertRaises(ValueError):
            self._select(names=["", "Pokestoppable #13 (M-D)"])
        with self.assertRaises(ValueError):
            self._select(names="not a list")

    def test_listing_entry_missing_id_raises(self):
        self.fetchers.tournaments = [{"name": "Pokestoppable #13 (M-D)"}]
        with self.assertRaises(ValueError):
            self._select()

    def test_listing_that_is_not_a_list_raises(self):
        def broken(limit, page):
            return "not a list" if page == 1 else []

        with self.assertRaises(ValueError):
            select_events(
                regulation=DEFAULT_REGULATION,
                db_path=self.db_path,
                listing_fetcher=broken,
                periods_fetcher=self.fetchers.periods,
                details_fetcher=self.fetchers.details,
                standings_fetcher=self.fetchers.standings,
            )

class SelectEventsScheduleTests(unittest.TestCase):
    """select_events with the official schedule: events whose names carry
    no regulation token are classified by their date against the
    Bulbapedia schedule; a named token always wins over the period; and
    an unreachable schedule restores the old behaviour of skipping
    token-less events."""

    SCHEDULE_PERIODS = [
        RegulationPeriod(
            regulation="M-C",
            run=1,
            start=datetime(2026, 9, 9, 1, 59, tzinfo=timezone.utc),
            end=datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc),
        ),
        RegulationPeriod(
            regulation="M-D",
            run=1,
            start=datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc),
            end=datetime(2027, 3, 3, 1, 59, tzinfo=timezone.utc),
        ),
    ]

    def setUp(self):
        fd = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db_path = Path(fd.name)
        fd.close()
        self.tournaments = [
            # Named token, dated inside the M-D period: enters the M-D pool.
            {"id": "named-md", "name": "Weekly Reg M-D Cup", "date": "2026-12-20T17:00:00.000Z"},
            # No token, dated inside the M-D period: classified M-D by date.
            {"id": "tokenless-md", "name": "Champions Collective #22", "date": "2026-12-21T17:00:00.000Z"},
            # No token, dated inside the M-C period: stays out of the M-D pool.
            {"id": "tokenless-mc", "name": "Old Weekly Practice", "date": "2026-11-15T17:00:00.000Z"},
            # Named M-C although it runs inside the M-D period: the name wins.
            {"id": "named-mc", "name": "Regional (M-C)", "date": "2026-12-19T17:00:00.000Z"},
        ]
        self.standings_map = {
            "named-md": [{"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}]}],
            "tokenless-md": [{"placing": 1, "decklist": [{"id": "garchomp", "name": "Garchomp"}]}],
            "tokenless-mc": [{"placing": 1, "decklist": [{"id": "rillaboom", "name": "Rillaboom"}]}],
            "named-mc": [{"placing": 1, "decklist": [{"id": "lucario", "name": "Lucario"}]}],
        }

    def tearDown(self):
        self.db_path.unlink()

    def _select(self, **kwargs):
        """Run select_events with the schedule and the inline events."""
        kwargs.setdefault("periods_fetcher", lambda: self.SCHEDULE_PERIODS)
        return select_events(
            db_path=self.db_path,
            listing_fetcher=lambda limit, page: self.tournaments if page == 1 else [],
            details_fetcher=lambda event_id: next(
                entry for entry in self.tournaments if entry["id"] == event_id
            ),
            standings_fetcher=lambda event_id: self.standings_map[event_id],
            **kwargs
        )

    def test_tokenless_events_are_classified_by_their_date(self):
        summary = self._select(regulation="M-D")
        # named-md (token) and tokenless-md (date) enter the M-D pool;
        # tokenless-mc falls in the M-C period and named-mc names M-C
        # despite its date, so neither enters.
        self.assertEqual(summary["event_count"], 2)
        self.assertEqual(summary["usable_sheets"], 2)
        self.assertEqual(
            sorted(row["pokemon_id"] for row in summary["rows"]),
            ["garchomp", "sneasler"],
        )

    def test_unreachable_schedule_skips_tokenless_events(self):
        def broken():
            raise URLError("connection refused")

        summary = self._select(regulation="M-D", periods_fetcher=broken)
        # Only the named M-D event enters, exactly as before the schedule
        # existed; the token-less one is skipped.
        self.assertEqual(summary["event_count"], 1)

    def test_tokenless_event_between_runs_counts_as_the_ended_run(self):
        # M-C ends Dec 2, M-D starts Dec 5: a token-less event on Dec 3
        # counts as M-C, the regulation that most recently ended.
        periods = [
            RegulationPeriod(
                regulation="M-C",
                run=1,
                start=datetime(2026, 9, 9, 1, 59, tzinfo=timezone.utc),
                end=datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc),
            ),
            RegulationPeriod(
                regulation="M-D",
                run=1,
                start=datetime(2026, 12, 5, 1, 59, tzinfo=timezone.utc),
                end=datetime(2027, 3, 3, 1, 59, tzinfo=timezone.utc),
            ),
        ]
        self.tournaments = [
            {"id": "gap-event", "name": "Champions Collective #23", "date": "2026-12-03T17:00:00.000Z"},
        ]
        self.standings_map = {
            "gap-event": [{"placing": 1, "decklist": [{"id": "sneasler", "name": "Sneasler"}]}],
        }
        summary = self._select(regulation="M-C", periods_fetcher=lambda: periods)
        self.assertEqual(summary["event_count"], 1)
        self.assertEqual(summary["usable_sheets"], 1)
        self.assertEqual(summary["rows"][0]["pokemon_id"], "sneasler")


class CliDispatchTests(unittest.TestCase):
    """usage.main dispatch: --regulation and --events trigger the
    multi-event selection path, --loadout reports item, ability, nature,
    and move spreads, --sets reports set popularity on either source,
    and --from-file, --top-cut, --limit, and --csv keep working
    alongside them. Output is asserted against a mocked selection
    summary, so the test stays offline."""

    # Inline standings with reported loadout for the --loadout and
    # --sets dispatch tests: three sheets hold sneasler, one reports no
    # ability, two report the same four moves in different orders, and
    # one reports no moves.
    LOADOUT_STANDINGS = [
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
                    "attacks": ["Wave Crash", "Tera Blast", "Dire Claw", "Fake Out"],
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
    ]

    def setUp(self):
        self.summary = {
            "regulation": "M-C",
            "event_count": 2,
            "eligible_entries": 7,
            "usable_sheets": 5,
            "event_ids": ["md-evt-1", "md-evt-2"],
            "rows": [
                {"pokemon": "Sneasler", "teams_with_pokemon": 3, "usage_pct": 60.0},
                {"pokemon": "Garchomp", "teams_with_pokemon": 2, "usage_pct": 40.0},
                {"pokemon": "Rillaboom", "teams_with_pokemon": 2, "usage_pct": 40.0},
            ],
        }
        fd = tempfile.NamedTemporaryFile(suffix=".csv", delete=False)
        self.csv_path = Path(fd.name)
        fd.close()
        fd = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self.loadout_path = Path(fd.name)
        fd.close()

    def tearDown(self):
        self.csv_path.unlink()
        self.loadout_path.unlink()

    def _write_loadout_file(self):
        """Write the inline loadout standings and return the file path."""
        self.loadout_path.write_text(
            json.dumps(self.LOADOUT_STANDINGS), encoding="utf-8"
        )
        return self.loadout_path

    def _run(self, argv):
        """Run usage.main with mocked argv, selection, CSV export, stdout.

        latest_regulation is mocked too: the CLI's default regulation is
        auto-detected (shared with the dashboard), and the dispatch tests
        stay offline.
        """
        with mock.patch("sys.argv", ["usage.py"] + argv), \
             mock.patch.object(usage, "select_events", return_value=self.summary) as select, \
             mock.patch.object(
                 usage,
                 "latest_regulation",
                 return_value=Detection(
                     regulation=DEFAULT_REGULATION,
                     source="default",
                     evidence="mocked detection",
                 ),
             ) as latest, \
             mock.patch.object(usage, "write_csv") as write, \
             mock.patch("sys.stdout", io.StringIO()) as stdout:
            usage.main()
        return select, write, stdout.getvalue(), latest

    def test_events_flag_selects_by_name(self):
        select, _, output, _ = self._run(["--events", "Pokestoppable #13"])
        self.assertEqual(select.call_args.kwargs["names"], ["Pokestoppable #13"])
        self.assertEqual(select.call_args.kwargs["regulation"], DEFAULT_REGULATION)
        self.assertIn("M-D | All standings entries | pooled usage", output)
        self.assertIn("5 usable team sheets from 2 events", output)

    def test_events_without_regulation_uses_the_detected_latest(self):
        # Without --regulation, the CLI shares the dashboard's default:
        # whatever latest_regulation resolves to wins.
        with mock.patch("sys.argv", ["usage.py", "--events", "Pokestoppable #13"]), \
             mock.patch.object(usage, "select_events", return_value=self.summary) as select, \
             mock.patch.object(
                 usage,
                 "latest_regulation",
                 return_value=Detection(
                     regulation="M-C",
                     source="detection",
                     evidence="2 of 3 most recent VGC events",
                 ),
             ), \
             mock.patch("sys.stdout", io.StringIO()) as stdout:
            usage.main()
        self.assertEqual(select.call_args.kwargs["regulation"], "M-C")
        self.assertIn("M-C | All standings entries | pooled usage", stdout.getvalue())
        self.assertIn("2 of 3 most recent VGC events", stdout.getvalue())

    def test_explicit_regulation_skips_detection(self):
        # A manual --regulation always wins and never touches the network.
        select, _, _, latest = self._run(["--regulation", "M-C"])
        self.assertEqual(latest.call_args_list, [])
        self.assertEqual(select.call_args.kwargs["regulation"], "M-C")

    def test_regulation_flag_picks_the_regulation(self):
        select, _, output, _ = self._run(["--regulation", "M-C"])
        self.assertEqual(select.call_args.kwargs["regulation"], "M-C")
        self.assertIsNone(select.call_args.kwargs["names"])
        self.assertIn("M-C | All standings entries | pooled usage", output)

    def test_events_and_regulation_together(self):
        select, _, output, _ = self._run(
            ["--regulation", "M-C", "--events", "Chaos League Sunday Slam #120"]
        )
        self.assertEqual(
            select.call_args.kwargs["names"], ["Chaos League Sunday Slam #120"]
        )
        self.assertEqual(select.call_args.kwargs["regulation"], "M-C")
        self.assertIn("M-C | All standings entries | pooled usage", output)

    def test_selection_writes_to_the_default_store(self):
        select, _, _, _ = self._run(["--events", "Pokestoppable #13"])
        self.assertEqual(select.call_args.kwargs["db_path"], DEFAULT_DB_PATH)

    def test_top_cut_flag_reaches_the_selection(self):
        select, _, output, _ = self._run(["--events", "Pokestoppable #13", "--top-cut", "4"])
        self.assertEqual(select.call_args.kwargs["top_cut"], 4)
        self.assertIn("Top 4 | pooled usage", output)

    def test_limit_flag_truncates_terminal_rows(self):
        _, _, output, _ = self._run(["--regulation", "M-C", "--limit", "1"])
        self.assertIn("Sneasler", output)
        self.assertNotIn("Garchomp", output)

    def test_csv_flag_writes_the_full_ranking(self):
        _, write, output, _ = self._run(["--regulation", "M-C", "--csv", str(self.csv_path)])
        self.assertEqual(write.call_args.args[1], self.summary["rows"])
        self.assertIn("Saved 3 rows", output)

    def test_empty_rows_skip_the_csv_export(self):
        self.summary["rows"] = []
        _, write, output, _ = self._run(["--regulation", "M-C", "--csv", str(self.csv_path)])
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

    def test_loadout_flag_reports_all_four_spreads(self):
        path = self._write_loadout_file()
        _, _, output, _ = self._run(["--from-file", str(path), "--loadout", "sneasler"])
        self.assertIn("loadout of sneasler", output)
        self.assertIn("3 usable team sheets contained sneasler.", output)
        # Each spread states its own sample size: the third sheet
        # reports no ability, so its denominator is 2, not 3.
        self.assertIn("Item — 3 sheets reporting", output)
        self.assertIn("Ability — 2 sheets reporting", output)
        self.assertIn("Nature — 3 sheets reporting", output)
        self.assertIn("Focus Sash", output)
        self.assertIn("Leftovers", output)
        self.assertIn("Technician", output)
        # The neutral slice shows the exact natures as subrows.
        self.assertIn("Neutral", output)
        self.assertIn("Hardy", output)
        self.assertIn("Docile", output)
        self.assertIn("Jolly", output)
        # The move spread is membership-based and states that its
        # shares can sum past 100%; only two sheets report moves.
        self.assertIn(
            "Moves — 2 sheets reporting (membership-based; shares can sum past 100%)",
            output,
        )
        self.assertIn("Fake Out", output)
        self.assertIn("Wave Crash", output)

    def test_loadout_top_cut_changes_the_header_and_cohort(self):
        path = self._write_loadout_file()
        _, _, output, _ = self._run(
            ["--from-file", str(path), "--loadout", "sneasler", "--top-cut", "2"]
        )
        self.assertIn("Top 2 | loadout of sneasler", output)
        self.assertIn("2 usable team sheets contained sneasler.", output)

    def test_loadout_limit_truncates_slice_rows(self):
        path = self._write_loadout_file()
        _, _, output, _ = self._run(
            ["--from-file", str(path), "--loadout", "sneasler", "--limit", "1"]
        )
        self.assertIn("Focus Sash", output)
        self.assertNotIn("Leftovers", output)

    def test_loadout_csv_writes_flat_rows_for_every_attribute(self):
        path = self._write_loadout_file()
        _, write, output, _ = self._run(
            ["--from-file", str(path), "--loadout", "sneasler", "--csv", str(self.csv_path)]
        )
        rows = write.call_args.args[1]
        # 2 item slices + 1 ability slice + 3 nature rows (the Neutral
        # slice contributes its two exact natures, plus Jolly) + 4 move
        # slices.
        self.assertEqual(len(rows), 10)
        by_value = {(row["attribute"], row["value"]): row for row in rows}
        self.assertEqual(by_value[("item", "Focus Sash")]["slice"], "Focus Sash")
        self.assertEqual(by_value[("nature", "Docile")]["slice"], "Neutral")
        self.assertEqual(by_value[("nature", "Jolly")]["slice"], "Jolly")
        self.assertEqual(by_value[("moves", "Fake Out")]["sheets_with_value"], 2)
        self.assertIn("Saved 10 rows", output)

    def test_loadout_multi_event_path_uses_the_stored_selection(self):
        # The named selection resolved to one event; the spreads must be
        # computed over exactly that stored event.
        self.summary["event_ids"] = ["md-evt-2"]
        calls = []
        move_calls = []

        def fake_loadout(conn, event_ids, target_id, attribute, top_cut=None):
            calls.append((conn, tuple(event_ids), target_id, attribute, top_cut))
            if attribute == "item":
                return (
                    3,
                    3,
                    [{"value": "Focus Sash", "sheets_with_value": 3, "share_pct": 100.0}],
                )
            if attribute == "ability":
                return (
                    3,
                    2,
                    [{"value": "Technician", "sheets_with_value": 2, "share_pct": 100.0}],
                )
            return (
                3,
                3,
                [
                    {
                        "value": "Neutral",
                        "sheets_with_value": 3,
                        "share_pct": 100.0,
                        "reported": [],
                    }
                ],
            )

        def fake_move_spread(conn, event_ids, target_id, top_cut=None):
            move_calls.append((conn, tuple(event_ids), target_id, top_cut))
            return (
                3,
                2,
                [{"value": "Fake Out", "sheets_with_value": 2, "share_pct": 100.0}],
            )

        with mock.patch(
            "sys.argv", ["usage.py", "--events", "Pokestoppable #13", "--loadout", "sneasler"]
        ), \
             mock.patch.object(usage, "select_events", return_value=self.summary), \
             mock.patch.object(
                 usage,
                 "latest_regulation",
                 return_value=Detection(
                     regulation=DEFAULT_REGULATION,
                     source="default",
                     evidence="mocked detection",
                 ),
             ), \
             mock.patch.object(usage, "init_db") as init, \
             mock.patch.object(usage, "loadout_from_store", side_effect=fake_loadout), \
             mock.patch.object(
                 usage, "move_spread_from_store", side_effect=fake_move_spread
             ), \
             mock.patch("sys.stdout", io.StringIO()) as stdout:
            usage.main()
        # One call per attribute, over exactly the selected events.
        self.assertEqual([call[3] for call in calls], ["item", "ability", "nature"])
        self.assertTrue(
            all(call[1] == ("md-evt-2",) and call[2] == "sneasler" for call in calls)
        )
        # The move spread is computed over the same stored selection.
        self.assertEqual(len(move_calls), 1)
        self.assertEqual(move_calls[0][1], ("md-evt-2",))
        self.assertEqual(move_calls[0][2], "sneasler")
        self.assertEqual(init.call_args.args[0], DEFAULT_DB_PATH)
        output = stdout.getvalue()
        self.assertIn("M-D | All standings entries | loadout of sneasler", output)
        self.assertIn("3 usable team sheets contained sneasler.", output)
        self.assertIn("Item — 3 sheets reporting", output)
        self.assertIn("Moves — 2 sheets reporting", output)
        # The loadout flag replaces the pooled-usage table.
        self.assertNotIn("pooled usage", output)

    def test_loadout_and_teammates_are_mutually_exclusive(self):
        with mock.patch(
            "sys.argv", ["usage.py", "--loadout", "sneasler", "--teammates", "garchomp"]
        ), \
             mock.patch("sys.stderr", io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                usage.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("not allowed with", stderr.getvalue())

    def test_loadout_target_absent_skips_the_csv_export(self):
        path = self._write_loadout_file()
        _, write, output, _ = self._run(
            ["--from-file", str(path), "--loadout", "mew", "--csv", str(self.csv_path)]
        )
        self.assertIn("No loadout to report", output)
        self.assertEqual(write.call_args_list, [])

    def test_sets_flag_reports_set_popularity(self):
        path = self._write_loadout_file()
        _, _, output, _ = self._run(["--from-file", str(path), "--sets", "sneasler"])
        self.assertIn("sets of sneasler", output)
        self.assertIn("3 usable team sheets contained sneasler.", output)
        self.assertIn("Sets — 3 usable sheets", output)
        # Set identity ignores move order and collapses neutral natures:
        # the Jolly sheet stands alone, the Hardy sheet collapses into a
        # Neutral set with the same moves, and the bare Leftovers sheet
        # is its own set. Each holds one of the 3 usable sheets.
        self.assertIn(
            "Focus Sash | Technician | Jolly | "
            "Dire Claw, Fake Out, Tera Blast, Wave Crash",
            output,
        )
        self.assertIn("Focus Sash | Technician | Neutral |", output)
        self.assertIn("Leftovers | — | Neutral | —", output)
        self.assertIn("33.33%", output)

    def test_sets_top_cut_changes_the_header_and_cohort(self):
        path = self._write_loadout_file()
        _, _, output, _ = self._run(
            ["--from-file", str(path), "--sets", "sneasler", "--top-cut", "2"]
        )
        self.assertIn("Top 2 | sets of sneasler", output)
        self.assertIn("2 usable team sheets contained sneasler.", output)
        # Within the cut, only the two Focus Sash sheets remain: the
        # Jolly and Neutral sets each hold one of the 2 usable sheets.
        self.assertIn("Sets — 2 usable sheets", output)
        self.assertIn("Focus Sash | Technician | Jolly |", output)
        self.assertNotIn("Leftovers", output)

    def test_sets_limit_truncates_rows(self):
        path = self._write_loadout_file()
        _, _, output, _ = self._run(
            ["--from-file", str(path), "--sets", "sneasler", "--limit", "1"]
        )
        self.assertIn("Focus Sash | Technician | Jolly |", output)
        self.assertNotIn("Leftovers", output)

    def test_sets_csv_writes_flat_rows(self):
        path = self._write_loadout_file()
        _, write, output, _ = self._run(
            ["--from-file", str(path), "--sets", "sneasler", "--csv", str(self.csv_path)]
        )
        rows = write.call_args.args[1]
        # One row per set: the two Focus Sash sets and the bare
        # Leftovers set.
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            set(rows[0]),
            {"item", "ability", "nature", "moves", "sheets_with_set", "share_pct"},
        )
        by_item = {row["item"]: row for row in rows}
        self.assertEqual(by_item["Leftovers"]["ability"], "")
        self.assertEqual(by_item["Leftovers"]["moves"], "")
        self.assertEqual(by_item["Leftovers"]["nature"], "Neutral")
        self.assertEqual(
            by_item["Focus Sash"]["moves"],
            "Dire Claw, Fake Out, Tera Blast, Wave Crash",
        )
        self.assertIn("Saved 3 rows", output)

    def test_sets_target_absent_skips_the_csv_export(self):
        path = self._write_loadout_file()
        _, write, output, _ = self._run(
            ["--from-file", str(path), "--sets", "mew", "--csv", str(self.csv_path)]
        )
        self.assertIn("No sets to report", output)
        self.assertEqual(write.call_args_list, [])

    def test_sets_multi_event_path_uses_the_stored_selection(self):
        # The named selection resolved to one event; the sets must be
        # computed over exactly that stored event.
        self.summary["event_ids"] = ["md-evt-2"]
        calls = []

        def fake_sets(conn, event_ids, target_id, top_cut=None):
            calls.append((conn, tuple(event_ids), target_id, top_cut))
            return (
                2,
                [
                    {
                        "item": "Focus Sash",
                        "ability": "Technician",
                        "nature": "Jolly",
                        "moves": ["Fake Out", "Dire Claw"],
                        "sheets_with_set": 2,
                        "share_pct": 100.0,
                    },
                ],
            )

        with mock.patch(
            "sys.argv", ["usage.py", "--events", "Pokestoppable #13", "--sets", "sneasler"]
        ), \
             mock.patch.object(usage, "select_events", return_value=self.summary), \
             mock.patch.object(
                 usage,
                 "latest_regulation",
                 return_value=Detection(
                     regulation=DEFAULT_REGULATION,
                     source="default",
                     evidence="mocked detection",
                 ),
             ), \
             mock.patch.object(usage, "init_db") as init, \
             mock.patch.object(usage, "sets_from_store", side_effect=fake_sets), \
             mock.patch("sys.stdout", io.StringIO()) as stdout:
            usage.main()
        # The sets are computed over exactly the selected events.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], ("md-evt-2",))
        self.assertEqual(calls[0][2], "sneasler")
        self.assertEqual(init.call_args.args[0], DEFAULT_DB_PATH)
        output = stdout.getvalue()
        self.assertIn("M-D | All standings entries | sets of sneasler", output)
        self.assertIn("2 usable team sheets contained sneasler.", output)
        self.assertIn("Focus Sash | Technician | Jolly | Fake Out, Dire Claw", output)
        # The sets flag replaces the pooled-usage table.
        self.assertNotIn("pooled usage", output)

    def test_sets_and_loadout_are_mutually_exclusive(self):
        with mock.patch(
            "sys.argv", ["usage.py", "--sets", "sneasler", "--loadout", "sneasler"]
        ), \
             mock.patch("sys.stderr", io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                usage.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("not allowed with", stderr.getvalue())

    def test_sets_and_teammates_are_mutually_exclusive(self):
        with mock.patch(
            "sys.argv", ["usage.py", "--sets", "sneasler", "--teammates", "garchomp"]
        ), \
             mock.patch("sys.stderr", io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                usage.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("not allowed with", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

