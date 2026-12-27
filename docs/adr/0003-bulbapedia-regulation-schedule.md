# 0003 — Bulbapedia regulation schedule as the current-regulation source

## Context

Issue #8 needed a default "latest regulation" that the CLI and dashboard
share, so they never disagree about which regulation is current. The
Limitless listing's `format` field is unreliable: organizers file most
recent VGC events under `format=CUSTOM`. Regulation tokens in event
names cover many events but not all — some names carry no token at all.
Determining "which regulation is current" then needed an external,
hand-maintenance-free source of truth, and classifying token-less events
needed each run's active period.

## Decision

Resolve the current regulation from Bulbapedia's "Regulation Sets in
Pokémon Champions" page, read through its MediaWiki API
(`action=parse&prop=wikitext`), as the first source
(`regulations.fetch_regulation_periods` / `regulations.latest_regulation`, source
`"schedule"`). The page's regulation table gives every run's start and
end datetime in UTC, so the schedule also classifies token-less events
by date (`regulations.period_for_date`), with boundary instants belonging to
the later run and gap instants counting as the run that most recently
ended. The schedule defers to name-token detection when it is
unreachable or when now falls outside its coverage (before its first
run, or past its last listed run, where the wiki has not caught up with
a newly launched regulation); detection, the newest stored event, and
the `M-D` default follow. The page title, API endpoint, and cell format
are pinned by offline fixtures
(`tests/fixtures/regulation_sets_wikitext.txt`) and `regulations.py`'s
`BULBAPEDIA_API` / `REGULATIONS_PAGE` constants.

## Status

Accepted — December 2026. Supersedes 0002 (regulation-resolution). The
schedule source and its fallback chain shipped in commit 7b11ece
(issue #8), implemented inline in `usage.py`, after the design review
that produced the addenda in `docs/implementation-plan.md`; the
`regulations.py` module this ADR names extracts that regulation domain
out of `usage.py`.

## Consequences

- The current regulation needs no hand maintenance when regulations
  switch, and token-less events are classified by date instead of
  skipped.
- The schedule is a third-party dependency with an unparsed wikitext
  table; if Bulbapedia moves or reshapes the page, `fetch_regulation_periods`
  raises `ValueError` and callers fall back to detection, so the failure
  degrades rather than breaks.
- A future reader wondering "why scrape a wiki?" now has the context:
  the listing API's format field is unreliable and no official machine-
  readable schedule exists.
- GLOSSARY.md records the terms (Regulation schedule, Regulation token,
  Latest regulation) that this decision introduced.
