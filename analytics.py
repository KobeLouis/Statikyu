"""Shared analytics for tournament team sheets.

Both the CLI (usage.py) and the Streamlit dashboard (app.py) import
from this module, so they compute the same numbers for the same
selection. Analytics accept standings lists in the shape returned by
the Limitless API and reconstructed by storage.get_standings.

Only teams with usable decklists count. A species appears at most once
per team. Rankings are deterministic: count descending, then species_id
ascending.
"""

from collections import Counter
from typing import Any


def _validate_standings(standings: list[dict[str, Any]]) -> None:
    """Raise ValueError unless standings is a list of entry dicts."""
    if not isinstance(standings, list) or any(
        not isinstance(entry, dict) for entry in standings
    ):
        raise ValueError("Expected a JSON array of standings entries.")


def _usable_teams(
    standings: list[dict[str, Any]], top_cut: int | None = None
) -> tuple[int, list[set[str]], dict[str, str]]:
    """Apply the top cut and collect the usable team sheets.

    Args:
        standings: A list of standings entry dicts.
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 3-tuple of (eligible_entries, species_on_teams, names) where:
        eligible_entries (int): Entries within the top-cut range, or all
            entries when top_cut is None.
        species_on_teams (list[set[str]]): One set of species IDs per
            entry with a non-empty decklist holding at least one valid
            species.
        names (dict[str, str]): Each species ID mapped to its display
            name, falling back to the ID when the API omits one.
    """
    _validate_standings(standings)

    eligible_entries = 0
    species_on_teams: list[set[str]] = []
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
            species_on_teams.append(species_on_team)

    return eligible_entries, species_on_teams, names


def _usage_rows(
    counts: Counter[str],
    sheets: int,
    names: dict[str, str],
) -> list[dict[str, Any]]:
    """Build ranked usage rows: count descending, species_id ascending.

    Args:
        counts: A Counter mapping species IDs to team counts.
        sheets: The usable-sheet denominator.
        names: Species ID to display name mapping.

    Returns:
        A list of row dicts keyed by pokemon_id, pokemon,
        teams_with_pokemon, published_teams, and usage_pct.
    """
    ranked = sorted(counts, key=lambda species_id: (-counts[species_id], species_id))
    return [
        {
            "pokemon_id": species_id,
            "pokemon": names[species_id],
            "teams_with_pokemon": counts[species_id],
            "published_teams": sheets,
            "usage_pct": round(100 * counts[species_id] / sheets, 2),
        }
        for species_id in ranked
    ]


def calculate_usage(
    standings: list[dict[str, Any]], top_cut: int | None = None
) -> tuple[int, int, list[dict[str, Any]]]:
    """Calculate per-species usage rates from tournament standings.

    Args:
        standings: A list of standings entry dicts in the shape returned
            by the Limitless API or reconstructed by storage.get_standings.
            Each entry has a ``placing`` key and optionally a ``decklist``
            key with a list of pokemon dicts.
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 3-tuple of (eligible_entries, usable_sheets, rows) where
        eligible_entries (int) is the number of entries within the
        top-cut range or all entries when top_cut is None, usable_sheets
        (int) is the number of entries with a non-empty decklist, and
        rows (list[dict]) holds one dict per species, sorted by usage
        count descending then species_id ascending, keyed by
        pokemon_id, pokemon, teams_with_pokemon, published_teams, and
        usage_pct.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    eligible_entries, species_on_teams, names = _usable_teams(standings, top_cut)

    counts: Counter[str] = Counter()
    for species_on_team in species_on_teams:
        counts.update(species_on_team)

    sheets = len(species_on_teams)
    rows = _usage_rows(counts, sheets, names)
    return eligible_entries, sheets, rows


def calculate_teammates(
    standings: list[dict[str, Any]], target_id: str, top_cut: int | None = None
) -> tuple[int, list[dict[str, Any]]]:
    """Rank other species by how often they appear alongside target_id.

    Args:
        standings: A list of standings entry dicts in the shape returned
            by the Limitless API or reconstructed by storage.get_standings.
        target_id: The lowercase species ID to find teammates for
            (e.g. ``"sneasler"``).
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 2-tuple of (teams_with_target, rows) where teams_with_target
        (int) is the number of usable sheets containing target_id, and
        rows (list[dict]) holds one dict per teammate species, sorted by
        co-occurrence count descending then species_id ascending, keyed
        by pokemon_id, pokemon, teams_with_target,
        teams_with_teammate, and teammate_pct.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    _, species_on_teams, names = _usable_teams(standings, top_cut)

    teammate_counts: Counter[str] = Counter()
    teams_with_target = 0

    for species_on_team in species_on_teams:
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
        key=lambda species_id: (-teammate_counts[species_id], species_id),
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


def calculate_pooled_usage(
    events: list[list[dict[str, Any]]], top_cut: int | None = None
) -> tuple[int, int, list[dict[str, Any]]]:
    """Calculate pooled usage across multiple events.

    Pooled usage divides each species' total team count by the total
    usable sheets across every event, rather than averaging the
    per-event percentages. The top cut applies per entry in each event.

    Args:
        events: One standings list per event, each in the shape returned
            by the Limitless API or reconstructed by storage.get_standings.
        top_cut: Include only entries with placing 1 through top_cut in
            every event. Pass None to include every placing.

    Returns:
        A 3-tuple of (eligible_entries, usable_sheets, rows) with the
        same shape as calculate_usage.

    Raises:
        ValueError: If events is not a list of standings lists.
    """
    if not isinstance(events, list) or any(
        not isinstance(standings, list) or any(
            not isinstance(entry, dict) for entry in standings
        )
        for standings in events
    ):
        raise ValueError("Expected a list of standings arrays, one per event.")

    standings = [entry for event in events for entry in event]
    eligible_entries, species_on_teams, names = _usable_teams(standings, top_cut)

    counts: Counter[str] = Counter()
    for species_on_team in species_on_teams:
        counts.update(species_on_team)

    sheets = len(species_on_teams)
    rows = _usage_rows(counts, sheets, names)
    return eligible_entries, sheets, rows