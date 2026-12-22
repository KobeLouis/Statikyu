# Statikyu

A Python CLI for exploring which Pokémon appear on published competitive team sheets and who their most common teammates are. It analyzes a single Limitless tournament or pools events from one regulation, and can export the full ranking to CSV.

**Project status:** Single-event usage and teammate analysis and multi-event pooled selection are working. A dashboard and team-building tools are planned in the [roadmap](ROADMAP.md).

## Quick start

Open a terminal in the folder containing `usage.py`. Requires Python 3.12+. The CLI uses only the standard library, so running it needs no packages; `pyproject.toml` declares `streamlit` for the planned Streamlit dashboard. If `python` doesn't work, try `python3` on macOS/Linux or `py` on Windows.

```sh
# Run offline: rank teammates on the included sample.
python usage.py --from-file sample_standings.json --teammates sneasler

# Fetch the default event and export species usage.
python usage.py --csv usage.csv

# Analyze Sneasler's teammates among the top eight finishers.
python usage.py --teammates sneasler --top-cut 8 --limit 5 --csv teammates.csv

# Pool usage across every event in the M-D regulation.
python usage.py --regulation M-D --top-cut 8
```

In the offline example, Garchomp and Rillaboom each appear on **1 of 2 Sneasler teams (50%)**. The other usable sheet does not contain Sneasler, so it does not enter the teammate denominator.

The default live event is the [Chaos League Sunday Slam #120](https://play.limitlesstcg.com/tournament/6af8de97b2fccaf0272d2840), a community Reg M-C tournament. To use a different event, find a completed VGC event with published sheets on [Limitless Play](https://play.limitlesstcg.com/tournaments/completed?game=VGC), copy the ID from its URL, and pass it with `--event`.

| Option | What it does |
| --- | --- |
| `--event ID` | Fetch standings for a specific Limitless event. |
| `--from-file PATH` | Read local standings JSON instead of fetching an event. |
| `--teammates POKEMON_ID` | Rank teammates for a Pokémon ID, such as `sneasler`. Use the `pokemon_id` column in a usage CSV to find IDs. |
| `--top-cut N` | Only include entries with reported placings from 1 through N. |
| `--limit N` | Limit terminal rows; defaults to 10. |
| `--csv PATH` | Export all rows for the selected analysis, regardless of `--limit`, when results are available. |
| `--regulation FORMAT` | Select a multi-event pool by regulation, such as `M-D` (the default). Cannot be combined with `--event` or `--from-file`. |
| `--events NAME ...` | Select specific events by name within the regulation's listing. Cannot be combined with `--event` or `--from-file`. |

## Data source

The live source is the [Limitless Play tournament API](https://docs.limitlesstcg.com/developer/tournaments.html), which provides team sheets with standings when available. Its tournament endpoints [do not require an API key](https://docs.limitlesstcg.com/developer.html). These stats describe **registered teams with usable sheets**, not Pokémon brought to individual games, official circuit-wide usage, or in-game ranked usage.

## Project layout and tests

```text
usage.py                  # Fetch standings, calculate rankings, export CSV
analytics.py              # Usage, teammate, and pooled-usage analytics shared by CLI and dashboard
storage.py                # SQLite storage layer (ingest, query snapshots)
schema.sql                # SQLite schema for events, entries, and sheets
sample_standings.json     # Small offline fixture
Dockerfile                # Minimal container build
docker-compose.yml        # Local service orchestration
pyproject.toml            # Project metadata and configuration
data/                     # Generated local snapshots (gitignored)
tests/
    __init__.py
    test_analytics.py     # Shared analytics and CLI re-export tests
    test_usage.py         # Offline calculation and CLI tests
    test_storage.py       # SQLite ingest, query, and pool statistics tests
    test_cli.py           # Multi-event selection flags and CLI dispatch tests
    test_import.py        # Fixture-driven selection and pooled-usage tests
ROADMAP.md                # Milestones and planned architecture
```

Run `python -m unittest -v` from the project folder. The tests use local data and don't call the live API.

This is an unofficial fan project and is not affiliated with Nintendo, The Pokémon Company, or Limitless.
