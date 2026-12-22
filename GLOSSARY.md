# Glossary

Domain terms for the Statikyu project. Add terms here as the domain evolves.

| Term | Definition |
| --- | --- |
| Event | A completed Limitless tournament, identified by its tournament ID. |
| Entry | One row of an event's standings: one participant's Placing and the Team sheet they published. |
| Placing | The rank a participant reported at an event, 1 being the winner; some Entries report none. |
| Top cut | A filter including only Entries with reported Placings 1 through N. |
| Species | A Pokémon species identified by its lowercase ID string (e.g. `sneasler`) — the API's `id` field; its display name falls back to the ID when the API omits one. The unit every usage and teammate statistic counts, and counted at most once per Team sheet. |
| Valid Pokémon | A Team sheet slot carrying a non-empty Species ID. Slots with a missing or blank ID are ignored; a Team sheet with no Valid Pokémon is not Usable. |
| Team sheet | The published list of Pokémon a participant brought to an event; the Limitless API calls it a "decklist". |
| Usable sheet | A Team sheet with at least one Valid Pokémon; the denominator for usage and teammate percentages. |
| Eligible entry | An Entry inside the Top cut — or every Entry when no Top cut applies — counted whether or not its Team sheet is Usable. Always at least as many as Usable sheets. |
| Cohort | The Entries an analysis covers: every Entry of the selected event(s), narrowed by the Top cut. |
| Published teams | The count of Usable sheets in the Cohort. |
| Target species | The Species a teammate analysis asks about, given as a Species ID (e.g. `--teammates sneasler`). Its Usable-sheet count is the teammate-percentage denominator. |
| Teammate | A Species appearing on the same Usable sheet as a Target species, excluding the Target species itself. |
| Regulation | An event's format rules; events pooled together must share one regulation. Read from the event name's regulation token when the name carries one, else from the event's date against the regulation schedule; never from the API's format field, because organizers file most recent events under `format=CUSTOM`. |
| Pooled usage | Usage computed from individual sheets across events (Species counts divided by total Usable sheets), not an average of per-event percentages. |
| Event resolution | An event name mapped to its tournament ID via the recent VGC tournament listing (GET /tournaments?game=VGC, regulation matched by name); resolves the selection for multi-event import. |
| Latest regulation | The regulation in effect for the most recent completed VGC events. Resolved from the official schedule first (the run governing now — in a gap between runs, the one that most recently ended), then — when the schedule is unreachable, or now falls outside its coverage (before its first run, or past its last listed run, where the wiki has not caught up with the newest regulation) — auto-detected from event names (most frequent regulation token among the 10 most recent VGC events, tie-break: recency; the API's format field is ignored); always manually overridable. CLI and dashboard share this default so they never disagree about which regulation is current. |
| Regulation token | The `M-<letter>` code carried in an event name (e.g. `(M-D)`); spellings `M-D`, `M_D`, `M/D`, or `MD` (case-insensitive) all normalize to the canonical `M-<letter>` form. The unit both detection and regulation selection match on, since the API's format field is unreliable for recent events. |
| Regulation schedule | The official timetable of every regulation run: each run's active period (start and end datetime, UTC), as published on Bulbapedia's "Regulation Sets in Pokémon Champions" page and read through its MediaWiki API. The authoritative answer to "which regulation is current" — no hand maintenance when regulations switch — and the basis for classifying token-less events by date. An instant between two runs counts as the run that most recently ended — an event between M-C's end and M-D's start counts as M-C — as does an instant after the last run; only an instant before every run resolves to nothing. Where two runs share a boundary instant — one run's end equals the next run's start, as the Bulbapedia table writes it — the later run wins. The current-regulation default additionally defers to detection when now falls past the last listed run, since the schedule has not caught up with the newest regulation. When the schedule is unreachable, callers skip it: detection falls back to event-name tokens and pool selection skips token-less events. |
