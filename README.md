# Statikyu

A Python CLI and Streamlit dashboard for exploring which Pokémon appear on published competitive team sheets and who their most common teammates are. It analyzes a single Limitless tournament or pools events from one regulation, and can export the full ranking to CSV.

**Project status:** Single-event usage, teammate, loadout-spread, and set-popularity analysis, multi-event pooled selection, and the Streamlit dashboard are working. Team-building tools are planned in the [roadmap](ROADMAP.md).

## Quick start

Open a terminal in the folder containing `usage.py`. Requires Python 3.12+. The CLI uses only the standard library, so running it needs no packages; the dashboard additionally needs `streamlit` (`pip install -e .` or `pip install streamlit`). If `python` doesn't work, try `python3` on macOS/Linux or `py` on Windows.

```sh
# Run offline: rank teammates on the included sample.
python usage.py --from-file sample_standings.json --teammates sneasler

# Run offline: report Sneasler's set popularity on the included sample.
python usage.py --from-file sample_standings.json --sets sneasler

# Fetch the default event and export species usage.
python usage.py --csv usage.csv

# Analyze Sneasler's teammates among the top eight finishers.
python usage.py --teammates sneasler --top-cut 8 --limit 5 --csv teammates.csv

# Report a Pokémon's loadout spreads, including its move spread.
python usage.py --loadout sneasler

# Report a Pokémon's set popularity.
python usage.py --sets sneasler

# Pool usage across every event in the M-D regulation.
python usage.py --regulation M-D --top-cut 8

# Serve the dashboard.
streamlit run app.py
```

## Dashboard

`streamlit run app.py` opens the dashboard over the same shared analytics the CLI uses, so the two match for the same selection. The sidebar offers a regulation filter, an event multi-select, and an All / Top 8 cut; an **Import / Refresh events** button runs the same import the CLI's `--regulation` runs: it fetches and stores **every event of the selected regulation** (idempotent), while the event multi-select filters what the views show. The main view shows a usage bar chart, a sortable table, a teammate panel, and the source, event count, and usable-sheet count.

The regulation filter defaults to the **latest regulation**: Bulbapedia's official [Regulation Sets in Pokémon Champions](https://bulbapedia.bulbagarden.net/wiki/Regulation_Sets_in_Pok%C3%A9mon_Champions) schedule first, then majority vote across regulation tokens (`M-<letter>`, any spelling) in recent event names, then the newest stored event, then `M-D` — each source best effort, never erroring. `docs/adr/0003-bulbapedia-regulation-schedule.md` records the full rules, including boundary instants and the wiki-lag case. The chosen source and detection evidence (e.g. `official schedule: M-D Run 1 active 2026-12-02 to 2027-03-03 (Bulbapedia)`) are shown under the filters. Events are stored in `data/statikyu.db` (gitignored); re-importing is idempotent.

In the offline example, Garchomp and Rillaboom each appear on **1 of 2 Sneasler teams (50%)**. The other usable sheet does not contain Sneasler, so it does not enter the teammate denominator.

The default live event is the [Chaos League Sunday Slam #120](https://play.limitlesstcg.com/tournament/6af8de97b2fccaf0272d2840), a community Reg M-C tournament. To use a different event, find a completed VGC event with published sheets on [Limitless Play](https://play.limitlesstcg.com/tournaments/completed?game=VGC), copy the ID from its URL, and pass it with `--event`.

| Option | What it does |
| --- | --- |
| `--event ID` | Fetch standings for a specific Limitless event. |
| `--from-file PATH` | Read local standings JSON instead of fetching an event. |
| `--teammates POKEMON_ID` | Rank teammates for a Pokémon ID, such as `sneasler`. Use the `pokemon_id` column in a usage CSV to find IDs. Cannot be combined with `--loadout` or `--sets`. |
| `--loadout POKEMON_ID` | Report the item, ability, nature, and move spreads for a Pokémon ID, such as `sneasler`. Each spread divides by the sheets reporting that attribute and states its own sample size; the five neutral natures group into one statistical slice whose subrows show the exact natures as reported; the move spread is membership-based — it counts the sheets containing each move, four per sheet, like teammate percentages, so its shares can sum past 100%; reported values count as-is, garbage included. Use the `pokemon_id` column in a usage CSV to find IDs. Cannot be combined with `--teammates` or `--sets`. |
| `--sets POKEMON_ID` | Report set popularity for a Pokémon ID, such as `sneasler`: how often each Item + Ability + Nature + four-Moves combination appears among the sheets containing the target. Move order does not affect identity, and the five neutral natures group into one; each set's popularity is its share of the target's Usable sheets, stated with the sample size. Reported values count as-is, garbage included. Use the `pokemon_id` column in a usage CSV to find IDs. Cannot be combined with `--teammates` or `--loadout`. |
| `--top-cut N` | Only include entries with reported placings from 1 through N. |
| `--limit N` | Limit terminal rows; defaults to 10. |
| `--csv PATH` | Export all rows for the selected analysis, regardless of `--limit`, when results are available. |
| `--regulation TOKEN` | Select a multi-event pool by regulation token, such as `M-D` (spelled `MD`, `M_D`, `M/D`, or `M D` likewise). Matching reads the token in each event's name, or its date against the official schedule for names without one; the API's `format` filter is not used. When omitted, defaults to the latest regulation (official schedule first; see the Dashboard section; fallback: newest stored event, then `M-D`); the detection evidence is printed. Cannot be combined with `--event` or `--from-file`. |
| `--events NAME ...` | Select specific events by name within the regulation's listing. Cannot be combined with `--event` or `--from-file`. |

## Data source

The live source is the [Limitless Play tournament API](https://docs.limitlesstcg.com/developer/tournaments.html), which provides team sheets with standings when available. Its tournament endpoints [do not require an API key](https://docs.limitlesstcg.com/developer.html). These stats describe **registered teams with usable sheets**, not Pokémon brought to individual games, official circuit-wide usage, or in-game ranked usage.

## Project layout and tests

```text
usage.py                  # CLI: fetch standings, calculate rankings, export CSV
app.py                    # Streamlit dashboard (presentation over the shared analytics)
analytics.py              # Usage, teammate, loadout-spread, set-popularity, and pooled-usage analytics shared by CLI and dashboard
regulations.py            # Regulation domain: tokens, official schedule, and period resolution shared by CLI and dashboard
storage.py                # SQLite storage layer (ingest, query snapshots)
schema.sql                # SQLite schema for events, entries, and sheets
sample_standings.json     # Small offline fixture
Dockerfile                # Minimal container build
docker-compose.yml        # Local service orchestration
pyproject.toml            # Project metadata and configuration
scripts/git-hooks/        # Tracked pre-commit hook (file rules + test suite)
data/                     # Generated local snapshots (gitignored)
tests/
    __init__.py
    test_analytics.py     # Shared analytics and CLI re-export tests
    test_usage.py         # Offline calculation and CLI tests
    test_storage.py       # SQLite ingest, query, and pool statistics tests
    test_cli.py           # Multi-event selection flags and CLI dispatch tests
    test_import.py        # Fixture-driven selection and pooled-usage tests
    test_dashboard.py     # Latest-regulation detection and CLI/dashboard parity tests
    test_regulations.py   # Regulation tokens, schedule parsing, and date-resolution tests
ROADMAP.md                # Milestones and planned architecture
```

Run `python -m unittest -v` from the project folder. The tests use local data and don't call the live API. A pre-commit hook checks staged files against the `.editorconfig` rules (final newline, no trailing whitespace) and runs the suite before every commit; enable it once per clone with `git config core.hooksPath scripts/git-hooks`.

This is an unofficial fan project and is not affiliated with Nintendo, The Pokémon Company, or Limitless.
