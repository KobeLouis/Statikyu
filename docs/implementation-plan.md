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

1. Add `streamlit` to `pyproject.toml` dependencies. ✅
2. Extract `calculate_usage`, `calculate_teammates`, and the new pooled analytics into a shared analytics module (e.g. `analytics.py`) that `usage.py` and `app.py` both import. ✅
3. Implement event-name to ID resolution: `GET /tournaments?game=VGC` (unfiltered, paginated via limit/page — the API `format` filter is dropped because organizers file most recent events under `format=CUSTOM`), resolve each name to its ID. ✅
4. Import all events of the regulation: fetch `details` + `standings` per resolved ID, ingest via `storage.py` `ingest_event` (idempotent). Store the regulation the selection classified the event under — the token in its name, else its date against the official schedule — not the API's `format` field. ✅
5. CLI: add `--regulation` filter and `--events` (by name) selection; keep `--from-file`, `--top-cut`, `--limit`, `--csv`. ✅
6. Create `app.py` (Streamlit): usage chart, sortable table, teammate panel; event/regulation filters; display source, event count, and usable sheet count. ✅
7. Parity tests: offline fixtures under `tests/`; assert CLI/dashboard rows match for the same selection (event names, regulation, top-cut). ✅

## Status (2026-12-21)

Steps 1–7 shipped. Addenda agreed during design review (issue #8):

- **Latest-regulation detection** (recency-weighted voting deferred): the regulation filter/flag defaults to a majority vote over the regulation tokens (`M-<letter>`, any spelling — `M-D`, `M_D`, `M/D`, `MD`) carried by the up-to-10 most recent VGC listing event names, ties broken toward the newer named event; token-less names are skipped and the API's `format` field is ignored because organizers file most events under `format=CUSTOM`. Fallback chain is newest stored event → `M-D`. The source and evidence string are surfaced in both the CLI and the dashboard. The chain has since been reordered — the official Bulbapedia schedule is resolved first and this vote is the second source (see `docs/adr/0003-bulbapedia-regulation-schedule.md`).
- **Selection-scoped pooling:** `select_events` pools exactly the selected event IDs (not the whole stored regulation), so a named selection can never leak in unrelated stored events.
- Parity tests live in `tests/test_dashboard.py`; `app.py` itself is presentation-only and manual-tested (Streamlit is a runtime dependency, not imported by tests).
- Steps 3–4 text updated 2026-12-22 to match the shipped code (no `format=` filter; the stored regulation comes from the name token / schedule classification, not the API's `format` field).

## Done-when

- Re-importing an event does not inflate the counts (idempotent ingest).
- Pooled usage is computed from sheets, not an average of per-event percentages.
- The dashboard matches the CLI for the same selection and displays the source, event count, and usable sheet count.
- Tests stay offline and stdlib-only.

## Deferred

- `champions/` package restructure (until the Later milestones).
- Accounts, scheduled updates, and full battle simulation.
