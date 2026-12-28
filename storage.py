"""SQLite storage layer for tournament standings.

Provides functions to ingest standings from the Limitless API and
query them back in a format compatible with calculate_usage and
calculate_teammates.

All functions accept an sqlite3.Connection so tests can use in-memory
databases and production code can use on-disk databases interchangeably.

Data flow: fetch -> ingest -> query -> analyze -> display.
"""

import sqlite3
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone

# The SQLite snapshot store the multi-event selection writes to. The data/
# directory is gitignored, so select_events creates its parent folder.
DEFAULT_DB_PATH = "data/statikyu.db"

# Loadout columns the sheets table carries beyond the species itself
# (issue #9). Databases created before the loadout change keep their old
# tables; _migrate_sheets adds whatever is missing on init.
_LOADOUT_COLUMNS = (
    "item",
    "ability",
    "nature",
    "move_1",
    "move_2",
    "move_3",
    "move_4",
)


def _migrate_sheets(conn: sqlite3.Connection) -> None:
    """Add loadout columns missing from a pre-loadout sheets table.

    init_db runs this on every connect, so databases created before the
    loadout change gain the columns without a rewrite. Their existing
    rows keep null loadout and reconstruct without loadout keys.

    Args:
        conn: An active sqlite3.Connection.
    """
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(sheets)")
    existing = {row[1] for row in cursor.fetchall()}
    for column in _LOADOUT_COLUMNS:
        if column not in existing:
            cursor.execute(f"ALTER TABLE sheets ADD COLUMN {column} TEXT")


def _schema_path() -> Path:
    """Return the path to schema.sql relative to this module."""
    return Path(__file__).resolve().parent / "schema.sql"

def init_db(db_path: str | Path) -> sqlite3.Connection:
    """Initialize the database from schema.sql and return a connection.

    Creates tables if they don't exist. Safe to call multiple times.

    Args:
        db_path: Path to the SQLite database file.

    Returns:
        A connected sqlite3.Connection with WAL mode and foreign keys enabled.
    """
    # The store's parent directory may not exist yet (data/ is gitignored);
    # create it so a first-run caller never hits an unopenable path.
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    schema = _schema_path().read_text(encoding="utf-8")
    conn.executescript(schema)
    _migrate_sheets(conn)
    return conn


def _new_connection(db_path: str | Path) -> sqlite3.Connection:
    """Create a new connection with foreign keys enabled.

    PRAGMA foreign_keys must be set per-connection, so this helper
    ensures every new connection has it enabled.

    Args:
        db_path: Path to the SQLite database file.

    Returns:
        A connected sqlite3.Connection with foreign keys enabled.
    """
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    return conn



def ingest_event(
    conn: sqlite3.Connection,
    event_id: str,
    standings: list[dict],
    metadata: dict | None = None,
) -> int:
    """Ingest standings into the database.

    Upserts the event record and each entry. Deletes old sheets for
    re-ingested entries and inserts new ones. Each sheet row persists
    the reported Loadout — item, ability, nature, and moves — verbatim;
    values the API leaves null stay null, and tera is deliberately not
    stored. Idempotent: calling this twice with the same data produces
    the same counts.

    Args:
        conn: An active sqlite3.Connection with foreign keys enabled.
        event_id: The Limitless tournament ID.
        standings: A list of standings entry dicts from the API.
        metadata: Optional dict with keys like name, date, regulation,
            source_url. Stored in the events table.

    Returns:
        Number of entries with usable sheets for the ingested event.
    """
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    # Upsert event metadata
    meta = metadata or {}
    cursor.execute(
        """INSERT INTO events (event_id, name, date, regulation, source_url, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(event_id) DO UPDATE SET
               name=excluded.name,
               date=excluded.date,
               regulation=excluded.regulation,
               source_url=excluded.source_url,
               fetched_at=excluded.fetched_at""",
        (
            event_id,
            meta.get("name"),
            meta.get("date"),
            meta.get("regulation"),
            meta.get("source_url"),
            now,
        ),
    )

    sheets_written = 0

    for entry in standings:
        placing = entry.get("placing")
        participant_id = entry.get("participant_id") or entry.get("id") or entry.get("name")
        if not participant_id:
            # Fall back to a content hash so re-ingest is order-independent:
            # position-based ids (entry-{index}) shift when the standings
            # list is reordered, creating duplicate entries under the
            # UNIQUE(event_id, participant_id) index.
            payload = json.dumps(entry, sort_keys=True)
            participant_id = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        decklist = entry.get("decklist")

        # Upsert entry
        cursor.execute(
            """INSERT INTO entries (event_id, participant_id, placing)
               VALUES (?, ?, ?)
               ON CONFLICT(event_id, participant_id) DO UPDATE SET
               placing=excluded.placing""",
            (event_id, participant_id, placing),
        )

        # Get the entry's rowid. ON CONFLICT DO UPDATE does not set
        # cursor.lastrowid (it keeps the prior INSERT's value), so look
        # the rowid up explicitly after the upsert.
        cursor.execute(
            "SELECT id FROM entries WHERE event_id = ? AND participant_id = ?",
            (event_id, participant_id),
        )
        entry_row = cursor.fetchone()
        if entry_row is None:
            continue
        entry_id = entry_row[0]

        # Delete old sheets for this entry
        cursor.execute("DELETE FROM sheets WHERE entry_id = ?", (entry_id,))

        # Insert new sheets (one row per unique species per team)
        if isinstance(decklist, list):
            species_seen: set[str] = set()
            for pokemon in decklist:
                if not isinstance(pokemon, dict):
                    continue
                species_id = pokemon.get("id")
                if not isinstance(species_id, str) or not species_id.strip():
                    continue
                if species_id in species_seen:
                    continue
                species_seen.add(species_id)
                pokemon_name = pokemon.get("name") or species_id
                # The API reports moves as 'attacks'; VGC sheets carry
                # exactly four, one column each. Reported values count
                # as-is — no validation or normalization (issue #9).
                # Copy before padding so the caller's slot stays intact.
                attacks = pokemon.get("attacks")
                moves = list(attacks) if isinstance(attacks, list) else []
                moves += [None] * (4 - len(moves))
                cursor.execute(
                    """INSERT INTO sheets
                       (entry_id, pokemon_id, pokemon_name,
                        item, ability, nature,
                        move_1, move_2, move_3, move_4)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        entry_id,
                        species_id,
                        pokemon_name,
                        pokemon.get("item"),
                        pokemon.get("ability"),
                        pokemon.get("nature"),
                        *moves,
                    ),
                )
                sheets_written += 1

    conn.commit()
    # Return the number of entries with usable sheets (not total species rows)
    cursor.execute(
        "SELECT COUNT(DISTINCT entry_id) FROM sheets WHERE entry_id IN (SELECT id FROM entries WHERE event_id = ?)",
        (event_id,),
    )
    return cursor.fetchone()[0]


def get_standings(
    conn: sqlite3.Connection,
    event_id: str | None = None,
    top_cut: int | None = None,
) -> list[dict]:
    """Reconstruct standings list from the database.

    Returns entries in the same shape expected by calculate_usage and
    calculate_teammates: each dict has a ``placing`` key and optionally
    a ``decklist`` key with a list of pokemon dicts. Each decklist slot
    carries its ``id`` and ``name`` plus any Loadout attributes the sheet
    reported (``item``, ``ability``, ``nature``, and ``attacks``); slots
    stored without a loadout reconstruct with those keys absent, so
    sheets that don't report an attribute stay out of its denominator.

    Args:
        conn: An active sqlite3.Connection.
        event_id: Limitless tournament ID. Pass None for all events.
        top_cut: Only include entries with placing 1..top_cut.

    Returns:
        A list of standings entry dicts.
    """
    cursor = conn.cursor()

    conditions = []
    params: list = []

    if event_id is not None:
        conditions.append("e.event_id = ?")
        params.append(event_id)

    if top_cut is not None:
        conditions.append("e.placing >= 1 AND e.placing <= ?")
        params.append(top_cut)

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""

    cursor.execute(
        f"""SELECT e.id, e.placing, s.pokemon_id, s.pokemon_name,
                   s.item, s.ability, s.nature,
                   s.move_1, s.move_2, s.move_3, s.move_4
            FROM entries e
            LEFT JOIN sheets s ON s.entry_id = e.id
            {where}
            ORDER BY e.id, s.pokemon_id""",
        params,
    )

    # Group results by entry_id
    entries_map: dict[int, dict] = {}
    for row in cursor.fetchall():
        (
            entry_id,
            placing,
            pokemon_id,
            pokemon_name,
            item,
            ability,
            nature,
            move_1,
            move_2,
            move_3,
            move_4,
        ) = row
        if entry_id not in entries_map:
            entries_map[entry_id] = {
                "placing": placing,
                "decklist": [],
            }
        if pokemon_id is not None:
            slot = {"id": pokemon_id, "name": pokemon_name or pokemon_id}
            # Null loadout means the sheet didn't report the attribute:
            # omit the key rather than returning None (issue #9).
            if item is not None:
                slot["item"] = item
            if ability is not None:
                slot["ability"] = ability
            if nature is not None:
                slot["nature"] = nature
            moves = [m for m in (move_1, move_2, move_3, move_4) if m is not None]
            if moves:
                slot["attacks"] = moves
            entries_map[entry_id]["decklist"].append(slot)

    return list(entries_map.values())


def get_event_info(
    conn: sqlite3.Connection,
    event_id: str,
) -> dict | None:
    """Retrieve metadata for a stored event.

    Args:
        conn: An active sqlite3.Connection.
        event_id: The Limitless tournament ID.

    Returns:
        A dict with event metadata keys, or None if not found.
    """
    cursor = conn.cursor()
    cursor.execute(
        "SELECT event_id, name, date, regulation, source_url, fetched_at FROM events WHERE event_id = ?",
        (event_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "event_id": row[0],
        "name": row[1],
        "date": row[2],
        "regulation": row[3],
        "source_url": row[4],
        "fetched_at": row[5],
    }


def get_pool_stats(conn: sqlite3.Connection) -> dict:
    """Get summary statistics across all stored events.

    Args:
        conn: An active sqlite3.Connection.

    Returns:
        A dict with event_count, entry_count, and sheet_count.
    """
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM events")
    event_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM entries")
    entry_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM sheets")
    sheet_count = cursor.fetchone()[0]
    return {
        "event_count": event_count,
        "entry_count": entry_count,
        "sheet_count": sheet_count,
    }


def list_event_ids(
    conn: sqlite3.Connection,
    regulation: str | None = None,
) -> list[str]:
    """Return stored event IDs in sorted order, optionally by regulation.

    Sorted order keeps pooled usage deterministic regardless of import
    order. Events stored under other regulations are excluded when
    ``regulation`` is given, so a pooled query never mixes regulations.

    Args:
        conn: An active sqlite3.Connection.
        regulation: Only include events whose stored regulation matches.
            Pass None for every stored event.

    Returns:
        A sorted list of stored event IDs.
    """
    cursor = conn.cursor()
    if regulation is None:
        cursor.execute("SELECT event_id FROM events ORDER BY event_id")
    else:
        cursor.execute(
            "SELECT event_id FROM events WHERE regulation = ? ORDER BY event_id",
            (regulation,),
        )
    return [row[0] for row in cursor.fetchall()]


def list_regulations(conn: sqlite3.Connection) -> list[str]:
    """Return the distinct stored regulations, sorted.

    Events without a stored regulation are excluded, so the dashboard's
    regulation selector only offers pools it can actually build.

    Args:
        conn: An active sqlite3.Connection.

    Returns:
        A sorted list of distinct regulation strings.
    """
    cursor = conn.cursor()
    cursor.execute(
        "SELECT DISTINCT regulation FROM events WHERE regulation IS NOT NULL ORDER BY regulation"
    )
    return [row[0] for row in cursor.fetchall()]


def list_recent_events(conn: sqlite3.Connection, limit: int = 2) -> list[dict]:
    """Return up to ``limit`` stored events that carry a regulation, newest first.

    Ordered by date descending (ISO dates sort lexicographically) so
    latest-regulation detection can walk back through recent stored
    events until one yields a regulation. Events without a stored
    regulation are skipped; events without a date sort last.

    Args:
        conn: An active sqlite3.Connection.
        limit: The maximum number of events to return.

    Returns:
        A list of dicts with event_id, name, regulation, and date keys.
    """
    cursor = conn.cursor()
    cursor.execute(
        """SELECT event_id, name, regulation, date
           FROM events
           WHERE regulation IS NOT NULL
           ORDER BY date DESC
           LIMIT ?""",
        (limit,),
    )
    return [
        {"event_id": row[0], "name": row[1], "regulation": row[2], "date": row[3]}
        for row in cursor.fetchall()
    ]
