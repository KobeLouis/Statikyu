# Statikyu Roadmap

The goal is to turn tournament team sheets into a tool for scouting the competitive meta and building teams. Start with one Doubles regulation. Keep the calculations testable without a network connection or UI.

## Shipped

- [x] Analyze Pokémon usage from one Limitless event or a local standings file.
- [x] Rank common teammates by Pokémon ID with `--teammates`.
- [x] Filter by placing, limit terminal output, and export full rankings to CSV.
- [x] Include an offline example and tests for usage, teammate denominators, and CSV output.
- [x] SQLite storage layer (`storage.py` + `schema.sql`): idempotent event ingest, standings reconstruction, and pooled stats.

## Next: Multi-event analysis and a dashboard

- [ ] **Import a small set of completed events.** Start with manually selected Limitless event IDs from the same regulation. Save one SQLite snapshot per event via the shipped `storage.py` `ingest_event`, with the source URL, event ID, date, regulation, and individual team sheets. Done when reimporting an event doesn't inflate the counts and pooled usage is calculated from sheets, not an average of event percentages.
- [ ] **Ship a Streamlit dashboard.** Show a usage chart, sortable table, and teammate panel with event and All / Top 8 filters. Done when the dashboard matches the CLI for the same selection and displays the source, event count, and usable sheet count. This is the first usable web release.
- [ ] **Add Pokémon detail views.** Show common items, abilities, moves, and teammates. Done when each breakdown shows its own sample size and excludes missing fields from that metric's denominator.

## Later: Team building, matchup suggestions, and more sources

- [ ] **Build and save a team.** Add six searchable slots, a roster for one regulation, duplicate-species checks, and local JSON save/load. Show common teammates as suggestions with counts. Defer full move and item legality checks.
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

**Data flow:** fetch → normalize → save → analyze → display. Retain event m etadata and individual sheets so new metrics can be calculated without refetching. SQLite storage (`storage.py` + `schema.sql`) already exists and ingests idempotently; multi-event snapshots go through it. Accounts, scheduled updates, and full battle simulation can wait.
