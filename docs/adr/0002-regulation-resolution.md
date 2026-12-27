# 0002 — Resolve the current regulation from the official schedule, falling back to event-name detection

## Context

Statikyu needs a default **Regulation** — the "Latest regulation" — shared by the CLI and the dashboard. The Limitless API's `format` field cannot supply it: organizers file most recent VGC events under `format=CUSTOM`, so the field is unreliable and is ignored everywhere in this project.

## Decision

Resolve the Latest regulation in priority order, each source best effort, never erroring on a source failure:

1. **Official schedule** (Bulbapedia's "Regulation Sets in Pokémon Champions" page, read through its MediaWiki API): the **Regulation** of the run governing now. An instant between two runs counts as the run that most recently ended — an event between M-C's end and M-D's start counts as M-C — as does an instant after the last listed run. Where two runs share a boundary instant (one run's end equals the next run's start, as the Bulbapedia table writes it), the later run wins. The schedule defers to detection when now falls past its last listed run, since the wiki has not caught up with a newly launched regulation.
2. **Name-token detection**: the most frequent **Regulation token** among the 10 most recent VGC event names, tie-break by recency (newest named event wins).
3. **Newest stored event** that carries a regulation (walking back through the snapshot store).
4. **Hardcoded default `M-D`** as the last resort.

The same schedule classifies token-less events by date during pool selection; when the schedule is unreachable, token-less events are skipped rather than guessed. Manual selection (`--regulation`, the dashboard selector) always overrides this resolution — it only supplies the default both interfaces share.

## Status

Superseded by [0003 — Bulbapedia regulation schedule as the current-regulation source](0003-bulbapedia-regulation-schedule.md). Accepted — December 2026. The rules were already implemented in `usage.py` (`latest_regulation`, `period_for_date`) and documented in GLOSSARY.md and the README; this ADR records *why* and keeps GLOSSARY.md to definitions only.

## Consequences

- The current-regulation default depends on a third-party wiki page whose shape can change; every failure mode falls through to detection instead of erroring.
- The hardcoded `M-D` default is a deliberate last resort, not a statement that M-D is current — someone will want to change it once M-E launches, and that's the point.
- Stored events carry the regulation resolved at import time, so the stored-event fallback reflects what was imported, not what is current today.
