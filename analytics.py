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

# The single-slice loadout attributes the CLI and dashboard spread
# over. Move spread is membership-based and lives in
# calculate_move_spread, not here.
LOADOUT_ATTRIBUTES = ("item", "ability", "nature")

# The five natures with no stat modifiers. Statistics collapse them
# into one "Neutral" slice; displays still show the exact nature.
NEUTRAL_NATURES = frozenset({"Hardy", "Docile", "Bashful", "Quirky", "Serious"})


def _validate_standings(standings: list[dict[str, Any]]) -> None:
    """Raise ValueError unless standings is a list of entry dicts."""
    if not isinstance(standings, list) or any(
        not isinstance(entry, dict) for entry in standings
    ):
        raise ValueError("Expected a JSON array of standings entries.")


def _in_top_cut(placing: Any, top_cut: int | None) -> bool:
    """Whether an entry's placing survives the top cut.

    Args:
        placing: The entry's placing value, possibly missing or
            malformed.
        top_cut: The cut boundary, or None to include every placing.

    Returns:
        True when the entry belongs to the cohort: every placing when
        top_cut is None, otherwise only numeric placings from 1 through
        top_cut.
    """
    if top_cut is None:
        return True
    return isinstance(placing, (int, float)) and 1 <= placing <= top_cut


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
        if not _in_top_cut(entry.get("placing"), top_cut):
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
        teams_with_pokemon, published_sheets, and usage_pct.
    """
    ranked = sorted(counts, key=lambda species_id: (-counts[species_id], species_id))
    return [
        {
            "pokemon_id": species_id,
            "pokemon": names[species_id],
            "teams_with_pokemon": counts[species_id],
            "published_sheets": sheets,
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
        pokemon_id, pokemon, teams_with_pokemon, published_sheets, and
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
        by pokemon_id, pokemon, teams_with_teammate, and teammate_pct.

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


def _target_slots(
    standings: list[dict[str, Any]], target_id: str, top_cut: int | None
) -> tuple[int, list[dict[str, Any]]]:
    """Collect the first target slot of every usable sheet in the cohort.

    One slot per sheet: when a sheet lists the target more than once,
    only the first matching slot counts, matching the one-species-per-
    team deduplication of _usable_teams.

    Args:
        standings: A list of standings entry dicts.
        target_id: The lowercase species ID to look for on each sheet.
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 2-tuple of (sheets_with_target, slots) where
        sheets_with_target (int) is the number of sheets containing
        target_id, and slots (list[dict]) holds one target slot dict
        per such sheet, in standings order.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    _validate_standings(standings)

    sheets_with_target = 0
    slots: list[dict[str, Any]] = []

    for entry in standings:
        if not _in_top_cut(entry.get("placing"), top_cut):
            continue

        sheet = entry.get("decklist")
        if not isinstance(sheet, list) or not sheet:
            continue

        for pokemon in sheet:
            if not isinstance(pokemon, dict):
                continue
            species_id = pokemon.get("id")
            if not isinstance(species_id, str) or not species_id.strip():
                continue
            if species_id == target_id:
                slots.append(pokemon)
                sheets_with_target += 1
                break

    return sheets_with_target, slots


def calculate_loadout(
    standings: list[dict[str, Any]],
    target_id: str,
    attribute: str,
    top_cut: int | None = None,
) -> tuple[int, int, list[dict[str, Any]]]:
    """Spread the target species' loadout over one attribute.

    Every usable sheet containing target_id contributes exactly one
    slice of the attribute. Sheets not reporting the attribute — a
    missing, blank, or non-string value — stay out of that attribute's
    denominator, so each spread states its own sample size. Surrounding
    whitespace is stripped before counting, so a padded value joins its
    unpadded slice. Other reported values count as-is: garbage like a
    misspelled item or a lowercase nature becomes its own low-count
    slice rather than being filtered. The five neutral natures collapse into one "Neutral"
    statistical slice; its row additionally carries a "reported" list
    keeping the exact natures as subrows.

    Args:
        standings: A list of standings entry dicts in the shape returned
            by the Limitless API or reconstructed by storage.get_standings.
        target_id: The lowercase species ID to report the loadout of
            (e.g. ``"sneasler"``).
        attribute: One of LOADOUT_ATTRIBUTES ("item", "ability",
            "nature").
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 3-tuple of (sheets_with_target, sheets_reporting, rows) where
        sheets_with_target (int) is the number of usable sheets
        containing target_id, sheets_reporting (int) is the number of
        those sheets reporting the attribute — the denominator — and
        rows (list[dict]) holds one dict per slice, sorted by count
        descending then slice value ascending, keyed by value,
        sheets_with_value, and share_pct. The "Neutral" nature slice
        additionally carries "reported": a list of dicts with the same
        keys, one per exact neutral nature as reported, using the same
        sheets_reporting denominator.

    Raises:
        ValueError: If standings is not a list of dicts, or attribute
            is not one of LOADOUT_ATTRIBUTES.
    """
    if attribute not in LOADOUT_ATTRIBUTES:
        raise ValueError(
            f"Expected a loadout attribute from {LOADOUT_ATTRIBUTES}."
        )

    sheets_with_target, slots = _target_slots(standings, target_id, top_cut)

    counts: Counter[str] = Counter()
    components: Counter[str] = Counter()
    sheets_reporting = 0

    for slot in slots:
        raw = slot.get(attribute)
        if not isinstance(raw, str) or not raw.strip():
            # Not reported: excluded from this attribute's denominator.
            continue
        value = raw.strip()
        sheets_reporting += 1
        if attribute == "nature" and value in NEUTRAL_NATURES:
            counts["Neutral"] += 1
            components[value] += 1
        else:
            counts[value] += 1

    # Negative count for descending order; the slice value as tiebreaker
    # ensures deterministic output regardless of Counter internal order.
    ranked = sorted(counts, key=lambda slice_value: (-counts[slice_value], slice_value))
    rows: list[dict[str, Any]] = []
    for slice_value in ranked:
        row: dict[str, Any] = {
            "value": slice_value,
            "sheets_with_value": counts[slice_value],
            "share_pct": round(100 * counts[slice_value] / sheets_reporting, 2),
        }
        if slice_value == "Neutral":
            row["reported"] = [
                {
                    "value": nature,
                    "sheets_with_value": components[nature],
                    "share_pct": round(
                        100 * components[nature] / sheets_reporting, 2
                    ),
                }
                for nature in sorted(
                    components, key=lambda value: (-components[value], value)
                )
            ]
        rows.append(row)

    return sheets_with_target, sheets_reporting, rows


def calculate_move_spread(
    standings: list[dict[str, Any]], target_id: str, top_cut: int | None = None
) -> tuple[int, int, list[dict[str, Any]]]:
    """Spread the target species' moves over its usable sheets.

    Move counting is membership-based: every usable sheet containing
    target_id contributes each distinct move it reports, so a sheet
    with four moves counts once toward four slices and shares can sum
    past 100%. Sheets not reporting any move stay out of the
    denominator, so the spread states its own sample size. Surrounding
    whitespace is stripped before counting, so a padded move joins its
    unpadded slice. Other reported values count as-is: blank or
    non-string entries are not moves, and a sheet whose attacks list is
    missing or not a list reports no moves at all.

    Args:
        standings: A list of standings entry dicts in the shape returned
            by the Limitless API or reconstructed by storage.get_standings.
        target_id: The lowercase species ID to report the moves of
            (e.g. ``"sneasler"``).
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 3-tuple of (sheets_with_target, sheets_reporting, rows) where
        sheets_with_target (int) is the number of usable sheets
        containing target_id, sheets_reporting (int) is the number of
        those sheets reporting at least one move — the denominator —
        and rows (list[dict]) holds one dict per move, sorted by count
        descending then move ascending, keyed by value,
        sheets_with_value, and share_pct. Because counting is
        membership-based, the shares can sum past 100%.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    sheets_with_target, slots = _target_slots(standings, target_id, top_cut)

    counts: Counter[str] = Counter()
    sheets_reporting = 0

    for slot in slots:
        attacks = slot.get("attacks")
        if not isinstance(attacks, list):
            # Missing or malformed attack list: the sheet reports no moves.
            continue
        moves = {
            move.strip() for move in attacks if isinstance(move, str) and move.strip()
        }
        if not moves:
            # No valid move: the sheet stays out of this spread's
            # denominator.
            continue
        sheets_reporting += 1
        counts.update(moves)

    # Negative count for descending order; the move as tiebreaker
    # ensures deterministic output regardless of Counter internal order.
    ranked = sorted(counts, key=lambda move: (-counts[move], move))
    rows = [
        {
            "value": move,
            "sheets_with_value": counts[move],
            "share_pct": round(100 * counts[move] / sheets_reporting, 2),
        }
        for move in ranked
    ]
    return sheets_with_target, sheets_reporting, rows


def _set_component(value: Any) -> str | None:
    """Return a reported set component stripped, or None when unreported.

    Blank and non-string values are unreported; surrounding whitespace
    is stripped, and anything else counts as-is, garbage included.
    """
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _set_nature(value: Any) -> str | None:
    """Normalize a nature for set identity.

    The five neutral natures collapse into "Neutral"; any other
    reported nature counts as-is apart from surrounding whitespace.
    Missing, blank, or non-string values are None.
    """
    if isinstance(value, str) and value.strip():
        nature = value.strip()
        return "Neutral" if nature in NEUTRAL_NATURES else nature
    return None


def _set_moves(attacks: Any) -> list[str]:
    """Normalize a sheet's attacks into sorted moves for set identity.

    Non-string and blank entries are not moves. Duplicates are kept as
    reported; sorting makes the move order irrelevant to identity.
    """
    if not isinstance(attacks, list):
        return []
    return sorted(
        move.strip() for move in attacks if isinstance(move, str) and move.strip()
    )


def calculate_sets(
    standings: list[dict[str, Any]], target_id: str, top_cut: int | None = None
) -> tuple[int, list[dict[str, Any]]]:
    """Count the target species' sets and their popularity.

    A set is the target species together with its Item, Ability,
    Nature, and four Moves. Set identity ignores reported move order:
    two sheets with the same four moves in different order are one
    set. The five neutral natures collapse into one identity. Every
    usable sheet containing target_id contributes exactly one set, so
    set popularity is the set's share of the target's Usable sheets
    and the shares sum to 100%. Components that are missing, blank,
    or non-string count as unreported (None) rather than being
    filtered; surrounding whitespace is stripped from reported
    components, and the rest counts as-is, garbage included.

    Args:
        standings: A list of standings entry dicts in the shape returned
            by the Limitless API or reconstructed by storage.get_standings.
        target_id: The lowercase species ID to report the sets of
            (e.g. ``"sneasler"``).
        top_cut: Include only entries with placing 1 through top_cut.
            Pass None to include every placing.

    Returns:
        A 2-tuple of (sheets_with_target, rows) where
        sheets_with_target (int) is the number of usable sheets
        containing target_id — the denominator — and rows (list[dict])
        holds one dict per set, sorted by count descending then the
        components ascending (unreported components sort first, as
        empty strings), keyed by item, ability, nature, moves,
        sheets_with_set, and share_pct. moves is the set's moves as a
        sorted list; item, ability, and nature are the reported
        components or None when unreported.

    Raises:
        ValueError: If standings is not a list of dicts.
    """
    sheets_with_target, slots = _target_slots(standings, target_id, top_cut)

    counts: Counter[tuple[Any, ...]] = Counter()
    for slot in slots:
        identity = (
            _set_component(slot.get("item")),
            _set_component(slot.get("ability")),
            _set_nature(slot.get("nature")),
            tuple(_set_moves(slot.get("attacks"))),
        )
        counts[identity] += 1

    # Negative count for descending order; the components as tiebreaker
    # ensure deterministic output regardless of Counter internal order.
    ranked = sorted(
        counts,
        key=lambda identity: (
            -counts[identity],
            identity[0] or "",
            identity[1] or "",
            identity[2] or "",
            identity[3],
        ),
    )
    rows = [
        {
            "item": identity[0],
            "ability": identity[1],
            "nature": identity[2],
            "moves": list(identity[3]),
            "sheets_with_set": counts[identity],
            "share_pct": round(100 * counts[identity] / sheets_with_target, 2),
        }
        for identity in ranked
    ]
    return sheets_with_target, rows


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
    if not isinstance(events, list):
        raise ValueError("Expected a list of standings arrays, one per event.")
    for event in events:
        _validate_standings(event)

    standings = [entry for event in events for entry in event]
    eligible_entries, species_on_teams, names = _usable_teams(standings, top_cut)

    counts: Counter[str] = Counter()
    for species_on_team in species_on_teams:
        counts.update(species_on_team)

    sheets = len(species_on_teams)
    rows = _usage_rows(counts, sheets, names)
    return eligible_entries, sheets, rows
