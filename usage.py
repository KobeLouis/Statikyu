"""Count how often Pokémon appear on published Limitless tournament teams.

Fetches standings from the Limitless Play API (or a local JSON file),
calculates per-species usage rates and teammate co-occurrence, and
outputs a ranked table or CSV.

Only teams with usable decklists count. A species appears at most once
per team.

Example:
    # Analyze Sneasler's teammates on the default event.
    $ python usage.py --teammates sneasler --top-cut 8 --csv teammates.csv

    # Report a Pokémon's item, ability, nature, and move spreads.
    $ python usage.py --loadout sneasler

    # Report a Pokémon's set popularity.
    $ python usage.py --sets sneasler

    # Pool usage across every event in one regulation.
    $ python usage.py --regulation M-D --top-cut 8
"""

import argparse
import csv
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from analytics import (
    LOADOUT_ATTRIBUTES,
    calculate_loadout,
    calculate_move_spread,
    calculate_pooled_usage,
    calculate_sets,
    calculate_teammates,
    calculate_usage,
)
from regulations import (
    DEFAULT_REGULATION,
    DETECTION_WINDOW,
    RegulationPeriod,
    best_effort_schedule_periods,
    extract_regulation,
    fetch_regulation_periods,
    latest_regulation,
    regulation_for_date,
)
from storage import (
    DEFAULT_DB_PATH,
    get_standings,
    init_db,
    ingest_event,
    list_event_ids,
)


DEFAULT_EVENT = "6af8de97b2fccaf0272d2840"

API_ROOT = "https://play.limitlesstcg.com/api/tournaments"

# The public tournament URL shape documented in README.md; select_events
# records it as each event's source_url.
TOURNAMENT_URL_ROOT = "https://play.limitlesstcg.com/tournament"

# The /tournaments endpoint returns the 50 most recent entries by default;
# select_events pages with the same limit.
LISTING_LIMIT = 50

# How many recent listing events select_events scans when matching
# regulations by name. The listing is unfiltered, so a regulation's
# events can sit anywhere in it; the cap (4 pages of LISTING_LIMIT)
# bounds both the scan and the import.
MAX_LISTING_SCAN = 4 * LISTING_LIMIT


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


def loadout_from_store(
    conn: sqlite3.Connection,
    event_ids: list[str],
    target_id: str,
    attribute: str,
    top_cut: int | None = None,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Spread target_id's loadout over one attribute across stored events.

    Flattens the selected events' standings and delegates to
    analytics.calculate_loadout, so the dashboard's loadout panel
    matches the CLI's --loadout analysis for the same sheets.

    Args:
        conn: An active sqlite3.Connection.
        event_ids: The stored event IDs to pool, in any order.
        target_id: The lowercase species ID to report the loadout of.
        attribute: One of analytics.LOADOUT_ATTRIBUTES ("item",
            "ability", or "nature").
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.

    Returns:
        A 3-tuple of (sheets_with_target, sheets_reporting, rows) with
        the same shape as calculate_loadout.

    Raises:
        ValueError: If any stored event's standings are malformed, or if
            attribute is not a loadout attribute.
    """
    standings = [
        entry for event_id in event_ids for entry in get_standings(conn, event_id)
    ]
    return calculate_loadout(standings, target_id, attribute, top_cut)


def move_spread_from_store(
    conn: sqlite3.Connection,
    event_ids: list[str],
    target_id: str,
    top_cut: int | None = None,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Spread target_id's moves across a subset of stored events.

    Flattens the selected events' standings and delegates to
    analytics.calculate_move_spread, so the CLI's --loadout move spread
    matches the same sheets for the same selection. Move counting is
    membership-based: shares can sum past 100%.

    Args:
        conn: An active sqlite3.Connection.
        event_ids: The stored event IDs to pool, in any order.
        target_id: The lowercase species ID to report the moves of.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.

    Returns:
        A 3-tuple of (sheets_with_target, sheets_reporting, rows) with
        the same shape as calculate_move_spread.

    Raises:
        ValueError: If any stored event's standings are malformed.
    """
    standings = [
        entry for event_id in event_ids for entry in get_standings(conn, event_id)
    ]
    return calculate_move_spread(standings, target_id, top_cut)


def sets_from_store(
    conn: sqlite3.Connection,
    event_ids: list[str],
    target_id: str,
    top_cut: int | None = None,
) -> tuple[int, list[dict[str, Any]]]:
    """Count target_id's sets across a subset of stored events.

    Flattens the selected events' standings and delegates to
    analytics.calculate_sets, so the CLI's --sets analysis matches the
    same sheets for the same selection.

    Args:
        conn: An active sqlite3.Connection.
        event_ids: The stored event IDs to pool, in any order.
        target_id: The lowercase species ID to report the sets of.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.

    Returns:
        A 2-tuple of (sheets_with_target, rows) with the same shape as
        calculate_sets.

    Raises:
        ValueError: If any stored event's standings are malformed.
    """
    standings = [
        entry for event_id in event_ids for entry in get_standings(conn, event_id)
    ]
    return calculate_sets(standings, target_id, top_cut)


def select_events(
    names: list[str] | None = None,
    regulation: str = DEFAULT_REGULATION,
    db_path: str | Path = DEFAULT_DB_PATH,
    top_cut: int | None = None,
    listing_fetcher: Callable[[int, int], list[dict[str, Any]]] = fetch_tournament_list,
    periods_fetcher: Callable[[], list[RegulationPeriod]] = fetch_regulation_periods,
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
        eligible_entries (int), usable_sheets (int), event_ids (list of
        the selected stored event IDs, sorted), and rows (list[dict]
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
    periods = best_effort_schedule_periods(periods_fetcher)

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
            "event_ids": sorted(event_ids),
            "rows": rows,
        }
    finally:
        conn.close()


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write all rows of one analysis to a CSV file.

    Args:
        path: Where to write the CSV file.
        rows: The full list of row dicts from calculate_usage,
            calculate_teammates, _loadout_csv_rows, or _sets_csv_rows.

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


def _print_loadout_spreads(
    spreads: dict[str, tuple[int, int, list[dict[str, Any]]]], limit: int
) -> None:
    """Print one table per loadout spread: slice, sheets, share.

    The spreads dict carries one entry per loadout attribute: the
    three single-slice attributes in LOADOUT_ATTRIBUTES plus the
    membership-based "moves" spread. The Neutral nature slice prints
    its exact-nature subrows indented beneath it, so the display keeps
    the natures as reported while the statistics stay grouped. The
    move spread states that its shares can sum past 100%.

    Args:
        spreads: One (sheets_with_target, sheets_reporting, rows) tuple
            per loadout attribute, keyed by attribute.
        limit: How many slice rows to print per spread.
    """
    for attribute, (_, sheets_reporting, rows) in spreads.items():
        if attribute == "moves":
            print(
                f"\nMoves — {sheets_reporting} sheets reporting "
                f"(membership-based; shares can sum past 100%)"
            )
            empty_message = "  No sheets report moves."
        else:
            print(f"\n{attribute.capitalize()} — {sheets_reporting} sheets reporting")
            empty_message = "  No sheets report this attribute."
        if not rows:
            print(empty_message)
            continue
        for row in rows[:limit]:
            print(
                f"  {row['value']:24} {row['sheets_with_value']:6d} "
                f"{row['share_pct']:13.2f}%"
            )
            for component in row.get("reported", ()):
                print(
                    f"    {component['value']:24} {component['sheets_with_value']:6d} "
                    f"{component['share_pct']:13.2f}%"
                )


def _loadout_csv_rows(
    spreads: dict[str, tuple[int, int, list[dict[str, Any]]]]
) -> list[dict[str, Any]]:
    """Flatten the loadout spreads into one CSV-friendly row list.

    Each row carries the attribute it belongs to — one of the three in
    LOADOUT_ATTRIBUTES plus "moves" — the statistical slice it falls
    under, and the exact value as reported. The Neutral slice
    contributes one row per exact nature as reported, so a CSV reader
    never loses the individual natures behind the grouped slice.

    Args:
        spreads: One (sheets_with_target, sheets_reporting, rows) tuple
            per loadout attribute, keyed by attribute.

    Returns:
        A list of row dicts keyed by attribute, slice, value,
        sheets_with_value, and share_pct.
    """
    csv_rows: list[dict[str, Any]] = []
    for attribute, (_, _, rows) in spreads.items():
        for row in rows:
            components = row["reported"] if "reported" in row else [row]
            for component in components:
                csv_rows.append(
                    {
                        "attribute": attribute,
                        "slice": row["value"],
                        "value": component["value"],
                        "sheets_with_value": component["sheets_with_value"],
                        "share_pct": component["share_pct"],
                    }
                )
    return csv_rows


def _report_loadout_spreads(
    spreads: dict[str, tuple[int, int, list[dict[str, Any]]]],
    target: str,
    header: str,
    limit: int,
    csv_path: Path | None,
) -> None:
    """Print the loadout spreads and export them when asked.

    Args:
        spreads: One (sheets_with_target, sheets_reporting, rows) tuple
            per loadout attribute — the three in LOADOUT_ATTRIBUTES
            plus "moves" — keyed by attribute.
        target: The Pokémon ID the spreads describe, for the count line.
        header: The first line, e.g. "M-D | Top 8 | loadout of sneasler".
        limit: How many slice rows to print per attribute.
        csv_path: Where to write the full spreads, or None to skip.
    """
    sheets_with_target = spreads["item"][0]
    print(header)
    print(f"{sheets_with_target} usable team sheets contained {target}.")
    if all(not rows for _, _, rows in spreads.values()):
        print("No loadout to report. Try another Pokémon or remove the top-cut filter.")
        return
    _print_loadout_spreads(spreads, limit)
    if csv_path is not None:
        csv_rows = _loadout_csv_rows(spreads)
        write_csv(csv_path, csv_rows)
        print(f"\nSaved {len(csv_rows)} rows to {csv_path}")


def _set_label(row: dict[str, Any]) -> str:
    """One set's components as a display label.

    Item, ability, and nature join with " | " and the set's moves join
    with ", "; an unreported component shows as an em dash.
    """
    return " | ".join(
        [
            row["item"] or "—",
            row["ability"] or "—",
            row["nature"] or "—",
            ", ".join(row["moves"]) or "—",
        ]
    )


def _sets_csv_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten set rows into one CSV-friendly row list.

    Args:
        rows: The set rows from calculate_sets.

    Returns:
        A list of row dicts keyed by item, ability, nature, moves,
        sheets_with_set, and share_pct. Unreported components become
        empty strings and moves join with ", ", so a CSV reader keeps
        one row per set.
    """
    return [
        {
            "item": row["item"] or "",
            "ability": row["ability"] or "",
            "nature": row["nature"] or "",
            "moves": ", ".join(row["moves"]),
            "sheets_with_set": row["sheets_with_set"],
            "share_pct": row["share_pct"],
        }
        for row in rows
    ]


def _report_sets(
    sheets_with_target: int,
    rows: list[dict[str, Any]],
    target: str,
    header: str,
    limit: int,
    csv_path: Path | None,
) -> None:
    """Print the target species' set popularity and export when asked.

    Args:
        sheets_with_target: The number of usable sheets containing the
            target — the set popularity denominator.
        rows: The set rows from calculate_sets.
        target: The Pokémon ID the sets describe, for the count line.
        header: The first line, e.g. "M-D | Top 8 | sets of sneasler".
        limit: How many set rows to print.
        csv_path: Where to write the full set rows, or None to skip.
    """
    print(header)
    print(f"{sheets_with_target} usable team sheets contained {target}.")
    if not rows:
        print("No sets to report. Try another Pokémon or remove the top-cut filter.")
        return
    print(f"\nSets — {sheets_with_target} usable sheets")
    for row in rows[:limit]:
        print(
            f"  {_set_label(row)}  {row['sheets_with_set']:6d} "
            f"{row['share_pct']:13.2f}%"
        )
    if csv_path is not None:
        csv_rows = _sets_csv_rows(rows)
        write_csv(csv_path, csv_rows)
        print(f"\nSaved {len(csv_rows)} rows to {csv_path}")


def main():
    # ------------------------------------------------------------------ arguments
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--event", help="Limitless tournament ID")
    source.add_argument("--from-file", type=Path, help="Local standings JSON")
    analysis = parser.add_mutually_exclusive_group()
    analysis.add_argument(
        "--teammates",
        metavar="POKEMON_ID",
        help="Rank teammates for a Pokémon ID, such as sneasler",
    )
    analysis.add_argument(
        "--loadout",
        metavar="POKEMON_ID",
        help="Report item, ability, nature, and move spreads for a Pokémon ID",
    )
    analysis.add_argument(
        "--sets",
        metavar="POKEMON_ID",
        help="Report set popularity for a Pokémon ID",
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
                detection = latest_regulation(fetch_recent_vgc_events)
                regulation = detection.regulation
                print(f"Latest regulation {regulation}: {detection.evidence}.")
            summary = select_events(
                names=args.events,
                regulation=regulation,
                db_path=DEFAULT_DB_PATH,
                top_cut=args.top_cut,
            )
            cohort = f"Top {args.top_cut}" if args.top_cut else "All standings entries"

            # The loadout and sets flags select analyses over the
            # selected events; they replace the pooled-usage table.
            if args.loadout:
                conn = init_db(DEFAULT_DB_PATH)
                try:
                    spreads = {
                        attribute: loadout_from_store(
                            conn,
                            summary["event_ids"],
                            args.loadout,
                            attribute,
                            top_cut=args.top_cut,
                        )
                        for attribute in LOADOUT_ATTRIBUTES
                    }
                    spreads["moves"] = move_spread_from_store(
                        conn,
                        summary["event_ids"],
                        args.loadout,
                        top_cut=args.top_cut,
                    )
                finally:
                    conn.close()
                _report_loadout_spreads(
                    spreads,
                    args.loadout,
                    f"{regulation} | {cohort} | loadout of {args.loadout}",
                    args.limit,
                    args.csv,
                )
                return

            if args.sets:
                conn = init_db(DEFAULT_DB_PATH)
                try:
                    sheets_with_target, rows = sets_from_store(
                        conn,
                        summary["event_ids"],
                        args.sets,
                        top_cut=args.top_cut,
                    )
                finally:
                    conn.close()
                _report_sets(
                    sheets_with_target,
                    rows,
                    args.sets,
                    f"{regulation} | {cohort} | sets of {args.sets}",
                    args.limit,
                    args.csv,
                )
                return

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

        cohort = f"Top {args.top_cut}" if args.top_cut else "All standings entries"

        # ------------------------------------------------ loadout analysis
        if args.loadout:
            spreads = {
                attribute: calculate_loadout(
                    standings, args.loadout, attribute, args.top_cut
                )
                for attribute in LOADOUT_ATTRIBUTES
            }
            spreads["moves"] = calculate_move_spread(
                standings, args.loadout, args.top_cut
            )
            _report_loadout_spreads(
                spreads,
                args.loadout,
                f"{label} | {cohort} | loadout of {args.loadout}",
                args.limit,
                args.csv,
            )

        # ------------------------------------------------ teammates analysis
        elif args.teammates:
            teams_with_target, rows = calculate_teammates(
                standings, args.teammates, args.top_cut
            )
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

        # ------------------------------------------------------ sets analysis
        elif args.sets:
            sheets_with_target, rows = calculate_sets(
                standings, args.sets, args.top_cut
            )
            _report_sets(
                sheets_with_target,
                rows,
                args.sets,
                f"{label} | {cohort} | sets of {args.sets}",
                args.limit,
                args.csv,
            )

        # ---------------------------------------------------------- usage analysis
        else:
            entries, sheets, rows = calculate_usage(standings, args.top_cut)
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
