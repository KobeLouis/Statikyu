import json
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock
from pathlib import Path

from usage import (
    calculate_usage,
    calculate_teammates,
    extract_regulation,
    fetch_regulation_periods,
    fetch_tournament_list,
    parse_regulation_periods,
    regulation_for_date,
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


class ExtractRegulationTests(unittest.TestCase):
    """extract_regulation in usage.py: the M-<letter> token in an event
    name, in any of the spellings organizers actually use (M-D, M_D, M/D,
    MD, case-insensitive), normalized to the canonical M-<letter> form;
    names without a token — including lookalikes inside words — return
    None."""

    def test_reads_every_separator_spelling(self):
        cases = {
            "Chaos League Sunday Slam #121 (M-D)": "M-D",
            "⛩️Chadweezy95-Reg M-D $30": "M-D",
            "VGC Trainer School; champions M/D #3": "M-D",
            "Battle Road M_D Cup": "M-D",
            "MD Spain Open": "M-D",
            "reg m-d weekly": "M-D",
            "Palafin Pals Jet Punch Series Reg M-B #5": "M-B",
            "Future Regulation M-E Kickoff": "M-E",
        }
        for name, expected in cases.items():
            self.assertEqual(extract_regulation(name), expected, msg=name)

    def test_ignores_lookalikes_and_missing_tokens(self):
        for name in (
            "Champions Collective #22",
            "DMV Open 4",
            "TEAM GRAPHIC CUP",
            "METAVGC ARENA #8",
            "SHAYMIN FC",
            "Mega Delay Weekly",
            "",
        ):
            self.assertIsNone(extract_regulation(name), msg=name)

    def test_first_token_wins(self):
        self.assertEqual(
            extract_regulation("Champions M/D #3 (Reg M-C)"), "M-D"
        )

    def test_non_string_returns_none(self):
        self.assertIsNone(extract_regulation(None))
        self.assertIsNone(extract_regulation(7))


class RegulationScheduleTests(unittest.TestCase):
    """The Bulbapedia regulation schedule: parse_regulation_periods reads
    the recorded page's table into active periods; fetch_regulation_periods
    requests the page's wikitext through the MediaWiki API."""

    WIKITEXT_FIXTURE = (
        Path(__file__).resolve().parent / "fixtures" / "regulation_sets_wikitext.txt"
    )

    def setUp(self):
        self.wikitext = self.WIKITEXT_FIXTURE.read_text(encoding="utf-8")

    def test_parses_every_run_of_the_recorded_page(self):
        periods = parse_regulation_periods(self.wikitext)
        self.assertEqual(
            [period["regulation"] for period in periods], ["M-A", "M-B", "M-C", "M-D"]
        )
        ma, md = periods[0], periods[-1]
        self.assertEqual(ma["run"], 1)
        self.assertEqual(ma["start"], datetime(2026, 4, 8, 2, 0, tzinfo=timezone.utc))
        self.assertEqual(ma["end"], datetime(2026, 6, 17, 1, 59, tzinfo=timezone.utc))
        self.assertEqual(md["start"], datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc))
        self.assertEqual(md["end"], datetime(2027, 3, 3, 1, 59, tzinfo=timezone.utc))

    def test_prose_mentions_yield_no_phantom_periods(self):
        # The page's intro names Regulation Set M-A in prose; only table
        # rows with a Run period yield periods, so the count stays 4.
        wikitext = "using [[Regulation Set M-A]]\n" + self.wikitext
        self.assertEqual(len(parse_regulation_periods(wikitext)), 4)

    def test_parses_multiple_runs_and_ignores_trailing_notes(self):
        wikitext = (
            "|-\n| '''[[Regulation Set M-E]]'''\n"
            "| '''Run 1:'''<br>January 1, 2027<br>02:00 UTC\n-----\n"
            "March 1, 2027<br>01:59 UTC<br>'''(59 days)'''\n"
            "|-\n| '''[[Regulation Set M-E]]'''\n"
            "| '''Run 2:'''<br>March 1, 2027<br>02:00 UTC\n-----\n"
            "May 1, 2027<br>01:59 UTC\n"
        )
        periods = parse_regulation_periods(wikitext)
        self.assertEqual([period["run"] for period in periods], [1, 2])
        self.assertTrue(all(period["regulation"] == "M-E" for period in periods))

    def test_unparsable_dates_yield_no_periods(self):
        wikitext = (
            "|-\n| '''[[Regulation Set M-Z]]'''\n"
            "| '''Run 1:'''<br>Sometime soon<br>02:00 UTC\n-----\n"
            "Later<br>01:59 UTC\n"
        )
        self.assertEqual(parse_regulation_periods(wikitext), [])

    def test_non_string_wikitext_raises(self):
        with self.assertRaises(ValueError):
            parse_regulation_periods(None)

    def test_fetch_requests_the_regulations_page_wikitext(self):
        payload = {"parse": {"wikitext": {"*": self.wikitext}}}
        with mock.patch("usage.json.load", return_value=payload), \
             mock.patch("usage.urlopen") as urlopen:
            periods = fetch_regulation_periods()
        request = urlopen.call_args.args[0]
        self.assertIn("bulbapedia.bulbagarden.net/w/api.php", request.full_url)
        self.assertIn("action=parse", request.full_url)
        self.assertIn("prop=wikitext", request.full_url)
        self.assertIn(
            "page=Regulation%20Sets%20in%20Pok%C3%A9mon%20Champions",
            request.full_url,
        )
        self.assertEqual(len(periods), 4)

    def test_fetch_raises_without_wikitext(self):
        with mock.patch(
            "usage.json.load", return_value={"error": {"code": "missingtitle"}}
        ), mock.patch("usage.urlopen"):
            with self.assertRaises(ValueError):
                fetch_regulation_periods()


class RegulationForDateTests(unittest.TestCase):
    """regulation_for_date: the run governing a moment — the run
    containing it (a boundary instant belongs to the later run), or, in
    a gap between runs, the one that most recently ended; only moments
    before every period, or unparseable ones, resolve to None."""

    def setUp(self):
        self.periods = [
            {
                "regulation": "M-C",
                "run": 1,
                "start": datetime(2026, 9, 9, 1, 59, tzinfo=timezone.utc),
                "end": datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc),
            },
            {
                "regulation": "M-D",
                "run": 1,
                "start": datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc),
                "end": datetime(2027, 3, 3, 1, 59, tzinfo=timezone.utc),
            },
        ]

    def test_mid_period_resolves(self):
        self.assertEqual(
            regulation_for_date(self.periods, "2026-12-21T17:30:00.000Z"), "M-D"
        )
        self.assertEqual(
            regulation_for_date(self.periods, "2026-10-01T00:00:00Z"), "M-C"
        )

    def test_boundary_moment_belongs_to_the_later_run(self):
        # M-C's end equals M-D's start; the instant belongs to M-D.
        self.assertEqual(
            regulation_for_date(self.periods, "2026-12-02T01:59:00Z"), "M-D"
        )
        self.assertEqual(
            regulation_for_date(self.periods, "2026-12-02T01:58:59Z"), "M-C"
        )

    def test_before_every_period_is_none(self):
        self.assertIsNone(regulation_for_date(self.periods, "2026-08-01T00:00:00Z"))

    def test_after_the_last_period_counts_as_the_last_ended_run(self):
        self.assertEqual(
            regulation_for_date(self.periods, "2027-04-01T00:00:00Z"), "M-D"
        )

    def test_gap_between_runs_counts_as_the_most_recently_ended_run(self):
        # M-C ends Dec 2 and M-D starts Dec 5: an instant in between
        # counts as M-C, the regulation that most recently ended.
        periods = [
            {
                "regulation": "M-C",
                "run": 1,
                "start": datetime(2026, 9, 9, 1, 59, tzinfo=timezone.utc),
                "end": datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc),
            },
            {
                "regulation": "M-D",
                "run": 1,
                "start": datetime(2026, 12, 5, 1, 59, tzinfo=timezone.utc),
                "end": datetime(2027, 3, 3, 1, 59, tzinfo=timezone.utc),
            },
        ]
        self.assertEqual(
            regulation_for_date(periods, "2026-12-03T12:00:00Z"), "M-C"
        )
        # The instant just after M-C's end still counts as M-C...
        self.assertEqual(
            regulation_for_date(periods, "2026-12-02T01:59:01Z"), "M-C"
        )
        # ...while M-D's own start instant belongs to M-D.
        self.assertEqual(
            regulation_for_date(periods, "2026-12-05T01:59:00Z"), "M-D"
        )

    def test_unparseable_moments_are_none(self):
        for bad in (None, "not a date", 7, ""):
            self.assertIsNone(regulation_for_date(self.periods, bad), msg=repr(bad))

    def test_naive_datetime_is_read_as_utc(self):
        self.assertEqual(
            regulation_for_date(self.periods, datetime(2026, 12, 21, 12, 0)), "M-D"
        )

    def test_malformed_periods_are_skipped(self):
        periods = [
            {"regulation": "M-X"},
            {"regulation": "M-Y", "start": "not a datetime", "end": 3},
            self.periods[1],
        ]
        self.assertEqual(
            regulation_for_date(periods, "2026-12-21T00:00:00Z"), "M-D"
        )


if __name__ == "__main__":
    unittest.main()
