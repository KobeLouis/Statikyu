CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    name TEXT,
    date TEXT,
    regulation TEXT,
    source_url TEXT,
    fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    participant_id TEXT,
    placing INTEGER,
    UNIQUE(event_id, participant_id)
);

CREATE TABLE IF NOT EXISTS sheets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    pokemon_id TEXT NOT NULL,
    pokemon_name TEXT NOT NULL,
    item TEXT,
    ability TEXT,
    nature TEXT,
    move_1 TEXT,
    move_2 TEXT,
    move_3 TEXT,
    move_4 TEXT
);

CREATE INDEX IF NOT EXISTS idx_entries_placing ON entries(event_id, placing);
CREATE INDEX IF NOT EXISTS idx_sheets_entry ON sheets(entry_id);
CREATE INDEX IF NOT EXISTS idx_sheets_pokemon ON sheets(pokemon_id);
