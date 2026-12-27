import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from usage import (
    calculate_usage,
    calculate_teammates,
    fetch_tournament_list,
    resolve_event_ids,
    write_csv,
)


MD_TOURNAMENT_LIST = [
    {
        "id": "md-evt-1",
        "game": "VGC",
        "format": "M-D",
        "name": "Chaos League Sunday Slam #121",
        "date": "2026-11-15T12:00:00.000Z",
        "players": 48,
    },
    {
        "id": "md-evt-2",
        "game": "VGC",
        "format": "M-D",
        "name": "Regional Doubles Showdown #3",
        "date": "2026-11-22T13:00:00.000Z",
        "players": 36,
    },
]


class UsageTests(unittest.TestCase):
    def setUp(self):
        sample = Path(__file__).resolve().parent.parent / "sample_standings.json"
        self.standings = json.loads(sample.read_text(encoding="utf-8"))

    def test_missing_sheet_does_not_enter_denominator(self):
        entries, sheets, rows = calculate_usage(self.standings)
        self.assertEqual((entries, sheets), (4, 3))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["usage_pct"] == 66.67 for row in rows))

    def test_top_cut_uses_actual_placing(self):
        entries, sheets, rows = calculate_usage(self.standings[::-1], top_cut=3)
        self.assertEqual((entries, sheets), (3, 2))
        self.assertEqual(rows[0]["pokemon_id"], "sneasler")
        self.assertEqual(rows[0]["usage_pct"], 100.0)

    def test_duplicate_species_counts_only_once(self):
        sheet = self.standings[0]["decklist"]
        sheet.append(sheet[0])
        _, _, rows = calculate_usage(self.standings)
        sneasler = next(row for row in rows if row["pokemon_id"] == "sneasler")
        self.assertEqual(sneasler["teams_with_pokemon"], 2)

    def test_no_usable_sheets(self):
        self.assertEqual(calculate_usage([{"decklist": []}]), (1, 0, []))

    def test_float_placings_are_counted(self):
        standings = [
            {"placing": 1.0, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
            {"placing": 2.0, "decklist": [{"id": "garchomp", "name": "Garchomp"}]},
            {"placing": 3, "decklist": [{"id": "sneasler", "name": "Sneasler"}]},
        ]
        entries, sheets, rows = calculate_usage(standings, top_cut=3)
        self.assertEqual(entries, 3)
        self.assertEqual(sheets, 3)
        self.assertEqual(len(rows), 2)


class TeammatesTests(unittest.TestCase):
    def setUp(self):
        sample = Path(__file__).resolve().parent.parent / "sample_standings.json"
        self.standings = json.loads(sample.read_text(encoding="utf-8"))

    def test_teammates_counts_only_teams_with_target(self):
        teams_with_target, rows = calculate_teammates(self.standings, "sneasler")
        self.assertEqual(teams_with_target, 2)
        self.assertEqual(len(rows), 2)

    def test_teammates_co_occurrence_percentage(self):
        teams_with_target, rows = calculate_teammates(self.standings, "sneasler")
        teammates = {row["pokemon_id"]: row for row in rows}
        self.assertEqual(teammates["rillaboom"]["teammate_pct"], 50.0)
        self.assertEqual(teammates["garchomp"]["teammate_pct"], 50.0)

    def test_teammates_excludes_target_from_list(self):
        _, rows = calculate_teammates(self.standings, "sneasler")
        ids = [row["pokemon_id"] for row in rows]
        self.assertNotIn("sneasler", ids)

    def test_teammates_no_target_found(self):
        teams_with_target, rows = calculate_teammates(self.standings, "pikachu")
        self.assertEqual(teams_with_target, 0)
        self.assertEqual(rows, [])

    def test_teammates_top_cut(self):
        teams_with_target, rows = calculate_teammates(
            self.standings, "sneasler", top_cut=1
        )
        self.assertEqual(teams_with_target, 1)
        self.assertEqual(len(rows), 1)

    def test_teammates_top_cut_float_placings(self):
        standings = [
            {"placing": 1.0, "decklist": [{"id": "sneasler", "name": "Sneasler"}, {"id": "rillaboom", "name": "Rillaboom"}]},
            {"placing": 2.0, "decklist": [{"id": "sneasler", "name": "Sneasler"}, {"id": "garchomp", "name": "Garchomp"}]},
        ]
        teams_with_target, rows = calculate_teammates(standings, "sneasler", top_cut=2)
        self.assertEqual(teams_with_target, 2)
        self.assertEqual(len(rows), 2)

    def test_teammates_sorted_by_count(self):
        _, rows = calculate_teammates(self.standings, "sneasler")
        counts = [row["teams_with_teammate"] for row in rows]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_teammates_invalid_input(self):
        with self.assertRaises(ValueError):
            calculate_teammates("not a list", "sneasler")


class WriteCsvTests(unittest.TestCase):
    def setUp(self):
        sample = Path(__file__).resolve().parent.parent / "sample_standings.json"
        standings = json.loads(sample.read_text(encoding="utf-8"))
        _, _, self.rows = calculate_usage(standings)

    def test_write_csv_creates_file_with_header(self):
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            path = Path(f.name)
        try:
            write_csv(path, self.rows)
            content = path.read_text(encoding="utf-8")
            self.assertIn("pokemon_id", content)
            self.assertIn("usage_pct", content)
        finally:
            path.unlink()

    def test_write_csv_raises_on_empty_rows(self):
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            path = Path(f.name)
        try:
            with self.assertRaises(IndexError):
                write_csv(path, [])
        finally:
            path.unlink()

    def test_write_csv_raises_on_invalid_path(self):
        with self.assertRaises(OSError):
            write_csv(Path("/nonexistent/dir/file.csv"), self.rows)


class ResolveEventIdsTests(unittest.TestCase):
    """resolve_event_ids in usage.py: each event name resolves to its
    tournament ID from the M-D listing, in the same order as the names,
    and an unmatched name, a malformed tournament, or invalid input
    raises ValueError."""

    def test_resolve_names_to_ids_in_order(self):
        resolved = resolve_event_ids(
            MD_TOURNAMENT_LIST,
            ["Chaos League Sunday Slam #121", "Regional Doubles Showdown #3"],
        )
        self.assertEqual(resolved, ["md-evt-1", "md-evt-2"])

    def test_missing_name_raises(self):
        with self.assertRaises(ValueError):
            resolve_event_ids(MD_TOURNAMENT_LIST, ["Nonexistent Event"])

    def test_tournament_missing_id_raises(self):
        with self.assertRaises(ValueError):
            resolve_event_ids(
                [{"name": "Chaos League Sunday Slam #121"}],
                ["Chaos League Sunday Slam #121"],
            )

    def test_tournament_missing_name_raises(self):
        with self.assertRaises(ValueError):
            resolve_event_ids(
                [{"id": "md-evt-1"}],
                ["Chaos League Sunday Slam #121"],
            )

    def test_invalid_tournaments_raises(self):
        with self.assertRaises(ValueError):
            resolve_event_ids("not a list", ["Chaos League Sunday Slam #121"])

    def test_invalid_names_raises(self):
        with self.assertRaises(ValueError):
            resolve_event_ids(MD_TOURNAMENT_LIST, "not a list")

    def test_empty_names_returns_empty(self):
        self.assertEqual(resolve_event_ids(MD_TOURNAMENT_LIST, []), [])


class FetchTournamentListTests(unittest.TestCase):
    """fetch_tournament_list in usage.py: the GET /tournaments URL carries
    the game=VGC filter and optional limit and page pagination parameters,
    and no format filter — regulation matching happens on event names via
    extract_regulation because organizers file most events under CUSTOM."""

    def test_fetch_tournament_list_applies_no_format_filter(self):
        with mock.patch("usage.json.load", return_value=MD_TOURNAMENT_LIST), \
             mock.patch("usage.urlopen") as urlopen:
            result = fetch_tournament_list()
        self.assertEqual(result, MD_TOURNAMENT_LIST)
        request = urlopen.call_args.args[0]
        self.assertIn("game=VGC", request.full_url)
        self.assertNotIn("format=", request.full_url)

    def test_fetch_tournament_list_appends_pagination(self):
        with mock.patch("usage.json.load", return_value=MD_TOURNAMENT_LIST), \
             mock.patch("usage.urlopen") as urlopen:
            fetch_tournament_list(limit=10, page=2)
        request = urlopen.call_args.args[0]
        self.assertIn("limit=10", request.full_url)
        self.assertIn("page=2", request.full_url)


if __name__ == "__main__":
    unittest.main()
