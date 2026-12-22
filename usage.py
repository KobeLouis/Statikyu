"""Count how often Pokémon appear on published Limitless tournament teams.

Fetches standings from the Limitless Play API (or a local JSON file),
calculates per-species usage rates and teammate co-occurrence, and
outputs a ranked table or CSV.

Only teams with usable decklists count. A species appears at most once
per team.

Example:
    # Analyze Sneasler's teammates on the default event.
    $ python usage.py --teammates sneasler --top-cut 8 --csv teammates.csv

    # Pool usage across every event in one regulation.
    $ python usage.py --regulation M-D --top-cut 8
"""

import argparse
import csv
import json
import re
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from analytics import (
    calculate_pooled_usage,
    calculate_teammates,
    calculate_usage,
)
from storage import (
    get_standings,
    init_db,
    ingest_event,
    list_event_ids,
    list_recent_events,
)


DEFAULT_EVENT = "6af8de97b2fccaf0272d2840"

# The regulation the tournament listing filters to by default, and the
# regulation --regulation selects by default.
DEFAULT_REGULATION = "M-D"

# The SQLite snapshot store the multi-event selection writes to. The data/
# directory is gitignored, so select_events creates its parent folder.
DEFAULT_DB_PATH = "data/statikyu.db"

API_ROOT = "https://play.limitlesstcg.com/api/tournaments"

# The public tournament URL shape documented in README.md; select_events
# records it as each event's source_url.
TOURNAMENT_URL_ROOT = "https://play.limitlesstcg.com/tournament"

# The /tournaments endpoint returns the 50 most recent entries by default;
# select_events pages with the same limit.
LISTING_LIMIT = 50

# How many of the most recent VGC events the latest-regulation detection
# inspects. Fewer events than the window simply means a smaller window
# (GLOSSARY.md: Latest regulation).
DETECTION_WINDOW = 10

# Organizers file most recent VGC events under format=CUSTOM and set the
# listing's format field inconsistently, so a regulation is read from the
# event name instead: a token like M-D, M_D, M/D, or MD (case-insensitive,
# word-bounded; GLOSSARY.md: Regulation token). The boundaries keep free
# text like "DMV Open" or "TEAM GRAPHIC" from matching.
REGULATION_PATTERN = re.compile(r"\bM[-_/\s]?([A-Z])\b", re.IGNORECASE)

# How many recent listing events select_events scans when matching
# regulations by name. The listing is unfiltered, so a regulation's
# events can sit anywhere in it; the cap (4 pages of LISTING_LIMIT)
# bounds both the scan and the import.
MAX_LISTING_SCAN = 4 * LISTING_LIMIT

# The official regulation schedule: Bulbapedia's "Regulation Sets in
# Pokémon Champions" page, read through its MediaWiki API. The page's
# table gives every regulation run's active period in UTC, so the
# current regulation needs no hand maintenance and token-less events
# can be classified by their date (GLOSSARY.md: Regulation schedule).
BULBAPEDIA_API = "https://bulbapedia.bulbagarden.net/w/api.php"
REGULATIONS_PAGE = "Regulation Sets in Pokémon Champions"


def fetch_tournament_details(event_id: str) -> dict[str, Any]:
    """Download one event's details, including the name and date.

    Args:
        event_id: The Limitless tournament ID.

    Returns:
        A dict with tournament metadata from the API.

    Raises:
        URLError: If the network request fails.
    """
    url = f"{API_ROOT}/{quote(event_id, safe='')}/details"
    request = Request(url, headers={"User-Agent": "champions-usage-starter/1.0"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def fetch_standings(event_id: str) -> list[dict[str, Any]]:
    """Download one event's standings. The API calls a team sheet 'decklist'.

    Args:
        event_id: The Limitless tournament ID.

    Returns:
        A list of standings entry dicts, each containing placings and
        optional decklist data.

    Raises:
        URLError: If the network request fails.
    """
    url = f"{API_ROOT}/{quote(event_id, safe='')}/standings"
    request = Request(url, headers={"User-Agent": "champions-usage-starter/1.0"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def fetch_tournament_list(
    limit: int | None = None,
    page: int | None = None,
) -> list[dict[str, Any]]:
    """Download the recent VGC tournament listing, one page per call.

    Fetches the listing select_events matches names against. No format
    filter is applied: organizers file most recent events under
    format=CUSTOM, so regulation matching happens on event names via
    extract_regulation instead of the API's format= parameter. Pagination
    via limit and page fetches one page per call; repeated calls with
    successive pages scan deeper into the listing.

    Args:
        limit: Optional page size. Pass None for the API default.
        page: Optional page number. Pass None for the API default.

    Returns:
        A list of tournament dicts, each with an ``id``, ``name``,
        ``format``, and ``date`` key.

    Raises:
        URLError: If the network request fails.
    """
    query = "game=VGC"
    if limit is not None:
        query += f"&limit={limit}"
    if page is not None:
        query += f"&page={page}"
    url = f"{API_ROOT}?{query}"
    request = Request(url, headers={"User-Agent": "champions-usage-starter/1.0"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def fetch_recent_vgc_events(limit: int = DETECTION_WINDOW) -> list[dict[str, Any]]:
    """Download the most recent VGC tournaments across every regulation.

    The same unfiltered listing fetch_tournament_list pages through,
    limited to the newest ``limit`` events: latest-regulation detection
    has to see which regulations the newest events actually name before
    it knows which regulation is current.

    Args:
        limit: How many recent events to fetch (default: DETECTION_WINDOW).

    Returns:
        A list of tournament dicts, each with an ``id``, ``name``,
        ``format``, and ``date`` key.

    Raises:
        URLError: If the network request fails.
    """
    return fetch_tournament_list(limit=limit)


def extract_regulation(name: str | None) -> str | None:
    """Extract the regulation code an event name carries, if any.

    Organizers set the listing's format field inconsistently — most
    recent VGC events are filed under format=CUSTOM — so the regulation
    is read from the event name instead: a token like M-D, M_D, M/D, or
    MD (case-insensitive, word-bounded; REGULATION_PATTERN). Returns the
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


def parse_regulation_periods(wikitext: str) -> list[dict[str, Any]]:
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
        A list of period dicts sorted by start, each with regulation
        (str), run (int), start (aware UTC datetime), and end (aware UTC
        datetime). Empty when the table yields no parsable periods.

    Raises:
        ValueError: If wikitext is not a string.
    """
    if not isinstance(wikitext, str):
        raise ValueError("Expected the page's wikitext as a string.")
    periods: list[dict[str, Any]] = []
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
                {
                    "regulation": regulation,
                    "run": int(run_match.group(1)),
                    "start": start,
                    "end": end,
                }
            )
    periods.sort(
        key=lambda period: (period["start"], period["regulation"], period["run"])
    )
    return periods


def fetch_regulation_periods() -> list[dict[str, Any]]:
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
        A non-empty list of period dicts (regulation, run, start, end).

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
    periods: list[dict[str, Any]], when: Any
) -> dict[str, Any] | None:
    """Return the regulation period governing ``when``, or None.

    Periods are inclusive of both ends. Where two periods meet at the
    same instant — one run's end equals the next run's start, as the
    Bulbapedia table writes it — the later run wins. An instant between
    two runs — after one run's end and before the next run's start —
    counts as the run that most recently ended (an event between M-C's
    end and M-D's start counts as M-C), and so does an instant after
    the last run. Malformed period entries (missing or non-datetime
    bounds, no regulation code) are skipped.

    Args:
        periods: Period dicts from parse_regulation_periods or
            fetch_regulation_periods.
        when: The moment to locate: an ISO-8601 string (the Limitless
            API's event dates) or a datetime.

    Returns:
        The governing period dict, or None when the moment falls before
        every period or cannot be parsed.
    """
    moment = _utc_datetime(when)
    if moment is None:
        return None
    valid: list[tuple[dict[str, Any], datetime, datetime]] = []
    for period in periods:
        if not isinstance(period, dict):
            continue
        regulation = period.get("regulation")
        start, end = period.get("start"), period.get("end")
        if not isinstance(regulation, str) or not regulation:
            continue
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            continue
        valid.append((period, start, end))
    best: tuple[dict[str, Any], datetime, datetime] | None = None
    for period, start, end in valid:
        # A containing period wins; where two periods meet at the same
        # instant, the later run wins.
        if start <= moment <= end and (best is None or start > best[1]):
            best = (period, start, end)
    if best is not None:
        return best[0]
    # Gap rule: an instant between two runs counts as the run that most
    # recently ended, so does an instant after the last run; only an
    # instant before every run resolves to None.
    ended: tuple[dict[str, Any], datetime, datetime] | None = None
    for period, start, end in valid:
        if end <= moment and (
            ended is None or (end, start) > (ended[1], ended[2])
        ):
            ended = (period, end, start)
    return ended[0] if ended is not None else None


def regulation_for_date(periods: list[dict[str, Any]], when: Any) -> str | None:
    """Return the regulation code active on ``when``, or None.

    Convenience wrapper over period_for_date: the regulation governing
    ``when`` — the run containing it, or, in a gap between runs, the
    one that most recently ended.

    Args:
        periods: Period dicts from parse_regulation_periods or
            fetch_regulation_periods.
        when: The moment to locate: an ISO-8601 string or a datetime.

    Returns:
        The regulation code (e.g. "M-D"), or None when no period
        contains ``when``.
    """
    period = period_for_date(periods, when)
    return period["regulation"] if period is not None else None


def resolve_event_ids(
    tournaments: list[dict[str, Any]],
    names: list[str],
) -> list[str]:
    """Resolve each requested event name to its tournament ID.

    Matches names exactly against the tournament listing returned by
    fetch_tournament_list. A name that matches nothing raises ValueError
    so a partial resolution never passes silently.

    Args:
        tournaments: A list of tournament dicts from GET /tournaments,
            each with an ``id`` and ``name`` key.
        names: The event names to resolve, in selection order.

    Returns:
        A list of tournament IDs in the same order as ``names``.

    Raises:
        ValueError: If tournaments is not a list of dicts, any tournament
            lacks an ``id`` or ``name`` key, names is not a list of
            strings, or a name matches no tournament.
    """
    if not isinstance(tournaments, list) or any(
        not isinstance(tournament, dict) for tournament in tournaments
    ):
        raise ValueError("Expected a list of tournament dicts.")
    if not isinstance(names, list) or any(
        not isinstance(name, str) for name in names
    ):
        raise ValueError("Expected a list of event names.")

    ids_by_name: dict[str, str] = {}
    for tournament in tournaments:
        name = tournament.get("name")
        event_id = tournament.get("id")
        if not isinstance(name, str) or not isinstance(event_id, str):
            raise ValueError("Each tournament must carry an id and a name.")
        ids_by_name[name] = event_id

    resolved: list[str] = []
    for name in names:
        event_id = ids_by_name.get(name)
        if event_id is None:
            raise ValueError(f"No tournament matches the name {name!r} in the listing.")
        resolved.append(event_id)
    return resolved


def _fetch_schedule_periods(
    periods_fetcher: Callable[[], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Fetch the official regulation schedule, best effort.

    Both latest-regulation detection and pool selection treat the
    schedule as best effort: when it is unreachable (URLError/OSError)
    or malformed (ValueError, e.g. a moved Bulbapedia page), they fall
    through to their next source — name-token detection and stored
    events for detection, skipping token-less events for pool
    selection. Returns the parsed periods, or an empty list when the
    schedule is unavailable.

    Args:
        periods_fetcher: Callable () -> regulation periods, e.g.
            fetch_regulation_periods.

    Returns:
        A list of period dicts, possibly empty.
    """
    try:
        periods = periods_fetcher()
        if not isinstance(periods, list):
            raise ValueError("Expected a list of regulation periods.")
        return periods
    except (URLError, OSError, ValueError):
        return []


def latest_regulation(
    conn: sqlite3.Connection | None = None,
    listing_fetcher: Callable[[int], list[dict[str, Any]]] = fetch_recent_vgc_events,
    periods_fetcher: Callable[[], list[dict[str, Any]]] = fetch_regulation_periods,
    db_path: str | Path = DEFAULT_DB_PATH,
    fallback: str = DEFAULT_REGULATION,
) -> dict[str, Any]:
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
    (GLOSSARY.md: Latest regulation). A manually chosen regulation (the
    dashboard selector, --regulation) always wins; this function only
    supplies the default both share.

    Args:
        conn: An active sqlite3.Connection for the store fallback. Pass
            None to open ``db_path`` (only when the store file exists).
        listing_fetcher: Callable (limit) -> recent VGC tournament
            listing, defaults to fetch_recent_vgc_events.
        periods_fetcher: Callable () -> regulation periods, defaults to
            fetch_regulation_periods (the Bulbapedia schedule).
        db_path: The snapshot store consulted when ``conn`` is None.
        fallback: The regulation to return when no source yields one.

    Returns:
        A dict with keys regulation (str), source ("schedule",
        "detection", "stored-event", or "default"), and evidence (str
        describing why this regulation was chosen, for display).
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
    periods = _fetch_schedule_periods(periods_fetcher)
    if periods:
        now = datetime.now(timezone.utc)
        period = period_for_date(periods, now)
        ends = [
            p["end"]
            for p in periods
            if isinstance(p, dict) and isinstance(p.get("end"), datetime)
        ]
        if period is not None and now <= max(ends):
            start, end = period["start"], period["end"]
            run = period.get("run")
            run_text = f" Run {run}" if isinstance(run, int) else ""
            return {
                "regulation": period["regulation"],
                "source": "schedule",
                "evidence": (
                    f"official schedule: {period['regulation']}{run_text} "
                    f"active {start:%Y-%m-%d} to {end:%Y-%m-%d} (Bulbapedia)"
                ),
            }

    # ------------------------------------------------------- live detection
    try:
        listing = listing_fetcher(DETECTION_WINDOW)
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
                when = f", {date[:10]}" if isinstance(date, str) and date else ""
                return {
                    "regulation": winner,
                    "source": "detection",
                    "evidence": (
                        f"{counts[winner]} of {len(named)} recent VGC events "
                        f"name {winner}; newest: "
                        f"{newest.get('name') or newest.get('id') or '?'}{when}"
                    ),
                }
    except (URLError, OSError, ValueError):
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
            when = f", {date[:10]}" if isinstance(date, str) and date else ""
            return {
                "regulation": event["regulation"],
                "source": "stored-event",
                "evidence": (
                    f"newest stored event {event['name'] or event['event_id']}{when}"
                ),
            }

    return {
        "regulation": fallback,
        "source": "default",
        "evidence": f"no usable listing or stored events; defaulting to {fallback}",
    }


def pooled_usage_from_store(
    conn: sqlite3.Connection,
    top_cut: int | None = None,
    regulation: str | None = None,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Compute pooled species usage across the stored events of one regulation.

    Lists the regulation's stored event IDs and delegates to
    pooled_usage_for_events, which reconstructs each stored event's
    standings via storage.get_standings and pools them via
    analytics.calculate_pooled_usage. Each species'
    total team count is divided by the total usable sheets across every
    event, not an average of the per-event percentages. The top cut
    applies per entry across events. Idempotent: the pooled numbers
    depend only on stored data, so re-importing the same events produces
    the same result.

    Args:
        conn: An active sqlite3.Connection.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.
        regulation: Only pool events stored under this regulation, so a
            pool never mixes regulations (see GLOSSARY.md). Pass None to
            pool every stored event regardless of regulation.

    Returns:
        A 3-tuple of (eligible_entries, usable_sheets, rows) with the
        same shape as calculate_usage.
    """
    return pooled_usage_for_events(
        conn, list_event_ids(conn, regulation=regulation), top_cut=top_cut
    )


def pooled_usage_for_events(
    conn: sqlite3.Connection,
    event_ids: list[str],
    top_cut: int | None = None,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Pool usage across an explicit subset of stored events.

    The dashboard's event filter narrows a regulation's stored events to
    a subset; this pools exactly that subset, so the dashboard and the
    CLI agree for the same selection. Same 3-tuple shape as
    pooled_usage_from_store.

    Args:
        conn: An active sqlite3.Connection.
        event_ids: The stored event IDs to pool, in any order.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.

    Returns:
        A 3-tuple of (eligible_entries, usable_sheets, rows) with the
        same shape as calculate_usage.

    Raises:
        ValueError: If any stored event's standings are malformed.
    """
    events = [get_standings(conn, event_id) for event_id in event_ids]
    return calculate_pooled_usage(events, top_cut)


def teammates_from_store(
    conn: sqlite3.Connection,
    event_ids: list[str],
    target_id: str,
    top_cut: int | None = None,
) -> tuple[int, list[dict[str, Any]]]:
    """Rank teammates of target_id across a subset of stored events.

    Flattens the selected events' standings and delegates to
    analytics.calculate_teammates, so the dashboard's teammate panel
    matches the CLI's --teammates analysis for the same sheets.

    Args:
        conn: An active sqlite3.Connection.
        event_ids: The stored event IDs to pool, in any order.
        target_id: The lowercase species ID to find teammates for.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.

    Returns:
        A 2-tuple of (teams_with_target, rows) with the same shape as
        calculate_teammates.

    Raises:
        ValueError: If any stored event's standings are malformed.
    """
    standings = [
        entry for event_id in event_ids for entry in get_standings(conn, event_id)
    ]
    return calculate_teammates(standings, target_id, top_cut)


def select_events(
    names: list[str] | None = None,
    regulation: str = DEFAULT_REGULATION,
    db_path: str | Path = DEFAULT_DB_PATH,
    top_cut: int | None = None,
    listing_fetcher: Callable[[int, int], list[dict[str, Any]]] = fetch_tournament_list,
    periods_fetcher: Callable[[], list[dict[str, Any]]] = fetch_regulation_periods,
    details_fetcher: Callable[[str], dict[str, Any]] = fetch_tournament_details,
    standings_fetcher: Callable[[str], list[dict[str, Any]]] = fetch_standings,
) -> dict[str, Any]:
    """Import the events selected by name or regulation and pool their usage.

    Pages through the unfiltered tournament listing until it is exhausted
    or MAX_LISTING_SCAN events have been scanned, keeping only entries
    classified as the regulation: an entry whose name carries the
    regulation token (extract_regulation) is classified by that token,
    and an entry whose name carries no token is classified by its date
    against the official schedule (period_for_date — a date between runs
    counts as the run that most recently ended) when the schedule is
    reachable. The API's format= filter is not used because organizers
    file most recent events under format=CUSTOM. A regulation code given
    as MD or M_D normalizes to the canonical M-<letter> form. Pass
    ``names`` to import only the named events, resolved to their
    tournament IDs within the regulation's events via
    resolve_event_ids; pass None to import
    every scanned event of that regulation. Each selected event's details
    and standings are ingested via storage.ingest_event with the chosen
    regulation stored as its regulation, and pooled usage is computed
    across exactly the selected events via pooled_usage_for_events, so
    the pool never mixes regulations and never includes stored events
    outside the selection. Idempotent: re-importing the same selection
    produces the same counts.

    Args:
        names: The event names to import, in selection order. Pass None to
            import every scanned event of the regulation.
        regulation: The event format rules to select by (default: M-D).
        db_path: Path to the SQLite snapshot store.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.
        listing_fetcher: Callable (limit, page) -> tournament listing,
            defaults to fetch_tournament_list.
        periods_fetcher: Callable () -> regulation periods, defaults to
            fetch_regulation_periods; when it fails, events whose names
            carry no token are skipped.
        details_fetcher: Callable (event_id) -> tournament details,
            defaults to fetch_tournament_details.
        standings_fetcher: Callable (event_id) -> standings list, defaults
            to fetch_standings.

    Returns:
        A dict with keys regulation (str), event_count (int),
        eligible_entries (int), usable_sheets (int), and rows (list[dict]
        with the same shape as calculate_usage).

    Raises:
        ValueError: If regulation is not a non-empty string without
            whitespace, names is not a list of non-empty strings, a
            listing entry lacks an id or name, or a requested name
            matches no event in the regulation (the error notes when
            the MAX_LISTING_SCAN cap may have hidden the event).
        OSError: If the store directory cannot be created.
        URLError: If the network request fails.
    """
    if not isinstance(regulation, str) or not regulation.strip() or any(
        char.isspace() for char in regulation
    ):
        raise ValueError("Expected a non-empty regulation string without whitespace.")
    if names is not None and (
        not isinstance(names, list)
        or any(not isinstance(name, str) or not name.strip() for name in names)
    ):
        raise ValueError("Expected a list of non-empty event names.")

    # A regulation code normalizes through the same name-token pattern, so
    # MD or M_D selects the same pool as the canonical M-<letter> form.
    canonical = extract_regulation(regulation)
    if canonical is not None:
        regulation = canonical

    # Best effort: the official schedule (Bulbapedia) lets events whose
    # names carry no regulation token be classified by their date. When
    # the schedule is unavailable, token-less events are skipped.
    periods = _fetch_schedule_periods(periods_fetcher)

    # Page until the listing is exhausted or the scan cap is reached; keep
    # only the events classified as the regulation.
    regulated: list[dict[str, Any]] = []
    page = 1
    scanned = 0
    while True:
        listing = listing_fetcher(LISTING_LIMIT, page)
        if not isinstance(listing, list) or any(
            not isinstance(entry, dict) for entry in listing
        ):
            raise ValueError("Expected a list of tournament dicts.")
        for entry in listing:
            # Every listing entry must be well-formed, even the ones the
            # regulation filter skips below.
            name = entry.get("name")
            event_id = entry.get("id")
            if not isinstance(name, str) or not isinstance(event_id, str):
                raise ValueError("Each tournament must carry an id and a name.")
            # The name token is the organizer's explicit declaration and
            # always wins; a token-less event is classified by its date
            # against the official schedule, when available.
            classified = extract_regulation(name)
            if classified is None:
                classified = regulation_for_date(periods, entry.get("date"))
            if classified != regulation:
                continue
            regulated.append({"id": event_id, "name": name})
        scanned += len(listing)
        if not listing or scanned >= MAX_LISTING_SCAN:
            break
        page += 1

    # The scan stops at MAX_LISTING_SCAN events; a full last page means
    # deeper listing pages may still exist, so an unmatched name should
    # hint at the truncation instead of claiming the event is absent.
    truncated = scanned >= MAX_LISTING_SCAN and len(listing) == LISTING_LIMIT

    if names is not None:
        try:
            event_ids = resolve_event_ids(regulated, names)
        except ValueError as error:
            if truncated:
                raise ValueError(
                    f"{error} The scan stopped after {MAX_LISTING_SCAN} "
                    f"recent listing events; the event may sit deeper in "
                    f"the listing."
                ) from error
            raise
    else:
        # Import every event in the regulation's listing.
        event_ids = [entry["id"] for entry in regulated]

    # storage.init_db creates the store's parent directory.
    conn = init_db(db_path)
    try:
        usable_sheets = 0
        # Sorted order keeps the import deterministic.
        # The details response is authoritative, but fall back to the
        # listing entry's name when the details carry none.
        listing_names = {entry["id"]: entry["name"] for entry in regulated}
        for event_id in sorted(event_ids):
            details = details_fetcher(event_id)
            standings = standings_fetcher(event_id)
            metadata = {
                "name": details.get("name") or listing_names.get(event_id),
                "date": details.get("date"),
                "regulation": regulation,
                "source_url": f"{TOURNAMENT_URL_ROOT}/{event_id}",
            }
            usable_sheets += ingest_event(conn, event_id, standings, metadata)
        # Scope the pool to the selected events: events stored under
        # other regulations, or under this one but outside the selection,
        # must not enter the same pool (GLOSSARY.md).
        eligible, sheets, rows = pooled_usage_for_events(
            conn, sorted(event_ids), top_cut=top_cut
        )
        return {
            "regulation": regulation,
            "event_count": len(event_ids),
            "eligible_entries": eligible,
            "usable_sheets": sheets,
            "rows": rows,
        }
    finally:
        conn.close()


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write all ranked species to a CSV file.

    Args:
        path: Where to write the CSV file.
        rows: The full list of row dicts from calculate_usage or calculate_teammates.

    Raises:
        IndexError: If rows is empty.
        OSError: If the file cannot be written.
    """
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def min_one(value: str) -> int:
    """Convert a string to an int, rejecting zero and negative numbers.

    Used as an argparse type validator to ensure numeric arguments are >= 1.

    Args:
        value: A string representation of an integer.

    Returns:
        The integer value, guaranteed to be >= 1.

    Raises:
        argparse.ArgumentTypeError: If the value is less than 1.
    """
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Use a positive integer.")
    return number


def main():
    # ------------------------------------------------------------------ arguments
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--event", help="Limitless tournament ID")
    source.add_argument("--from-file", type=Path, help="Local standings JSON")
    parser.add_argument(
        "--teammates",
        metavar="POKEMON_ID",
        help="Rank teammates for a Pokémon ID, such as sneasler",
    )
    parser.add_argument("--top-cut", type=min_one, metavar="N", help="Use placings 1–N only")
    parser.add_argument("--limit", type=min_one, default=10, help="Terminal rows (default: 10)")
    parser.add_argument("--csv", type=Path, metavar="PATH", help="Export the full ranking to CSV")
    parser.add_argument(
        "--regulation",
        metavar="TOKEN",
        help="Pick the regulation for event selection, such as M-D "
        "(default: the auto-detected latest regulation)",
    )
    parser.add_argument(
        "--events",
        nargs="+",
        metavar="NAME",
        help="Select events by name, such as 'Pokestoppable #13'",
    )
    args = parser.parse_args()

    # Multi-event selection builds its own pool from the tournament
    # listing; combining it with a single-event source is a usage error
    # rather than a silent fallback.
    if (args.events or args.regulation) and (args.event or args.from_file):
        parser.error(
            "--events and --regulation select a multi-event pool and "
            "cannot be combined with --event or --from-file"
        )

    # ----------------------------------------------------------- fetch data
    try:
        # ------------------------------------------------- multi-event selection
        if args.events or args.regulation:
            if args.regulation:
                # A manual choice always wins over detection.
                regulation = args.regulation
            else:
                # Shared default with the dashboard (GLOSSARY.md: Latest
                # regulation): auto-detect so CLI and dashboard never
                # disagree about which regulation is current.
                detection = latest_regulation()
                regulation = detection["regulation"]
                print(f"Latest regulation {regulation}: {detection['evidence']}.")
            summary = select_events(
                names=args.events,
                regulation=regulation,
                db_path=DEFAULT_DB_PATH,
                top_cut=args.top_cut,
            )
            cohort = f"Top {args.top_cut}" if args.top_cut else "All standings entries"
            # The header reflects the regulation the user asked for, not
            # the summary's echo of it.
            print(f"{regulation} | {cohort} | pooled usage")
            print(
                f"{summary['usable_sheets']} usable team sheets from "
                f"{summary['event_count']} events, {summary['eligible_entries']} "
                f"eligible standings entries."
            )
            if not summary["rows"]:
                print("No usage to report. Try another regulation or remove the top-cut filter.")
                return

            print(f"\n{'Pokemon':24} {'Teams':>6} {'Usage':>8}")
            for row in summary["rows"][: args.limit]:
                print(
                    f"{row['pokemon']:24} {row['teams_with_pokemon']:6d} "
                    f"{row['usage_pct']:7.2f}%"
                )
            if args.csv:
                # Rows are guaranteed non-empty by the early return above.
                write_csv(args.csv, summary["rows"])
                print(f"\nSaved {len(summary['rows'])} rows to {args.csv}")
            return

        elif args.from_file:
            label = str(args.from_file)
            with args.from_file.open(encoding="utf-8") as file:
                standings = json.load(file)
        else:
            # Fetch details and standings concurrently.
            event_id = args.event or DEFAULT_EVENT
            with ThreadPoolExecutor(max_workers=2) as executor:
                details_future = executor.submit(fetch_tournament_details, event_id)
                standings_future = executor.submit(fetch_standings, event_id)
                tournament = details_future.result()
                standings = standings_future.result()
            try:
                label = f"Limitless event {tournament['name']}"
            except (KeyError, OSError, URLError):
                label = f"Limitless event {event_id}"

        # ------------------------------------------------ teammates analysis
        if args.teammates:
            teams_with_target, rows = calculate_teammates(
                standings, args.teammates, args.top_cut
            )
            cohort = f"Top {args.top_cut}" if args.top_cut else "All standings entries"
            print(f"{label} | {cohort} | teammates of {args.teammates}")
            print(f"{teams_with_target} usable team sheets contained {args.teammates}.")
            if not rows:
                print("No teammates to report. Try another Pokémon or remove the top-cut filter.")
                return

            print(f"\n{'Teammate':24} {'Teams':>6} {'Co-occurrence':>15}")
            for row in rows[: args.limit]:
                print(
                    f"{row['pokemon']:24} {row['teams_with_teammate']:6d} "
                    f"{row['teammate_pct']:14.2f}%"
                )
            if args.csv:
                write_csv(args.csv, rows)
                print(f"\nSaved {len(rows)} rows to {args.csv}")

        # ---------------------------------------------------------- usage analysis
        else:
            entries, sheets, rows = calculate_usage(standings, args.top_cut)
            cohort = f"Top {args.top_cut}" if args.top_cut else "All standings entries"
            print(f"{label} | {cohort}")
            print(f"{sheets} usable team sheets from {entries} eligible standings entries.")
            if not rows:
                print("No usage to report. Try another event or remove the top-cut filter.")
                return

            print(f"\n{'Pokemon':24} {'Teams':>6} {'Usage':>8}")
            for row in rows[: args.limit]:
                print(
                    f"{row['pokemon']:24} {row['teams_with_pokemon']:6d} "
                    f"{row['usage_pct']:7.2f}%"
                )
            if args.csv:
                if not rows:
                    raise ValueError("rows is empty")
                else:
                    write_csv(args.csv, rows)
                print(f"\nSaved {len(rows)} rows to {args.csv}")
    except (URLError, OSError, ValueError) as error:
        parser.exit(1, f"Could not complete the analysis: {error}\n")


if __name__ == "__main__":
    main()
