# Statikyu

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues for `KobeLouis/Statikyu` via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five canonical triage labels: needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: `GLOSSARY.md` and `docs/adr/` live at the repo root. See `docs/agents/domain.md`.

### Verification

Tests are stdlib-only and offline: `python -m unittest discover -s tests`. See README "Project layout and tests".
