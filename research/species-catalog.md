# Species catalog: source, ID mapping, and cache shape

Research for wayfinder ticket [#15](https://github.com/KobeLouis/Statikyu/issues/15), probed 2026-12-27 against live APIs and primary sources. No repo code was changed. Placed at `research/species-catalog.md` on the throwaway branch `research/species-catalog`; the repo keeps no other research notes, so this starts the `research/` directory.

**Settled shape being fact-checked:** fetch once from PokéAPI → cache locally → validate team input against the cache, with a free-text fallback when offline or the cache is empty. Statikyu's Species IDs are the Limitless API's `id` field — lowercase, form variants carry their own IDs (`sneasler`, `ninetales-alola`, `arcanine-hisui`; GLOSSARY.md: Species).

## TL;DR

- **PokéAPI `/pokemon-species` (1,025 entries) covers base species only.** All Limitless form IDs 404 there; they live in `/pokemon` (1,351 entries), where regional/battle-form names mostly match Limitless exactly.
- **A mapping table (or normalization rules) is needed**: gender forms (`basculegion-f`, `indeedee-f` in Limitless vs `-female`/`-male` in PokéAPI), plain base IDs of the 37 species whose `/pokemon` entries are form-suffixed, and form families PokéAPI lacks entirely (Vivillon patterns, Furfrou trims, Florges flowers, Alcremie creams, Sinistcha Masterpiece). `/pokemon` also contains 363 Mega/Gmax/Totem entries that are **not** Limitless species IDs and must be filtered out.
- **Limitless offers no species-catalog endpoint.** `/games/{id}/decks` is deck-*categorization rules* (card-based schema, API-key-gated) — confirmed not a species list. Species IDs only appear inside `/standings` decklists.
- **Champions roster drift arrives in batches at regulation boundaries** (game versions 1.1.0/1.2.0/1.3.0 shipped June 17, Sept 9, Dec 2 2026); mid-regulation patches added no species. Champions-specific gaps: no Mythicals, no Legendaries before M-D, transfer-only forms (Floette-Eternal), gender-form IDs that Limitless splits but Champions doesn't.
- **Cache**: a standalone JSON file under the gitignored `data/` fits the fetch-once shape and repo precedent better than a table inside `data/statikyu.db`; refresh at regulation boundaries (dates already known from the Bulbapedia schedule `usage.py` consumes) or on unknown-ID fallback hits.

## 1. PokéAPI coverage vs Limitless-style Species IDs

Live probes of `https://pokeapi.co/api/v2/` on 2026-12-27 (no key required):

| Probe | Result |
| --- | --- |
| `GET /pokemon-species` | `count` = **1025** (base species only) |
| `GET /pokemon` | `count` = **1351** (includes form variants) |
| `/pokemon-species/sneasler` | 200 |
| `/pokemon-species/{ninetales-alola, arcanine-hisui, floette-eternal, deoxys-normal, giratina-altered, shaymin-sky, zygarde-10}` | **all 404** |
| `/pokemon/{ninetales-alola, arcanine-hisui, floette-eternal, deoxys-attack, giratina-altered, shaymin-sky, zygarde-10}` | **all 200** |
| `/pokemon/ninetales-alola` | 200, `id` 10104 — this API instance uses **`-alola`**, matching Limitless; `ninetales-alolan` 404s on both endpoints |

**Sampled Limitless IDs.** Four live VGC events were fetched via `GET https://play.limitlesstcg.com/api/tournaments/{id}/standings`:

- `6af8de97b2fccaf0272d2840` — Chaos League Sunday Slam #120 (README's default event, Reg M-C)
- `6b0ce0d0ada8eea1c94d5d7d` — "⛩️Chadweezy95 VGC Reg M-D|$300 USD Tournament!"
- `6b2021770b0fde77631dddf9` — VGC UU Regulation M-C "Florence Regional"
- `6b2fa84205a20e299439ae14` — Snow Fest Neko

Together they carry **115 unique species IDs**. Matched against PokéAPI:

- **104 IDs** are base species and match `/pokemon-species` names **exactly** (1:1).
- **9 form IDs** are absent from `/pokemon-species` but match `/pokemon` names **exactly**: `arcanine-hisui`, `floette-eternal`, `lycanroc-dusk`, `ninetales-alola`, `persian-alola`, `rotom-wash`, `tatsugiri-droopy`, `typhlosion-hisui`, `zoroark-hisui`.
- **2 IDs match neither list**: `basculegion-f`, `indeedee-f` (seen on real team sheets). PokéAPI models these gender variants as `basculegion-female`/`-male`, `indeedee-female`/`-male` (also `meowstic-*`, `frillish-male`, `jellicent-male`, `oinkologne-*`, `pyroar-male`, `nidoran-f/m`).

**A second, broader pass corroborates the breakdown.** Twelve more live VGC listings (M-D, M-C, CUSTOM) yielded 187 unique sheet IDs: 174 resolve 1:1 at `/pokemon` (base or form name), 10 are plain base IDs of the item-5 set in the mapping list below, and 3 are gender IDs (`basculegion-f`, `indeedee-f`, `meowstic-f`). No Limitless ID in either pass failed to resolve anywhere in PokéAPI.

**So form naming is *not* 1:1 overall — a mapping table (or normalization rules) is needed**, at minimum for:

1. **Gender forms**: Limitless `-f` ↔ PokéAPI `-female` (and `-m` ↔ `-male` where used).
2. **Missing form families** (verified against the full `/pokemon` name list): PokéAPI has only the base entry for **Vivillon** (no patterns), **Furfrou** (no trims), **Florges** (no flower forms), **Alcremie** (no cream forms), **Sinistcha** (no Masterpiece). Champions has all of these (mostly transfer-only, §3), so sheets can carry IDs PokéAPI can never validate → free-text fallback territory.
3. **Suffix mismatches**: PokéAPI `maushold-family-of-three`/`-four` vs the sampled Limitless plain `maushold` (Bulbapedia's in-game-ID hints use `ig=-Three`); PokéAPI `gourgeist-super` vs Bulbapedia's "Jumbo Variety" (`ig=-Jumbo`).
4. **Filtering**: `/pokemon` includes **363 form entries not in `/pokemon-species`**, among them Mega (`-mega`, `-mega-x`, `-mega-y`, `-mega-z`), Gmax (`-gmax`), and Totem (`-totem`) forms. Limitless never reports these as Species IDs — Mega Evolution is item-driven (GLOSSARY.md: Mega Stone / Mega form; Mega Stones like `Chesnaughtite` appear as `item` values on real sheets) and Gmax/Totem are not in Champions (ROADMAP.md notes Tera "is not in the game"). A naive `/pokemon` dump would poison the validation cache with IDs no sheet uses.
5. **Base IDs whose `/pokemon` entries are form-suffixed**: 37 species have no plain-name `/pokemon` entry at all (species names − `/pokemon` names; e.g. `aegislash`, `basculin`, `deoxys`, `giratina`, `lycanroc`, `maushold`, `mimikyu`, `meowstic`, `morpeko`, `palafin`, `pyroar`, `shaymin`, `squawkabilly`, `tatsugiri`, `toxtricity`, `zygarde`). The plain Limitless IDs observed on live sheets for these (`aegislash`, `basculegion`, `indeedee`, `maushold`, `meowstic`, `mimikyu`, `morpeko`, `palafin`, `pyroar`, `tatsugiri`) resolve only via `/pokemon-species/{name}` → `varieties`, mapping to the default variety: `aegislash-shield`, `basculegion-male`, `indeedee-male`, `maushold-family-of-four`, `meowstic-male`, `mimikyu-disguised`, `morpeko-full-belly`, `palafin-zero`, `pyroar-male`, `tatsugiri-curly` (each verified `is_default: true`).

**Implication for the settled shape:** the catalog source should be `/pokemon` (or `/pokemon-species` ∪ form lookups), not `/pokemon-species` alone, plus a small mapping/normalization layer for the cases above.

## 2. Limitless: no species-catalog endpoint

From the developer docs (docs.limitlesstcg.com/developer — Introduction, Tournaments, Games pages) and live probes:

- Documented endpoints: `GET /tournaments`, `GET /tournaments/{id}/details`, `GET /tournaments/{id}/standings`, `GET /tournaments/{id}/pairings`, `GET /games`, `GET /games/{id}/decks`, plus webhooks. **No species/pokédex endpoint exists.**
- `GET /games/{id}/decks`: the docs state outright it "contains deck categorization rules, not tournament data", and it is the **one endpoint requiring an API key** (live probe of `/games/VGC/decks` without a key → HTTP 400 `"Invalid Access Key"`). Its response schema is card-based — `cards[]` with `name`, `set` (TCG set code), `number` (set number), `count`, plus `priority`/`variants` — and the docs' example rule is the TCG deck `jolteon-vmax`. **Confirmed: TCG-style archetype-categorization rules, not a VGC species list.** (`GET /games` shows VGC with `metagame: true`, so VGC decklists do get auto-categorized, but by rules keyed on cards, not by enumerating species.)
- Species IDs enter the system only **inside `/standings` decklists** (`id` + display `name`, e.g. `"id": "ninetales-alola", "name": "Alolan Ninetales"`). A local catalog cannot be bootstrapped from Limitless itself; it must come from PokéAPI (or a mapping seed) and be kept current by observing new sheet IDs.

## 3. Champions roster drift

Primary sources: Bulbapedia's "Pokémon Champions" (Version history, Supported Pokémon), "Regulation Sets in Pokémon Champions", and "List of Pokémon in Pokémon Champions" (all fetched via the Bulbapedia MediaWiki API, the same source `usage.py` already consumes for the regulation schedule), plus champions.pokemon.com cited therein.

**Baseline facts:**

- Pokémon Champions released **April 8, 2026**; regulation sets run M-A → M-D so far: M-A Apr 8–Jun 17 (69 days), M-B Jun 17–Sep 9 (83), M-C Sep 9–Dec 2 (84), **M-D Dec 2, 2026 – Mar 3, 2027 (91 days, current)**.
- "Not all Pokémon available in Pokémon HOME are present in the game" (Bulbapedia, citing the Feb 27, 2025 press release); "More Pokémon are added **in batches alongside new regulations**" (Bulbapedia, citing the champions.pokemon.com gameplay page).
- Current roster ("Regular Roster M-D", valid until Mar 3, 2027): **231 species + 79 Mega Evolutions**. Pokémon outside the current roster are obtainable only via events or transfers.
- Version history: **1.0.2** (Apr 8, launch) → **1.1.0** (Jun 17: "Pokémon and held items added for Regulation Set M-B") → **1.2.0** (Sep 9: "Pokémon and held items have been added for Regulation Set M-C" + features) → **1.3.0** (Dec 2: "Pokémon and held items have been added for Regulation Set M-D"). Mid-regulation patches (1.0.3 Apr 22, 1.1.4 Jul 8, 1.1.5 Aug 5, 1.2.2 Oct 7) were **bug fixes/features only — no roster additions** in the 2026 pattern.

**What each batch added** (version tags on Bulbapedia's list page; species rows incl. regional forms):

- **M-B (1.1.0), 22 rows**: Annihilape, Barbaracle, Blaziken, Dragalge, Eelektross, Falinks, Gholdengo, Grimmsnarl, Houndstone, Malamar, Mawile, Metagross, Musharna, Overqwil, Pyroar, Qwilfish, Sceptile, Scolipede, Scrafty, Staraptor, Swampert, Vileplume + 16 Mega rows (incl. Mega Raichu X/Y).
- **M-C (1.2.0), 24 rows**: Arboliva, Baxcalibur, Cinderace, Farfetch'd, Gogoat, Golisopod, Grapploct, Indeedee, Inteleon, Mabosstiff, Mr. Mime, Pawmot, Perrserker, Persian (Kanto **and** Alolan), Pincurchin, Rillaboom, Salamence, Sirfetch'd, Squawkabilly, Swalot, Thievul, Toxtricity, Wigglytuff + 6 Mega rows (Absol Z, Baxcalibur, Garchomp Z, Golisopod, Lucario Z, Salamence) + Squawkabilly plumage and Toxtricity forms.
- **M-D (1.3.0), 24 rows**: the first Legendaries — Cobalion, Heatran, Latias, Latios, Regice, Regidrago, Regieleki, Regigigas, Regirock, Registeel, Terrakion, Virizion — plus Cryogonal, Dondozo, Flamigo, Flygon, Grafaiai, Greninja, Grumpig, Kecleon, Porygon-Z, Seviper, Tatsugiri, Zangoose; + 4 Mega rows (Heatran, Latias, Latios, Tatsugiri) + Greninja's Battle Bond form and Tatsugiri's three forms.

**What a fetch-once cache must expect over a regulation's life:**

- **New IDs arrive at regulation boundaries, not mid-regulation.** Within M-D's life (now → Mar 3, 2027) no further in-game additions are documented; the next batch lands with the following regulation's update. As of Dec 27, 2026 the Bulbapedia schedule lists no regulation set beyond M-D, so the next batch's contents are not yet documented.
- Batches mix **new species, new Megas, and new forms of existing species** (Tatsugiri forms, Greninja Battle Bond, Squawkabilly plumage, Toxtricity forms all arrived late), so a cache keyed on base species alone will miss form IDs.
- **Champions-specific gaps verified on the list page:**
  - **No Mythical Pokémon is present**; **no Legendary was playable before M-D**.
  - **Pikachu in a cap cannot be sent to Champions**; base Pikachu only ("Regular form only" on the list entry).
  - **Floette-Eternal is transfer-only** (from Legends: Z-A via HOME) — yet it *did* appear on the live Chaos League sheet above, so transfer-only IDs reach team sheets; **Mega Floette is event-only** and its Floettite "requires transferring the base Pokémon from HOME".
  - Most **Vivillon patterns** and all non-Natural **Furfrou trims** are transfer-only.
  - **Gender forms are one species in Champions but separate IDs in Limitless** (`indeedee-f`, `basculegion-f` observed on live sheets; Bulbapedia lists Male/Female as forms of Pyroar, Meowstic, Indeedee, Basculegion).
  - **Ursaluna and Zygarde** are the only Pokémon in Champions promotional material still absent from the game as of M-D (Zygarde forms exist in PokéAPI but must not be treated as valid sheet IDs).
  - M-B anomaly: Qwilfish was the only species whose regional-form line had just one form in the game at that time.

## 4. Cache placement and refresh strategy

Repo facts bearing on the decision:

- `data/` is **gitignored** (`.gitignore`); the store lives at `data/statikyu.db` (`usage.py`: `DEFAULT_DB_PATH`), created by `storage.py` + `schema.sql` (stdlib `sqlite3`).
- **ADR 0001** chose SQLite for the *event* store because of idempotent re-ingestion and pooled cross-event queries, and explicitly "deferred" local JSON snapshots — that rationale is about event data, not a reference catalog.
- The team-builder roadmap item (ROADMAP.md: "Build and save a team") specifies "six searchable slots, a roster for one regulation … and **local JSON save/load**" — JSON is the repo's stated precedent for builder-local persistence.
- The dashboard already caches network state in `@st.cache_data` behind `_load_shared_state` (docs/interview-star-statikyu.md §6), but that memory cache is per-process and cleared on import — the settled fetch-once shape needs **persistent** storage across runs.
- Scale: ~1,351 PokéAPI `/pokemon` entries, 231 + 79 Champions roster entries, 115 IDs observed across 4 events — a small, read-only, whole-table-loadable reference set. Tests are stdlib-only and offline (AGENTS.md); `json` and `sqlite3` are both stdlib.
- Refresh triggers are knowable in advance: regulation boundaries come from the Bulbapedia schedule page that tracked code (`usage.py`) already reads for regulation resolution; roster batches ship with the game updates at those boundaries.

**Options, on the facts:**

- **Standalone JSON file under `data/`** (e.g. `data/species_catalog.json`): same gitignored dir as the DB; matches the roadmap's JSON save/load precedent; human-diffable (useful for auditing mapping-table changes); zero coupling to `schema.sql`/`init_db` semantics; trivial full-table validation at this size.
- **SQLite table alongside `data/statikyu.db`**: consistent with ADR 0001's store choice and gives SQL queries (prefix search, type filters); but couples the catalog's lifecycle to the event store (schema changes, re-init semantics) and buys little — the builder's validation is a whole-table lookup, and ADR 0001's cross-event-query rationale doesn't apply.
- **In-memory only** (`@st.cache_data`): insufficient — does not survive process restarts, so the "fetch once" cache would refetch every run and couldn't back the offline free-text fallback.

**Recommendation** (inference, flagged as such): a standalone JSON file under `data/`, stamped with `fetched_at`, source, and the PokéAPI counts it was built from; refreshed at regulation boundaries (scheduled dates already available from the Bulbapedia schedule) or opportunistically when an unknown sheet ID trips the free-text fallback. Promote to SQLite only if the builder later needs SQL over the catalog.

## Sources

- Live API probes, 2026-12-27: `pokeapi.co/api/v2/pokemon-species`, `/pokemon`, `/pokemon-species/{name}`, `/pokemon/{name}`; `play.limitlesstcg.com/api/tournaments?limit=50`, `/api/tournaments/{id}/standings` (event IDs above), `/api/games`, `/api/games/VGC/decks` (HTTP 400 without key).
- docs.limitlesstcg.com/developer (Introduction, Tournaments, Games pages) — endpoint list, `/decks` description and schema, API-key policy.
- Bulbapedia (MediaWiki API): "Regulation Sets in Pokémon Champions" (schedule), "Pokémon Champions" (release, Features, Supported Pokémon, Version history), "List of Pokémon in Pokémon Champions" (roster, version tags, Forms/Mega/Other-forms sections, Trivia).
- champions.pokemon.com gameplay page and the Feb 27, 2025 press release, as cited by Bulbapedia.
- Repo: `GLOSSARY.md` (Species, Mega Stone, Mega form), `usage.py` (API roots, `DEFAULT_DB_PATH`, Bulbapedia schedule constants), `storage.py`, `schema.sql`, `docs/adr/0001-sqlite-snapshot-store.md`, `ROADMAP.md`, `.gitignore`, `docs/interview-star-statikyu.md`, `AGENTS.md`.