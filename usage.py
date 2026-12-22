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
import sqlite3
from concurrent.futures import ThreadPoolExecutor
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
from storage import get_standings, init_db, ingest_event, list_event_ids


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
    regulation: str | None = None,
    limit: int | None = None,
    page: int | None = None,
) -> list[dict[str, Any]]:
    """Download the VGC tournament listing for one regulation.

    Fetches the listing select_events matches names against. The game=VGC
    filter and the format=<regulation> filter select the regulation's
    events; pass ``regulation`` to pick a regulation other than the M-D
    default. Pagination via limit and page fetches one page per call;
    repeated calls with successive pages import the full listing.

    Args:
        regulation: Optional event format rules. Pass None for the M-D
            default.
        limit: Optional page size. Pass None for the API default.
        page: Optional page number. Pass None for the API default.

    Returns:
        A list of tournament dicts, each with an ``id``, ``name``, and
        ``format`` key.

    Raises:
        URLError: If the network request fails.
    """
    query = f"game=VGC&format={regulation or DEFAULT_REGULATION}"
    if limit is not None:
        query += f"&limit={limit}"
    if page is not None:
        query += f"&page={page}"
    url = f"{API_ROOT}?{query}"
    request = Request(url, headers={"User-Agent": "champions-usage-starter/1.0"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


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

    Reconstructs each stored event's standings via storage.get_standings
    and pools them via analytics.calculate_pooled_usage. Each species'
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
    event_ids = list_event_ids(conn, regulation=regulation)
    events = [get_standings(conn, event_id) for event_id in event_ids]
    return calculate_pooled_usage(events, top_cut)


def select_events(
    names: list[str] | None = None,
    regulation: str = DEFAULT_REGULATION,
    db_path: str | Path = DEFAULT_DB_PATH,
    top_cut: int | None = None,
    listing_fetcher: Callable[[str, int, int], list[dict[str, Any]]] = fetch_tournament_list,
    details_fetcher: Callable[[str], dict[str, Any]] = fetch_tournament_details,
    standings_fetcher: Callable[[str], list[dict[str, Any]]] = fetch_standings,
) -> dict[str, Any]:
    """Import the events selected by name or regulation and pool their usage.

    Pages through the tournament listing until it is exhausted, keeping
    only entries whose format matches the regulation. Pass ``names`` to
    import only the named events, resolved to their tournament IDs within
    the regulation's listing via resolve_event_ids; pass None to import
    every event in that regulation. Each selected event's details and
    standings are ingested via storage.ingest_event with the chosen
    regulation stored as its regulation, and pooled usage is computed via
    pooled_usage_from_store scoped to that regulation, so the pool never
    mixes regulations. Idempotent: re-importing the same selection
    produces the same counts.

    Args:
        names: The event names to import, in selection order. Pass None to
            import every event in the regulation's listing.
        regulation: The event format rules to select by (default: M-D).
        db_path: Path to the SQLite snapshot store.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.
        listing_fetcher: Callable (regulation, limit, page) -> tournament
            listing, defaults to fetch_tournament_list.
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
            matches no event in the regulation.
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

    # Page until the listing is exhausted; keep only the regulation's events.
    regulated: list[dict[str, Any]] = []
    page = 1
    while True:
        listing = listing_fetcher(regulation, LISTING_LIMIT, page)
        if not isinstance(listing, list) or any(
            not isinstance(entry, dict) for entry in listing
        ):
            raise ValueError("Expected a list of tournament dicts.")
        for entry in listing:
            # Every listing entry must be well-formed, even the ones the
            # format filter skips below.
            name = entry.get("name")
            event_id = entry.get("id")
            if not isinstance(name, str) or not isinstance(event_id, str):
                raise ValueError("Each tournament must carry an id and a name.")
            if entry.get("format") != regulation:
                continue
            regulated.append({"id": event_id, "name": name})
        if not listing:
            break
        page += 1

    if names is not None:
        event_ids = resolve_event_ids(regulated, names)
    else:
        # Import every event in the regulation's listing.
        event_ids = [entry["id"] for entry in regulated]

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = init_db(db_path)
    try:
        usable_sheets = 0
        # Sorted order keeps the import deterministic.
        for event_id in sorted(event_ids):
            details = details_fetcher(event_id)
            standings = standings_fetcher(event_id)
            metadata = {
                "name": details.get("name"),
                "date": details.get("date"),
                "regulation": regulation,
                "source_url": f"{TOURNAMENT_URL_ROOT}/{event_id}",
            }
            usable_sheets += ingest_event(conn, event_id, standings, metadata)
        # Scope the pool to the chosen regulation: events stored under
        # other regulations must not enter the same pool (GLOSSARY.md).
        eligible, sheets, rows = pooled_usage_from_store(
            conn, top_cut=top_cut, regulation=regulation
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
        metavar="FORMAT",
        help="Pick the regulation for event selection, such as M-D (default: M-D)",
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
            regulation = args.regulation or DEFAULT_REGULATION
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
