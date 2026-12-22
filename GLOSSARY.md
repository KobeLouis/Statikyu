# Statikyu

Statikyu analyzes team sheets published at Limitless VGC (Pokémon Champions) tournaments, computing species usage and teammate co-occurrence. This glossary defines the domain vocabulary shared by the CLI, the dashboard, and the docs.

## Events and standings

**Event**:
A completed Limitless tournament, identified by its tournament ID.
_Avoid_: tournament, match

**Entry**:
One row of an event's standings: one participant's **Placing** and the **Team sheet** they published.
_Avoid_: player, participant record

**Placing**:
The rank a participant reported at an event, 1 being the winner; some **Entries** report none.
_Avoid_: rank, finish, position

**Top cut**:
A filter including only **Entries** with reported **Placings** 1 through N.
_Avoid_: cut, bubble

**Cohort**:
The **Entries** an analysis covers: every **Entry** of the selected event(s), narrowed by the **Top cut**.
_Avoid_: sample, dataset, field

## Team sheets

**Team sheet**:
The published list of Pokémon a participant brought to an event; the Limitless API calls it a "decklist".
_Avoid_: decklist (outside API references), lineup, roster

**Species**:
A Pokémon species identified by its lowercase ID string (e.g. `sneasler`) — the Limitless API's `id` field; its display name falls back to the ID when the API omits one. The unit every usage and teammate statistic counts, counted at most once per **Team sheet**.
_Avoid_: Pokémon (for the abstract species), mon

**Valid Pokémon**:
A **Team sheet** slot carrying a non-empty **Species** ID; a **Team sheet** with no **Valid Pokémon** is not **Usable**.
_Avoid_: valid slot, filled slot

**Usable sheet**:
A **Team sheet** with at least one **Valid Pokémon**; the denominator for usage and teammate percentages.
_Avoid_: valid team

**Eligible entry**:
An **Entry** inside the **Top cut** — or every **Entry** when no **Top cut** applies — counted whether or not its **Team sheet** is **Usable**. Always at least as many as **Usable sheets**.
_Avoid_: counted entries

**Published teams**:
The count of **Usable sheets** in the **Cohort**.
_Avoid_: teams, decks

## Analysis

**Usage**:
A **Species**' share of the **Cohort**: its count on **Usable sheets** divided by **Published teams**.
_Avoid_: pick rate, meta share

**Pooled usage**:
**Usage** computed from individual sheets across events (**Species** counts divided by total **Usable sheets**), not an average of per-event percentages.
_Avoid_: average usage, mean usage

**Target species**:
The **Species** a teammate analysis asks about, given as a **Species** ID (e.g. `--teammates sneasler`). Its **Usable sheet** count is the teammate-percentage denominator.
_Avoid_: focus Pokémon, main

**Teammate**:
A **Species** appearing on the same **Usable sheet** as a **Target species**, excluding the **Target species** itself.
_Avoid_: partner, ally, comp

## Regulations

**Regulation**:
An event's format rules; events pooled together must share one **Regulation**.
_Avoid_: format, meta, set

**Regulation token**:
The `M-<letter>` code carried in an event name (e.g. `(M-D)`); spellings `M-D`, `M_D`, `M/D`, or `MD` (case-insensitive) all normalize to the canonical `M-<letter>` form. The unit both detection and regulation selection match on.
_Avoid_: format tag, regulation label

**Regulation schedule**:
The official timetable of every **Regulation** run — each run's active period, start and end datetime in UTC — as published on Bulbapedia's "Regulation Sets in Pokémon Champions" page. The authoritative answer to which **Regulation** is in effect at a given moment, and the basis for classifying token-less events by date.
_Avoid_: rules table, regulation list

**Latest regulation**:
The **Regulation** in effect for the most recent completed VGC events — the shared default both the CLI and the dashboard select, so they never disagree. Always manually overridable: a manually chosen **Regulation** always wins. See `docs/adr/0002` for how it is resolved.
_Avoid_: current regulation (reserved for a user's own selection; this term names the auto-resolved default)

**Event resolution**:
An event name mapped to its tournament ID within the selected **Regulation**'s events; resolves an `--events` selection for multi-event import.
_Avoid_: event lookup, name matching
