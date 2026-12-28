# Statikyu

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues for `KobeLouis/Statikyu` via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five canonical triage labels: needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: `GLOSSARY.md` and `docs/adr/` live at the repo root. See `docs/agents/domain.md`.

### Verification

Tests are stdlib-only and offline: `python -m unittest discover -s tests`. See README "Project layout and tests". Run them with the system `python` directly — not `uv run` (it generates an untracked `uv.lock`); `pytest` is installed but the suite does not use it. If a tool or package is missing, suggest or ask before installing it.

### Workspace hygiene

- Never commit untracked files you did not create in the current session without asking first.
- Put scratch and temp files in `.scratch/` (gitignored) instead of `/tmp`, which may not exist or be writable. Delete them when you are done; only one agent runs at a time, so the directory is safe to clear.
- Keep `editor` `new_text` under ~5,000 characters; create large files in parts and read a file before editing it.
- For multi-line Python in bash, use a heredoc (`python3 - <<'EOF'`); never nest quotes inside a `python3 -c "..."` string — an unterminated quote can hang the shell for minutes.
