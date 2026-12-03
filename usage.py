"""Count how often Pokémon appear on published Limitless tournament teams.

Fetches standings from the Limitless Play API (or a local JSON file),
calculates per-species usage rates and teammate co-occurrence, and
outputs a ranked table or CSV.

Only teams with usable decklists count. A species appears at most once
per team.

Example:
    # Analyze Sneasler's teammates on the default event.
    $ python usage.py --teammates sneasler --top-cut 8 --csv teammates.csv
"""

import argparse
import csv
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


DEFAULT_EVENT = "6af8de97b2fccaf0272d2840"

API_ROOT = "https://play.limitlesstcg.com/api/tournaments"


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


def calculate_usage(standings: list[dict[str, Any]], top_cut: int | None = None) -> tuple[int, int, list[dict[str, Any]]]:
    """Calculate per-species usage rates from tournament standings.

    Args:
        standings: A list of standing entries from the Limitless API.
            Each entry must have a ``placing`` key and optionally a
            ``decklist`` key with a list of pokemon dicts.
        top_cut: Only include entries with placing between 1 and this value
            (inclusive). Pass ``None`` to include all placings.

    Returns:
        A 3-tuple of ``(eligible_entries, usable_sheets, rows)`` where:
            eligible_entries (int): Number of entries within the top-cut
                range, or all entries if top_cut is None.
            usable_sheets (int): Number of entries with a non-empty decklist.
            rows (list[dict]): One dict per species, sorted by usage count
                descending then species_id ascending. Each dict has keys:
                pokemon_id, pokemon, teams_with_pokemon, published_teams,
                usage_pct.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    if not isinstance(standings, list) or any(
        not isinstance(entry, dict) for entry in standings
    ):
        raise ValueError("Expected a JSON array of standings entries.")

    eligible_entries = 0
    sheets = 0
    counts = Counter()
    names: dict[str, str] = {}

    for entry in standings:
        placing = entry.get("placing")
        if top_cut is not None and not (
            isinstance(placing, (int, float)) and 1 <= placing <= top_cut
        ):
            continue
        eligible_entries += 1

        sheet = entry.get("decklist")
        if not isinstance(sheet, list) or not sheet:
            continue

        # One vote per species ID per team.
        species_on_team: set[str] = set()
        for pokemon in sheet:
            if not isinstance(pokemon, dict):
                continue
            species_id = pokemon.get("id")
            if not isinstance(species_id, str) or not species_id.strip():
                continue
            species_on_team.add(species_id)
            names.setdefault(species_id, pokemon.get("name") or species_id)

        if species_on_team:
            sheets += 1
            counts.update(species_on_team)

    # Negative count for descending order; species_id as tiebreaker ensures
    # deterministic output regardless of Counter internal ordering.
    ranked = sorted(counts, key=lambda species_id: (-counts[species_id], species_id))
    rows = [
        {
            "pokemon_id": species_id,
            "pokemon": names[species_id],
            "teams_with_pokemon": counts[species_id],
            "published_teams": sheets,
            "usage_pct": round(100 * counts[species_id] / sheets, 2),
        }
        for species_id in ranked
    ]
    return eligible_entries, sheets, rows


def calculate_teammates(standings: list[dict[str, Any]], target_id: str, top_cut: int | None = None) -> tuple[int, list[dict[str, Any]]]:
    """Rank other species by how often they appear alongside target_id.

    Args:
        standings: A list of standings entry dicts from the Limitless API.
        target_id: The lowercase species ID to find teammates for
            (e.g. ``"sneasler"``).
        top_cut: Only include entries with placing between 1 and this value.
            Pass ``None`` to include all placings.

    Returns:
        A 2-tuple of ``(teams_with_target, rows)`` where:
            teams_with_target (int): Number of usable sheets containing
                target_id.
            rows (list[dict]): One dict per teammate species, sorted by
                co-occurrence count descending then species_id ascending.
                Each dict has keys: pokemon_id, pokemon, teams_with_target,
                teams_with_teammate, teammate_pct.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    if not isinstance(standings, list) or any(
        not isinstance(entry, dict) for entry in standings
    ):
        raise ValueError("Expected a JSON array of standings entries.")

    teammate_counts: Counter[str] = Counter()
    names: dict[str, str] = {}
    teams_with_target = 0

    for entry in standings:
        placing = entry.get("placing")
        if top_cut is not None and not (
            isinstance(placing, (int, float)) and 1 <= placing <= top_cut
        ):
            continue

        sheet = entry.get("decklist")
        if not isinstance(sheet, list) or not sheet:
            continue

        species_on_team: set[str] = set()
        for pokemon in sheet:
            if not isinstance(pokemon, dict):
                continue
            species_id = pokemon.get("id")
            if not isinstance(species_id, str) or not species_id.strip():
                continue
            species_on_team.add(species_id)
            names.setdefault(species_id, pokemon.get("name") or species_id)

        if target_id not in species_on_team:
            continue

        teams_with_target += 1

        # Count every other species on the team as a teammate.
        for species_id in species_on_team:
            if species_id != target_id:
                teammate_counts[species_id] += 1

    # Negative count for descending order; species_id as tiebreaker ensures
    # deterministic output regardless of Counter internal ordering.
    ranked = sorted(
        teammate_counts,
        key=lambda sid: (-teammate_counts[sid], sid),
    )
    rows = [
        {
            "pokemon_id": species_id,
            "pokemon": names.get(species_id, species_id),
            "teams_with_target": teammate_counts[species_id],
            "teams_with_teammate": teammate_counts[species_id],
            "teammate_pct": round(
                100 * teammate_counts[species_id] / teams_with_target, 2
            )
            if teams_with_target
            else 0.0,
        }
        for species_id in ranked
    ]
    return teams_with_target, rows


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
    args = parser.parse_args()

    # ----------------------------------------------------------- fetch data
    try:
        if args.from_file:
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
