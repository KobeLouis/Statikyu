# Glossary

Domain terms for the Statikyu project. Add terms here as the domain evolves.

| Term | Definition |
| --- | --- |
| Event | A completed Limitless tournament, identified by its tournament ID. |
| Team sheet | The published list of Pokémon a participant brought to an event; the Limitless API calls it a "decklist". |
| Usable sheet | A team sheet with at least one valid Pokémon entry; the denominator for usage and teammate percentages. |
| Published teams | The count of usable team sheets in a cohort. |
| Top cut | A filter including only entries with reported placings 1 through N. |
| Teammate | A species appearing on the same usable team sheet as a target species. |
| Regulation | An event's format rules; events pooled together must share one regulation. |
| Pooled usage | Usage computed from individual sheets across events (species counts divided by total usable sheets), not an average of per-event percentages. |
| Event resolution | An event name mapped to its tournament ID via the M-D tournament listing (GET /tournaments?game=VGC&format=M-D); resolves the selection for multi-event import. |
