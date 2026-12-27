"""Regulation codes, tokens, and the official regulation schedule.

The regulation an event belongs to is read from its name's token (a
code like M-D) when the name carries one — organizers file most recent
VGC events under format=CUSTOM, so the API's format field is ignored —
and otherwise classified by the event's date against the official
schedule published on Bulbapedia's "Regulation Sets in Pokémon
Champions" page (GLOSSARY.md: Regulation schedule, Regulation token).

This module owns the regulation domain itself and the resolution
orchestration on top of it: latest_regulation walks the settled
fallback chain (official schedule → name-token detection → newest
stored event → default), and best_effort_schedule_periods serves both
that chain and usage.py's select_events. usage.py keeps the Limitless
fetchers (fetch_recent_vgc_events, fetch_tournament_list, ...) and
select_events itself; the schedule fetcher (fetch_regulation_periods)
lives here.
"""

import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, NamedTuple
from urllib.parse import quote
from urllib.request import Request, urlopen

from storage import DEFAULT_DB_PATH, init_db, list_recent_events

# The regulation --regulation selects by default, and the fallback
# latest_regulation returns when no source yields one.
DEFAULT_REGULATION = "M-D"

# How many of the most recent VGC events the latest-regulation detection
# inspects. Fewer events than the window simply means a smaller window
# (GLOSSARY.md: Latest regulation).
DETECTION_WINDOW = 10

# Organizers file most recent VGC events under format=CUSTOM and set the
# listing's format field inconsistently, so a regulation is read from the
# event name instead: a token like M-D, M_D, M/D, M D, or MD
# (case-insensitive, word-bounded; GLOSSARY.md: Regulation token). The
# boundaries keep free text like "DMV Open" or "TEAM GRAPHIC" from
# matching.
REGULATION_PATTERN = re.compile(r"\bM[-_/\s]?([A-Z])\b", re.IGNORECASE)

# The official regulation schedule: Bulbapedia's "Regulation Sets in
# Pokémon Champions" page, read through its MediaWiki API. The page's
# table gives every regulation run's active period in UTC, so the
# current regulation needs no hand maintenance and token-less events
# can be classified by their date (GLOSSARY.md: Regulation schedule).
BULBAPEDIA_API = "https://bulbapedia.bulbagarden.net/w/api.php"
REGULATIONS_PAGE = "Regulation Sets in Pokémon Champions"


class RegulationPeriod(NamedTuple):
    """One active period of one run of a regulation set (GLOSSARY.md:
    Regulation schedule): the run's regulation code and run number, and
    the run's start and end instants in UTC. parse_regulation_periods
    yields these; period_for_date resolves a moment against them.
    """

    regulation: str
    run: int
    start: datetime
    end: datetime


class Detection(NamedTuple):
    """The resolved Latest regulation a fallback source yielded
    (GLOSSARY.md: Detection): the regulation code, which source yielded
    it ("schedule", "detection", "stored-event", or "default"), and the
    display evidence explaining the choice. latest_regulation returns
    these; the CLI and the dashboard show the source and the evidence.
    """

    regulation: str
    source: str
    evidence: str


def extract_regulation(name: str | None) -> str | None:
    """Extract the regulation code an event name carries, if any.

    Organizers set the listing's format field inconsistently — most
    recent VGC events are filed under format=CUSTOM — so the regulation
    is read from the event name instead: a token like M-D, M_D, M/D, M D,
    or MD (case-insensitive, word-bounded; REGULATION_PATTERN). Returns the
    canonical "M-<letter>" form, or None when the name carries no
    regulation token (or is not a string).

    Args:
        name: The event name to scan, e.g. "Alpensee Tour (Reg M-D) #88".

    Returns:
        The canonical regulation code ("M-D"), or None when the name
        carries no regulation token.
    """
    if not isinstance(name, str):
        return None
    match = REGULATION_PATTERN.search(name)
    if match is None:
        return None
    return f"M-{match.group(1).upper()}"


# Bulbapedia's regulation table splits into rows on the |- separator; a
# row names one regulation set and carries its active period(s):
# '''Run 1:'''<br>April 8, 2026<br>02:00 UTC ----- June 17, 2026<br>
# 01:59 UTC. The intro prose also names regulation sets, but only rows
# with a Run period yield periods.
_REGULATION_ROW_PATTERN = re.compile(r"Regulation Set (M-[A-Z])")
_RUN_PERIOD_PATTERN = re.compile(
    r"'''Run (\d+):'''<br>"
    r"([A-Za-z]+ \d{1,2}, \d{4})<br>(\d{1,2}:\d{2}) UTC"
    r"\s*-{3,}\s*"
    r"([A-Za-z]+ \d{1,2}, \d{4})<br>(\d{1,2}:\d{2}) UTC"
)


def _parse_bulba_datetime(date_text: str, time_text: str) -> datetime | None:
    """Parse a Bulbapedia date cell ("April 8, 2026" + "02:00") into UTC.

    Args:
        date_text: The date part of an active-period cell.
        time_text: The time part, already known to be UTC.

    Returns:
        An aware UTC datetime, or None when the cell cannot be parsed.
    """
    try:
        moment = datetime.strptime(f"{date_text} {time_text}", "%B %d, %Y %H:%M")
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc)


def parse_regulation_periods(wikitext: str) -> list[RegulationPeriod]:
    """Parse Bulbapedia's regulation-set table wikitext into active periods.

    Each table row names one regulation set (e.g. M-D) and carries its
    active period(s): a "Run N" cell with a start and an end datetime in
    UTC (via _parse_bulba_datetime). Rows whose dates cannot be parsed
    are skipped, and prose mentions of a regulation set outside a row
    with a Run period yield nothing.

    Args:
        wikitext: The page's wikitext, as returned by the MediaWiki API's
            action=parse&prop=wikitext.

    Returns:
        A list of RegulationPeriod sorted by start. Empty when the
        table yields no parsable periods.

    Raises:
        ValueError: If wikitext is not a string.
    """
    if not isinstance(wikitext, str):
        raise ValueError("Expected the page's wikitext as a string.")
    periods: list[RegulationPeriod] = []
    for row in re.split(r"(?m)^\|-", wikitext):
        name_match = _REGULATION_ROW_PATTERN.search(row)
        if name_match is None:
            continue
        regulation = name_match.group(1)
        for run_match in _RUN_PERIOD_PATTERN.finditer(row):
            start = _parse_bulba_datetime(run_match.group(2), run_match.group(3))
            end = _parse_bulba_datetime(run_match.group(4), run_match.group(5))
            if start is None or end is None:
                continue
            periods.append(
                RegulationPeriod(
                    regulation=regulation,
                    run=int(run_match.group(1)),
                    start=start,
                    end=end,
                )
            )
    periods.sort(
        key=lambda period: (period.start, period.regulation, period.run)
    )
    return periods


def fetch_regulation_periods() -> list[RegulationPeriod]:
    """Download the official regulation schedule from Bulbapedia.

    Reads the "Regulation Sets in Pokémon Champions" page through
    Bulbapedia's MediaWiki API and parses its regulation-set table into
    active periods (parse_regulation_periods): every run of every
    regulation set, with its start and end datetime in UTC. The schedule
    is the authoritative answer to "which regulation is current" — the
    run governing now (the run containing it, or the one that most
    recently ended in a gap) — and lets token-less events be
    classified by their date (GLOSSARY.md: Regulation schedule).

    Returns:
        A non-empty list of RegulationPeriod.

    Raises:
        URLError: If the network request fails.
        ValueError: If the response carries no wikitext or the table
            yields no parsable periods (the page moved or changed shape).
    """
    url = (
        f"{BULBAPEDIA_API}?action=parse&format=json&prop=wikitext"
        f"&page={quote(REGULATIONS_PAGE)}"
    )
    request = Request(url, headers={"User-Agent": "champions-usage-starter/1.0"})
    with urlopen(request, timeout=20) as response:
        payload = json.load(response)
    wikitext = None
    if isinstance(payload, dict):
        parse = payload.get("parse")
        if isinstance(parse, dict):
            wikitext_cell = parse.get("wikitext")
            if isinstance(wikitext_cell, dict):
                wikitext = wikitext_cell.get("*")
    if not isinstance(wikitext, str):
        raise ValueError("Bulbapedia returned no wikitext for the regulation schedule.")
    periods = parse_regulation_periods(wikitext)
    if not periods:
        raise ValueError(
            "The Bulbapedia regulation table yielded no parsable periods."
        )
    return periods


def _utc_datetime(value: Any) -> datetime | None:
    """Normalize an ISO-8601 string or datetime to an aware UTC datetime.

    The Limitless API's dates look like "2026-12-21T19:00:00.000Z"; both
    a "Z" suffix and a numeric offset parse. Naive datetimes are read as
    UTC. Returns None for values that cannot be parsed.

    Args:
        value: An ISO-8601 string or a datetime.

    Returns:
        An aware UTC datetime, or None.
    """
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def period_for_date(
    periods: list[RegulationPeriod], when: str | datetime
) -> RegulationPeriod | None:
    """Return the regulation period governing ``when``, or None.

    Periods are inclusive of both ends. Where two periods meet at the
    same instant — one run's end equals the next run's start, as the
    Bulbapedia table writes it — the later run wins. An instant between
    two runs — after one run's end and before the next run's start —
    counts as the run that most recently ended (an event between M-C's
    end and M-D's start counts as M-C), and so does an instant after
    the last run. Entries that are not well-formed RegulationPeriods
    (not one, no regulation code, non-datetime bounds) are skipped.

    Args:
        periods: RegulationPeriods from parse_regulation_periods or
            fetch_regulation_periods.
        when: The moment to locate: an ISO-8601 string (the Limitless
            API's event dates) or a datetime. Anything else resolves
            to None.

    Returns:
        The governing RegulationPeriod, or None when the moment falls
        before every period or cannot be parsed.
    """
    moment = _utc_datetime(when)
    if moment is None:
        return None
    valid: list[RegulationPeriod] = []
    for period in periods:
        if not isinstance(period, RegulationPeriod):
            continue
        if not period.regulation or not isinstance(period.start, datetime):
            continue
        if not isinstance(period.end, datetime):
            continue
        valid.append(period)
    best: RegulationPeriod | None = None
    for period in valid:
        # A containing period wins; where two periods meet at the same
        # instant, the later run wins.
        if period.start <= moment <= period.end and (
            best is None or period.start > best.start
        ):
            best = period
    if best is not None:
        return best
    # Gap rule: an instant between two runs counts as the run that most
    # recently ended, so does an instant after the last run; only an
    # instant before every run resolves to None.
    ended: RegulationPeriod | None = None
    for period in valid:
        if period.end <= moment and (
            ended is None
            or (period.end, period.start) > (ended.end, ended.start)
        ):
            ended = period
    return ended


def regulation_for_date(
    periods: list[RegulationPeriod], when: str | datetime
) -> str | None:
    """Return the regulation code active on ``when``, or None.

    Convenience wrapper over period_for_date: the regulation governing
    ``when`` — the run containing it, or, in a gap between runs, the
    one that most recently ended.

    Args:
        periods: RegulationPeriods from parse_regulation_periods or
            fetch_regulation_periods.
        when: The moment to locate: an ISO-8601 string or a datetime.

    Returns:
        The regulation code (e.g. "M-D"), or None when no period
        contains ``when``.
    """
    period = period_for_date(periods, when)
    return period.regulation if period is not None else None


def _evidence_when(date: Any) -> str:
    """Format an event date as a detection-evidence suffix.

    Args:
        date: The event's ISO-8601 date string, or anything else.

    Returns:
        The date part (first 10 characters) prefixed with ", ", or an
        empty string when the date is missing or malformed.
    """
    if isinstance(date, str) and date:
        return f", {date[:10]}"
    return ""


def best_effort_schedule_periods(
    periods_fetcher: Callable[[], list[RegulationPeriod]],
) -> list[RegulationPeriod]:
    """Fetch the official regulation schedule, best effort.

    Both the latest-regulation chain and pool selection treat the
    schedule as best effort: when it is unreachable (URLError/OSError)
    or malformed (ValueError, e.g. a moved Bulbapedia page), they fall
    through to their next source — name-token detection and stored
    events for the chain, skipping token-less events for pool
    selection. Returns the parsed periods, or an empty list when the
    schedule is unavailable.

    Args:
        periods_fetcher: Callable () -> regulation periods, e.g.
            fetch_regulation_periods.

    Returns:
        A list of RegulationPeriods, possibly empty.
    """
    try:
        periods = periods_fetcher()
        if not isinstance(periods, list):
            raise ValueError("Expected a list of regulation periods.")
        return periods
    except (OSError, ValueError):
        return []


def latest_regulation(
    recent_events: Callable[[int], list[dict[str, Any]]],
    conn: sqlite3.Connection | None = None,
    schedule: Callable[[], list[RegulationPeriod]] = fetch_regulation_periods,
    db_path: str | Path = DEFAULT_DB_PATH,
    fallback: str = DEFAULT_REGULATION,
) -> Detection:
    """Resolve the regulation in effect for the most recent VGC events.

    The official schedule is the first source: fetch_regulation_periods
    reads Bulbapedia's regulation-set table, and the run governing now
    is the current regulation (source "schedule"); an instant between
    runs counts as the run that most recently ended. When the schedule
    is unreachable, or now falls before its first run or past its last
    listed run (the schedule has not caught up with the newest
    regulation), detection reads the regulation each recent event names — the
    M-<letter> token in its title (extract_regulation) — and picks the
    most frequent across the DETECTION_WINDOW most recent VGC events (or
    all of them when fewer exist); events whose name carries no token
    are skipped, and a tie goes to the newest named event. The listing's
    format field is ignored: organizers file most recent events under
    format=CUSTOM. When detection is unavailable too — network failure,
    empty listing, no named events, or malformed entries — fall back to
    the newest stored event that carries a regulation (walking back
    through recent stored events), and finally to ``fallback``
    (GLOSSARY.md: Latest regulation, Detection). A manually chosen
    regulation (the dashboard selector, --regulation) always wins; this
    function only supplies the default both share.

    Args:
        recent_events: Callable (limit) -> recent VGC tournament
            listing; required. The production adapter is
            usage.fetch_recent_vgc_events.
        conn: An active sqlite3.Connection for the store fallback. Pass
            None to open ``db_path`` (only when the store file exists).
        schedule: Callable () -> regulation periods, defaults to
            fetch_regulation_periods (the Bulbapedia schedule).
        db_path: The snapshot store consulted when ``conn`` is None.
        fallback: The regulation to return when no source yields one.

    Returns:
        A Detection (GLOSSARY.md: Detection) carrying the regulation
        (str), the source that yielded it ("schedule", "detection",
        "stored-event", or "default"), and the evidence (str describing
        why this regulation was chosen, for display).
    """
    # ------------------------------------------------ official schedule
    # The Bulbapedia schedule answers "what is current" authoritatively
    # and skips the listing call on the happy path. It answers only up
    # to the end of its last listed run: past that it has not caught up
    # with the newest regulation, so a past-the-last moment — like any
    # other schedule failure — falls through to name-token detection.
    # Best effort: an empty result means the schedule was unreachable,
    # malformed, or yielded no periods, and detection falls through to
    # name-token detection.
    periods = best_effort_schedule_periods(schedule)
    if periods:
        now = datetime.now(timezone.utc)
        period = period_for_date(periods, now)
        ends = [
            p.end
            for p in periods
            if isinstance(p, RegulationPeriod) and isinstance(p.end, datetime)
        ]
        if period is not None and now <= max(ends):
            start, end = period.start, period.end
            run = period.run
            run_text = f" Run {run}" if isinstance(run, int) else ""
            return Detection(
                regulation=period.regulation,
                source="schedule",
                evidence=(
                    f"official schedule: {period.regulation}{run_text} "
                    f"active {start:%Y-%m-%d} to {end:%Y-%m-%d} (Bulbapedia)"
                ),
            )

    # ------------------------------------------------------- live detection
    try:
        listing = recent_events(DETECTION_WINDOW)
        if not isinstance(listing, list) or any(
            not isinstance(entry, dict) for entry in listing
        ):
            raise ValueError("Expected a list of tournament dicts.")
        if listing:
            # Newest first: ISO dates sort lexicographically, and the
            # stable sort keeps listing order for equal or missing dates.
            ordered = sorted(listing, key=lambda entry: entry.get("date") or "", reverse=True)
            # Only events that name a regulation vote; the format field is
            # ignored because organizers file most events under CUSTOM.
            named: list[tuple[dict[str, Any], str]] = []
            for entry in ordered:
                regulation = extract_regulation(entry.get("name"))
                if regulation:
                    named.append((entry, regulation))
            if named:
                counts: Counter[str] = Counter(regulation for _, regulation in named)
                newest_index: dict[str, int] = {}
                for index, (_, regulation) in enumerate(named):
                    newest_index.setdefault(regulation, index)
                winner = max(counts, key=lambda reg: (counts[reg], -newest_index[reg]))
                newest = named[newest_index[winner]][0]
                date = newest.get("date")
                when = _evidence_when(date)
                return Detection(
                    regulation=winner,
                    source="detection",
                    evidence=(
                        f"{counts[winner]} of {len(named)} recent VGC events "
                        f"name {winner}; newest: "
                        f"{newest.get('name') or newest.get('id') or '?'}{when}"
                    ),
                )
    except (OSError, ValueError):
        # Offline or unusable listing: fall through to the store.
        pass

    # -------------------------------------------------------- store fallback
    own_conn = False
    if conn is None:
        # Never create the store just to read it; an absent store means
        # nothing is stored yet, so go straight to the default.
        if not Path(db_path).exists():
            conn = None
        else:
            try:
                conn = init_db(db_path)
                own_conn = True
            except (OSError, sqlite3.Error):
                conn = None
    if conn is not None:
        try:
            # list_recent_events already skips regulation-less events, so
            # the first row is the newest stored event that carries one.
            recent = list_recent_events(conn, limit=1)
        finally:
            if own_conn:
                conn.close()
        if recent:
            event = recent[0]
            date = event.get("date")
            when = _evidence_when(date)
            return Detection(
                regulation=event["regulation"],
                source="stored-event",
                evidence=(
                    f"newest stored event {event['name'] or event['event_id']}{when}"
                ),
            )

    return Detection(
        regulation=fallback,
        source="default",
        evidence=f"no usable listing or stored events; defaulting to {fallback}",
    )
