# Coding standards

Judgement rules for this repo, consulted during review (the `code-review`
skill's Standards axis). They cover what tooling cannot: cross-file
consistency, shape, and coherence.

**Precedence.** Automated tooling wins over this document: `.editorconfig`,
and the test suite (`python -m unittest discover -s tests`), which CI runs
on every push and pull request. The tracked pre-commit hook
(`scripts/git-hooks/`) adds file-hygiene checks and runs the suite, but
only once enabled per clone with `git config core.hooksPath
scripts/git-hooks` (see README). A rule below applies only where no tool
enforces the concern. The review skill's smell baseline likewise yields to
every rule here.

## Sources of truth (pointers, not copies)

- Domain vocabulary and its forms: `GLOSSARY.md`
- Domain-doc workflow (glossary, ADR placement): `docs/agents/domain.md`
- ADR format and lifecycle: `docs/adr/README.md`
- Verification command and workspace hygiene: `AGENTS.md`
- Project layout: README "Project layout and tests"

## Judgement rules

1. **Match the surrounding style.** Follow the file or module you are
   editing over any external convention; consistency within the codebase
   beats a "more correct" pattern applied unevenly.
2. **Domain shapes are named types.** A recurring domain shape gets a
   `NamedTuple` in the module that owns it (precedents: `RegulationPeriod`,
   `Detection`). Consumers read fields by attribute, never by string index.
3. **New domain terms land in the same change.** When a change introduces
   domain vocabulary, add the `GLOSSARY.md` entry (Term / Definition /
   Avoid) in the same commit (`docs/agents/domain.md`).
4. **One home per fact; update every enumeration.** Where a fact is spelled
   out in more than one place — the regulation-token spellings live in
   `GLOSSARY.md`, README, and `regulations.py`'s comment — a change updates
   every site in the same commit, or collapses the extras to a pointer.
5. **Catch the base, not the family.** `except` clauses name the narrowest
   exception carrying intent, and never list a subclass beside its base
   (`URLError` is an `OSError`).
6. **Rules earn their place.** Add a rule here only when review surfaces the
   same judgement call twice; anything mechanical belongs in a test, a lint,
   or a hook, not prose.
