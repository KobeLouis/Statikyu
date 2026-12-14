# 0001 — SQLite snapshot store for multi-event imports

## Context

The Statikyu roadmap originally specified "start with local JSON; add SQLite when querying across events becomes awkward." However, the SQLite storage layer (`storage.py` + `schema.sql`) shipped ahead of schedule, already implementing idempotent event ingest (events/entries/sheets tables), standings reconstruction, and pooled stats. The upcoming multi-event import + Streamlit dashboard needs a store that (a) handles re-importing events without inflating counts, and (b) supports pooled usage queries across events computed from individual sheets.

## Decision

Use the shipped SQLite layer (`storage.py` + `schema.sql`) as the snapshot store for multi-event imports. Each completed event is ingested via `ingest_event` with metadata (source URL, event ID, date, regulation/format, individual team sheets). Pooled usage is computed from individual sheets (species counts divided by total usable sheets), not an average of per-event percentages. Local JSON snapshots are deferred.

## Status

Accepted — December 2026. The code is the source of truth; ROADMAP.md, README.md, and GLOSSARY.md were corrected to match.

## Consequences

- Multi-event imports go through SQLite; idempotent re-ingestion prevents count inflation.
- Pooled queries across events are supported from stored sheets.
- The `champions/` package restructure is deferred until the Later milestones (team builder, matchup suggestions, official-circuit, ranked-ladder).
- A future reader wondering "why SQLite ahead of the roadmap?" now has the context: the storage layer shipped before the multi-event milestone, and the roadmap was stale.
