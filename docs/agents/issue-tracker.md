# Issue tracker

Issues for this repo live in **GitHub Issues** for `KobeLouis/Statikyu`.

- Use the `gh` CLI from inside this repo directory: `gh issue create`, `gh issue list`, `gh issue view`, `gh issue close`, `gh label create`/`list`.
- Remote: `https://github.com/KobeLouis/Statikyu.git` (branch `main`).

## PRs as a request surface

Flag: **off**. External pull requests are not admitted into the triage queue by default. To enable this, flip the flag to on in this file.

## Workflow notes

- `to-tickets`, `to-spec`, and `triage` read and write GitHub Issues via `gh`.
- When creating issues, include a clear title, description, and any needed labels from `docs/agents/triage-labels.md`.
- `gh issue view` rejects `--comments` combined with `--json`; for comments as JSON use `gh api repos/KobeLouis/Statikyu/issues/<n>/comments --jq ...`. `--jq` already unwraps the output — don't re-parse it with `json.loads`.
