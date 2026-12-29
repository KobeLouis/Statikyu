# Statikyu

Statikyu analyzes team sheets published at Limitless VGC (Pokémon Champions) tournaments, computing species usage, teammate co-occurrence, and loadout detail statistics. This glossary defines the domain vocabulary shared by the CLI, the dashboard, and the docs.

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
The published list of Pokémon a participant brought to an event; the Limitless API calls it a "decklist". A user-built **Team** is its counterpart in the builder.
_Avoid_: decklist (outside API references), lineup, roster

## Team building

**Team**:
The user's own list of exactly six **Species**, with no duplicates, built in the team builder and bound to one **Regulation** at creation. A Team may be saved while incomplete — its file carries the placed **Species** (fewer than six) until built out. The user-side counterpart of a **Team sheet**. v1 Teams carry **Species** only — no **Loadout**.
_Avoid_: squad, roster, lineup, deck, comp

**Species**:
A Pokémon species identified by its lowercase ID string (e.g. `sneasler`) — the Limitless API's `id` field; its display name falls back to the ID when the API omits one. The unit every usage and teammate statistic counts, counted at most once per **Team sheet**. Form variants carry their own IDs (e.g. `ninetales-alola`, `arcanine-hisui`) and count as distinct **Species** from their base form.
_Avoid_: Pokémon (for the abstract species), mon

**Valid Pokémon**:
A **Team sheet** slot carrying a non-empty **Species** ID; a **Team sheet** with no **Valid Pokémon** is not **Usable**.
_Avoid_: valid slot, filled slot

**Usable sheet**:
A **Team sheet** with at least one **Valid Pokémon**; the denominator for usage, teammate, loadout, and set percentages.
_Avoid_: valid team

**Eligible entry**:
An **Entry** inside the **Top cut** — or every **Entry** when no **Top cut** applies — counted whether or not its **Team sheet** is **Usable**. Always at least as many as **Usable sheets**.
_Avoid_: counted entries

**Published sheets**:
The count of **Usable sheets** in the **Cohort**.
_Avoid_: teams, decks, published teams (former name)

**Empty slot**:
A slot on the **Team** not yet carrying a **Species**.
_Avoid_: open slot, free slot

**Candidate**:
A **Species** the builder considers for an **Empty slot**: one observed on at least one **Usable sheet** in the selected **Cohort** and not already on the **Team**.
_Avoid_: option, choice

**Suggestion**:
A ranked **Candidate** for an **Empty slot** — the builder's data-backed proposal to fill the slot. Carries the per-**Species** co-occurrence evidence behind its rank and states the **Cohort** it was computed from.
_Avoid_: recommendation, pick

**Co-occurrence score**:
The ranking value a **Candidate** holds across the **Team**'s placed **Species**: the mean teammate percentage the **Cohort** gives the **Candidate** across those placed **Species**, averaged over the ones with support (per-species union — each placed **Species** contributes its own co-occurrence data, not the combination as a whole). v1 does not score combinations of placed **Species**; joint ranking is a later tweak.
_Avoid_: suggestion score, rank score

## Slot details

**Loadout**:
The **Item**, **Ability**, **Nature**, and **Moves** reported on a **Valid Pokémon** — the per-slot detail a **Team sheet** carries beyond the **Species** itself.
_Avoid_: build (reserved for team construction), kit

**Item**:
The held item reported on a **Valid Pokémon** (the Limitless API's `item`, e.g. `Choice Scarf`).
_Avoid_: gear, equipment

**Mega Stone**:
An **Item** enabling Mega Evolution for a **Species**. Usable by the species the stone is named after and by that species' non-regional forms (`floette-eternal` holds `Floettite`, `tatsugiri-droopy` holds `Tatsugirinite`); regional variant **Species** have no stone. For every other **Species** the item does nothing, so spreads count it like any **Item**.
_Avoid_: mega rock, stone (alone)

**Mega form**:
A battle form a **Species** can Mega Evolve into, chosen at battle time by the held **Mega Stone** and never reported as a separate **Species** on the **Team sheet**. The plain stone enables the base Mega form; a stone with a form suffix (`Absolite Z`, `Raichunite X`) enables an alternate Mega form. A species introduced with several Mega forms has only alternates — Raichu's `Raichunite X` / `Raichunite Y`, with no base — while one that gained alternates later can have both (Absol: `Absolite` + `Absolite Z`). Sheet-side Mega-form statistics count reported **Items**, not slots.
_Avoid_: mega evolution (the mechanic itself), mega species

**Ability**:
The Ability reported on a **Valid Pokémon** (the API's `ability`, e.g. `Snow Warning`).
_Avoid_: skill, passive

**Nature**:
The Nature reported on a **Valid Pokémon** (the API's `nature`, e.g. `Jolly`). Five of the 25 Natures — Hardy, Docile, Bashful, Quirky, Serious — change no stats and are statistically equivalent: spreads and sets group them into one Neutral slice, while displays still show the exact Nature as reported.
_Avoid_: personality

**Move**:
One of the moves reported on a **Valid Pokémon** (the API's `attacks`, e.g. `Wave Crash`).
_Avoid_: attack (the API's spelling), skill

## Analysis

**Usage**:
A **Species**' share of the **Cohort**: its count on **Usable sheets** divided by **Published sheets**.
_Avoid_: pick rate, meta share

**Pooled usage**:
**Usage** computed from individual sheets across events (**Species** counts divided by total **Usable sheets**), not an average of per-event percentages.
_Avoid_: average usage, mean usage

**Target species**:
The **Species** an analysis asks about — teammate, loadout, or set — given as a **Species** ID (e.g. `--teammates sneasler`). Its **Usable sheet** count is the denominator for teammate, loadout, and set percentages.
_Avoid_: focus Pokémon, main

**Loadout spread**:
The distribution of one **Loadout** attribute across a **Target species**' **Usable sheets**. **Item**, **Ability**, and **Nature** give each sheet exactly one slice, so their shares sum to 100%; a **Move** spread instead counts the sheets containing each move — four per sheet, counted like **Teammate** percentages — so its shares can sum past 100%. Sheets not reporting an attribute are excluded from that attribute's denominator, and every spread states its own sample size. Reported values count as-is: Statikyu does not judge whether an item, ability, nature, or move is legal for the species — a legality checker, if ever added, is where that enforcement lives, and entries are presumed legal since illegal ones would be disqualified at the event.
_Avoid_: EV spread (EVs are not captured), breakdown, distribution

**Set**:
A **Target species** paired with a **Loadout** — **Item**, **Ability**, **Nature**, and four **Moves** — as one analysis unit; the unit set popularity counts. Move order does not affect identity: reported order is not a reliable signal, matching neither in-game move order nor any agreed convention. Set popularity is a **Target species**' share of its **Usable sheets** running that set.
_Avoid_: build (reserved for team construction), comp, configuration

**Teammate**:
A **Species** appearing on the same **Usable sheet** as a **Target species**, excluding the **Target species** itself.
_Avoid_: partner, ally, comp

## Regulations

**Regulation**:
An event's format rules; events pooled together must share one **Regulation**.
_Avoid_: format, meta, set

**Regulation token**:
The `M-<letter>` code carried in an event name (e.g. `(M-D)`); spellings `M-D`, `M_D`, `M/D`, `M D`, or `MD` (case-insensitive) all normalize to the canonical `M-<letter>` form. The unit both detection and regulation selection match on.
_Avoid_: format tag, regulation label

**Regulation schedule**:
The official timetable of every **Regulation** run — each run's active period, start and end datetime in UTC — as published on Bulbapedia's "Regulation Sets in Pokémon Champions" page. The authoritative answer to which **Regulation** is in effect at a given moment, and the basis for classifying token-less events by date.
_Avoid_: rules table, regulation list

**Latest regulation**:
The **Regulation** in effect for the most recent completed VGC events — the shared default both the CLI and the dashboard select, so they never disagree. Always manually overridable: a manually chosen **Regulation** always wins. See `docs/adr/0003` for how it is resolved.
_Avoid_: current regulation (reserved for a user's own selection; this term names the auto-resolved default)

**Detection**:
The resolved **Latest regulation** a fallback source yielded, together with which source yielded it and the display evidence explaining the choice. The name-token vote is itself one source, also called detection.
_Avoid_: guess, auto-detect

**Event resolution**:
An event name mapped to its tournament ID within the selected **Regulation**'s events; resolves an `--events` selection for multi-event import.
_Avoid_: event lookup, name matching
