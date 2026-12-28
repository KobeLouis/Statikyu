import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.error import URLError

from regulations import (
    DEFAULT_REGULATION,
    Detection,
    RegulationPeriod,
    best_effort_schedule_periods,
    extract_regulation,
    fetch_regulation_periods,
    latest_regulation,
    parse_regulation_periods,
    regulation_for_date,
)
from storage import init_db, ingest_event
from tests.test_import import _FakeFetchers, _load_fixtures
from usage import select_events


class ExtractRegulationTests(unittest.TestCase):
    """extract_regulation in regulations.py: the M-<letter> token in an event
    name, in any of the spellings organizers actually use (M-D, M_D, M/D,
    M D, MD, case-insensitive), normalized to the canonical M-<letter> form;
    names without a token — including lookalikes inside words — return
    None."""

    def test_reads_every_separator_spelling(self):
        cases = {
            "Chaos League Sunday Slam #121 (M-D)": "M-D",
            "⛩️Chadweezy95-Reg M-D $30": "M-D",
            "VGC Trainer School; champions M/D #3": "M-D",
            "Battle Road M_D Cup": "M-D",
            "Sunday M D Series": "M-D",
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
            [period.regulation for period in periods], ["M-A", "M-B", "M-C", "M-D"]
        )
        ma, md = periods[0], periods[-1]
        self.assertEqual(ma.run, 1)
        self.assertEqual(ma.start, datetime(2026, 4, 8, 2, 0, tzinfo=timezone.utc))
        self.assertEqual(ma.end, datetime(2026, 6, 17, 1, 59, tzinfo=timezone.utc))
        self.assertEqual(md.start, datetime(2026, 12, 2, 1, 59, tzinfo=timezone.utc))
        self.assertEqual(md.end, datetime(2027, 3, 3, 1, 59, tzinfo=timezone.utc))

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
        self.assertEqual([period.run for period in periods], [1, 2])
        self.assertTrue(all(period.regulation == "M-E" for period in periods))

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
        with mock.patch("regulations.json.load", return_value=payload), \
             mock.patch("regulations.urlopen") as urlopen:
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
            "regulations.json.load", return_value={"error": {"code": "missingtitle"}}
        ), mock.patch("regulations.urlopen"):
            with self.assertRaises(ValueError):
                fetch_regulation_periods()


class RegulationForDateTests(unittest.TestCase):
    """regulation_for_date: the run governing a moment — the run
    containing it (a boundary instant belongs to the later run), or, in
    a gap between runs, the one that most recently ended; only moments
    before every period, or unparseable ones, resolve to None."""

    def setUp(self):
        self.periods = [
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
        # Raw dicts are not RegulationPeriods, malformed ones included;
        # only well-formed periods resolve.
        periods = [
            {"regulation": "M-X"},
            {"regulation": "M-Y", "start": "not a datetime", "end": 3},
            self.periods[1],
        ]
        self.assertEqual(
            regulation_for_date(periods, "2026-12-21T00:00:00Z"), "M-D"
        )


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
        result = latest_regulation(
            lambda limit: listing,
            conn=self.conn,
            schedule=self.fetchers.periods,
        )
        self.assertIsInstance(result, Detection)
        return result

    def test_detects_the_majority_regulation(self):
        # The fixture listing holds three M-D events, one M-C event, and
        # one M-B event.
        result = self._detect(self.tournaments)
        self.assertEqual(result.regulation, "M-D")
        self.assertEqual(result.source, "detection")
        self.assertIn("3 of 5", result.evidence)
        # The evidence names the newest M-D event so the UI can show it.
        self.assertIn("Chaos League Sunday Slam #121", result.evidence)
        self.assertIn("2026-12-13", result.evidence)

    def test_small_window_uses_every_event(self):
        # Fewer events than the window: all of them count, nothing is
        # padded or skipped (the Q13 rule).
        result = self._detect(self.tournaments[:2])
        self.assertEqual(result.regulation, "M-D")
        self.assertIn("2 of 2", result.evidence)

    def test_tie_breaks_toward_the_newer_event(self):
        # The format field is irrelevant: the names carry the tokens.
        listing = [
            {"id": "a", "format": "CUSTOM", "name": "Older Tour (M-D)", "date": "2026-10-01T00:00:00.000Z"},
            {"id": "b", "format": "CUSTOM", "name": "Newer Tour (M-B)", "date": "2026-12-01T00:00:00.000Z"},
        ]
        result = self._detect(listing)
        self.assertEqual(result.regulation, "M-B")

    def test_single_event_wins_uncontested(self):
        result = self._detect([self.tournaments[3]])  # the fixture's M-C event
        self.assertEqual(result.regulation, "M-C")
        self.assertIn("1 of 1", result.evidence)

    def test_events_without_tokens_are_skipped(self):
        # Unnamed events neither vote nor dilute the count.
        listing = [
            {"id": "a", "name": "Champions Collective #22", "date": "2026-12-20T00:00:00.000Z"},
            {"id": "b", "name": "Reg M-D Cup", "date": "2026-12-19T00:00:00.000Z"},
            {"id": "c", "name": "Weekly Practice", "date": "2026-12-18T00:00:00.000Z"},
        ]
        result = self._detect(listing)
        self.assertEqual(result.regulation, "M-D")
        self.assertIn("1 of 1", result.evidence)

    def test_name_token_beats_the_format_field(self):
        # Real-world case: "Alpensee Tour (Reg M-D) #88" is filed under
        # format=M-C; the name token wins, and the event beside it that
        # names no regulation is skipped.
        listing = [
            {"id": "a", "format": "M-C", "name": "Alpensee Tour (Reg M-D) #88", "date": "2026-12-14T00:00:00.000Z"},
            {"id": "b", "format": "M-C", "name": "Torneo - Juntada fin de año", "date": "2026-12-20T00:00:00.000Z"},
        ]
        result = self._detect(listing)
        self.assertEqual(result.regulation, "M-D")
        self.assertIn("1 of 1", result.evidence)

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
        self.assertEqual(result.regulation, "M-D")
        self.assertEqual(result.source, "stored-event")
        # The newest stored M-D event is Chaos League Sunday Slam #121.
        self.assertIn("Chaos League Sunday Slam #121", result.evidence)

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
        self.assertEqual(result.regulation, "M-C")
        self.assertEqual(result.source, "stored-event")
        self.assertIn("Older", result.evidence)

    def test_empty_store_and_empty_listing_default_to_md(self):
        result = self._detect([])
        self.assertEqual(result.regulation, DEFAULT_REGULATION)
        self.assertEqual(result.source, "default")

    def test_network_failure_falls_back_to_the_store(self):
        def broken(limit):
            raise URLError("connection refused")

        result = latest_regulation(
            broken,
            conn=self.conn,
            schedule=self.fetchers.periods,
        )
        self.assertEqual(result.source, "default")
        self.assertEqual(result.regulation, DEFAULT_REGULATION)

    def test_malformed_listings_fall_back(self):
        for bad in ("not a list", [{"id": "x"}], [{"format": 7}]):
            result = self._detect(bad)
            self.assertEqual(result.source, "default", msg=repr(bad))

    def test_schedule_is_the_first_source(self):
        # The official schedule answers "what is current" without asking
        # the listing at all.
        periods = [
            RegulationPeriod(
                regulation="M-D",
                run=1,
                start=datetime(2000, 1, 1, tzinfo=timezone.utc),
                end=datetime(2099, 12, 31, tzinfo=timezone.utc),
            ),
        ]

        def exploding(limit):
            raise AssertionError(
                "the listing must not be fetched when the schedule hits"
            )

        result = latest_regulation(
            exploding,
            conn=self.conn,
            schedule=lambda: periods,
        )
        self.assertEqual(result.regulation, "M-D")
        self.assertEqual(result.source, "schedule")
        self.assertIn("Bulbapedia", result.evidence)

    def test_unreachable_schedule_falls_back_to_detection(self):
        def broken():
            raise URLError("connection refused")

        result = latest_regulation(
            lambda limit: self.tournaments,
            conn=self.conn,
            schedule=broken,
        )
        self.assertEqual(result.regulation, "M-D")
        self.assertEqual(result.source, "detection")

    def test_past_the_last_listed_run_falls_through_to_detection(self):
        # All the schedule's runs ended in the past: it has not caught up
        # with the newest regulation, so detection decides.
        periods = [
            RegulationPeriod(
                regulation="M-C",
                run=1,
                start=datetime(2020, 1, 1, tzinfo=timezone.utc),
                end=datetime(2020, 6, 1, tzinfo=timezone.utc),
            ),
        ]
        result = latest_regulation(
            lambda limit: self.tournaments,
            conn=self.conn,
            schedule=lambda: periods,
        )
        self.assertEqual(result.source, "detection")

    def test_instant_between_listed_runs_uses_the_gap_rule(self):
        # Now sits between M-C's end (2020) and a later listed run's end
        # (2099): the schedule is complete there, so the gap rule decides
        # — the run that most recently ended.
        periods = [
            RegulationPeriod(
                regulation="M-C",
                run=1,
                start=datetime(2020, 1, 1, tzinfo=timezone.utc),
                end=datetime(2020, 6, 1, tzinfo=timezone.utc),
            ),
            RegulationPeriod(
                regulation="M-E",
                run=1,
                start=datetime(2090, 1, 1, tzinfo=timezone.utc),
                end=datetime(2099, 1, 1, tzinfo=timezone.utc),
            ),
        ]
        result = latest_regulation(
            lambda limit: self.tournaments,
            conn=self.conn,
            schedule=lambda: periods,
        )
        self.assertEqual(result.source, "schedule")
        self.assertEqual(result.regulation, "M-C")

    def test_schedule_before_its_first_run_falls_through(self):
        # Now falls before the schedule's first run; no run has ended
        # yet, so detection decides.
        periods = [
            RegulationPeriod(
                regulation="M-C",
                run=1,
                start=datetime(2099, 1, 1, tzinfo=timezone.utc),
                end=datetime(2099, 6, 1, tzinfo=timezone.utc),
            ),
        ]
        result = latest_regulation(
            lambda limit: self.tournaments,
            conn=self.conn,
            schedule=lambda: periods,
        )
        self.assertEqual(result.source, "detection")


class BestEffortSchedulePeriodsTests(unittest.TestCase):
    """best_effort_schedule_periods: the chain's and select_events'
    best-effort schedule read — any failure yields an empty list so
    the caller falls through to its next source."""

    def test_url_error_yields_empty(self):
        def broken():
            raise URLError("connection refused")

        self.assertEqual(best_effort_schedule_periods(broken), [])

    def test_value_error_yields_empty(self):
        def malformed():
            raise ValueError("the page moved")

        self.assertEqual(best_effort_schedule_periods(malformed), [])

    def test_non_list_return_yields_empty(self):
        self.assertEqual(best_effort_schedule_periods(lambda: "not a list"), [])
        self.assertEqual(best_effort_schedule_periods(lambda: None), [])


if __name__ == "__main__":
    unittest.main()
