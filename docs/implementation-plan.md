# Statikyu implementation plan — multi-event import + Streamlit dashboard

## Goal

Turn tournament team sheets into a tool for scouting the competitive meta. Ship multi-event import (all M-D regulation events) and a Streamlit dashboard that matches the CLI for the same selection.

## Settled design

- Storage: SQLite via shipped `storage.py` + `schema.sql` (see ADR 0001).
- Regulation: M-D default; user can pick the regulation via a filter; pooling filters to same-regulation events.
- Event selection: by event name, resolved to IDs via `GET /tournaments?game=VGC&format=M-D`; import all M-D events (paginated via limit/page).
- Pooled usage: from sheets (species counts divided by total usable sheets), top-cut applies per entry across all events.
- Architecture: minimal split — a shared analytics module + `app.py`; `champions/` deferred.
- Parity: offline tests; stdlib-only, no network.
- Dependency: `streamlit` added to `pyproject.toml`.

## Steps

1. Add `streamlit` to `pyproject.toml` dependencies.
2. Extract `calculate_usage`, `calculate_teammates`, and the new pooled analytics into a shared analytics module (e.g. `analytics.py`) that `usage.py` and `app.py` both import.
3. Implement event-name to ID resolution: `GET /tournaments?game=VGC&format=M-D` (paginated via limit/page), resolve each name to its ID.
4. Import all M-D events: fetch `details` + `standings` per resolved ID, ingest via `storage.py` `ingest_event` (idempotent). Store `format` as the regulation in the `events` table.
5. CLI: add `--regulation` filter and `--events` (by name) selection; keep `--from-file`, `--top-cut`, `--limit`, `--csv`.
6. Create `app.py` (Streamlit): usage chart, sortable table, teammate panel; event/regulation filters; display source, event count, and usable sheet count.
7. Parity tests: offline fixtures under `tests/`; assert CLI/dashboard rows match for the same selection (event names, regulation, top-cut).

## Done-when

- Re-importing an event does not inflate the counts (idempotent ingest).
- Pooled usage is computed from sheets, not an average of per-event percentages.
- The dashboard matches the CLI for the same selection and displays the source, event count, and usable sheet count.
- Tests stay offline and stdlib-only.

## Deferred

- `champions/` package restructure (until the Later milestones).
- Accounts, scheduled updates, and full battle simulation.
