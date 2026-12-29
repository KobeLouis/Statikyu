# Statikyu Roadmap

The goal is to turn tournament team sheets into a tool for scouting the competitive meta and building teams. Start with one Doubles regulation. Keep the calculations testable without a network connection or UI.

## Shipped

- [x] Analyze Pokémon usage from one Limitless event or a local standings file.
- [x] Rank common teammates by Pokémon ID with `--teammates`.
- [x] Filter by placing, limit terminal output, and export full rankings to CSV.
- [x] Include an offline example and tests for usage, teammate denominators, and CSV output.
- [x] SQLite storage layer (`storage.py` + `schema.sql`): idempotent event ingest, standings reconstruction, and pooled stats.
- [x] Multi-event selection: `--regulation` and `--events` import completed Limitless events into the store (`select_events`), and pooled usage is computed from sheets, not an average of event percentages.
- [x] Item/ability/nature loadout spreads for a target species: `--loadout` in the CLI reports each attribute's spread over the sheets reporting it, grouping the five neutral natures, stating a per-attribute sample size, and exporting to CSV.
- [x] Streamlit dashboard (`app.py`): usage chart, sortable table, teammate panel, regulation/event/top-cut filters, and source, event-count, and usable-sheet display. The regulation defaults to the run in effect on the official Bulbapedia schedule, falling back to detection over recent VGC events, then the newest stored event, then M-D. Parity with the CLI is asserted by offline tests.

## Next: Detail views and team building

- [ ] **Add Pokémon detail views.** Show common items, abilities, moves, and teammates. Item, ability, nature, and move spreads already ship in the CLI via `--loadout`, and set popularity via `--sets`; what remains is the dashboard views. Done when each breakdown shows its own sample size, excludes missing fields from that metric's denominator, and counts reported values as-is (no legality checking — a future checker is the place to enforce it). Mega-form tracking is sheet-side: stone hold rate and base/alternate form splits are **Loadout spreads** over **Mega Stones** — no battle-side (pairings) ingest, since items can't switch mid-match and battle data would only show whether a mega happened that game. Tera types are excluded for now — the mechanic is not in the game and the API's `tera` field is always null; re-add the term and stat when the game supports it.

## Later: Team building, matchup suggestions, and more sources

- [ ] **Build and save a team.** Add six searchable Species slots, duplicate-species checks, and local JSON save/load, shared by the CLI and the dashboard. Each Team binds one regulation at creation as immutable provenance — no gates. Suggestions rank Candidates for each empty slot by per-Species co-occurrence over the selected cohort's pooled Usable sheets, with per-anchor evidence. Defer full move and item legality checks.
- [ ] **Suggest which four to bring.** Compare the 15 groups of four from a user's six against an opponent's roster. Start with type coverage and shared weaknesses, return at least two options with reasons, and flag unknown moves or forms. Treat the result as a heuristic, not a win probability.
- [ ] **Add an official-circuit view.** Cross-check major event placements with [Play! Pokémon results](https://www.pokemon.com/us/play-pokemon/worlds/2026/event-results). Evaluate published sheets from organizer pages and [Limitless VGC Standings](https://standings.limitlessvgc.com/), which identifies its standings as independently calculated. Track sheet coverage and label Top 8 or Day 2 samples instead of treating them as the full field.
- [ ] **Add a separate ranked-ladder view.** Evaluate the unofficial [Pokémon Champions Battle Data API](https://championsbattledata.com/api_guide) and follow its [attribution and usage rules](https://championsbattledata.com/api-rules/). Show species rank as rank, not percentage, and keep in-game metrics separate from tournament statistics.

## Planned code structure

Keep the current scripts until multi-event import gives you a reason to split them. When the dashboard arrives, the CLI and UI should both call the same analytics functions.

```text
app.py                    # Streamlit presentation and filters
champions/
  __init__.py
  __main__.py             # CLI entry point
  limitless.py            # Fetch listings and standings
  ingest.py               # Normalize events, entries, and team sheets
  storage.py              # SQLite ingest/query (shipped at repo root)
  analytics.py            # Usage, teammates, and set breakdowns
  teams.py                # Add with the team builder
  matchups.py             # Add with the matchup helper
data/                     # Generated local snapshots, kept out of Git
tests/
  fixtures/               # Small offline standings examples
  test_analytics.py
  test_ingest.py
README.md
ROADMAP.md
```

**Data flow:** fetch → normalize → save → analyze → display. Retain event metadata and individual sheets so new metrics can be calculated without refetching. SQLite storage (`storage.py` + `schema.sql`) already exists and ingests idempotently; multi-event snapshots go through it. Accounts, scheduled updates, and full battle simulation can wait.
