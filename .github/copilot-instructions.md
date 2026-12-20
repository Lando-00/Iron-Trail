# IronTrail development

Read [AGENTS.md](../AGENTS.md) and [CONTEXT.md](../CONTEXT.md) on the target branch.
Check `git status -sb`, `git worktree list`, and `git branch -avv` before editing.
GitHub defaults to `main`, but the beta uses `feature/azure-hosting`.
For Coach issue #3, use the existing `feature/coach-data-harness` checkout.
Check the [branch handoff](../docs/agents/branch-handoff.md) against live refs.
Never replace a local tip with its remote just because their names match.

## Run locally

Use Python 3.12 in a virtual environment. For a fresh environment, run
`python -m pip install -e ".[dev]"` on the original `main` line.
On the beta and Coach branches, use `python -m pip install -e ".[dev,local]"`.
Check `pyproject.toml` for the extras on your branch.

Run `python -m streamlit run streamlit_app.py`. Use the synthetic CSV in
`data/sample/` and the mock provider for development. Keep private exports,
generated notes, credentials, and beta captures out of commits and prompts.

Run `python -m pytest -q` from the checkout root. The older `CONTRIBUTING.md`
on `main` predates the tests. Run `python -m ruff check` on changed Python
files and compare findings with the base. For hosting changes, follow
[Azure operations](../docs/agents/azure-operations.md) on the beta branch.
Do not deploy as part of local validation.

## Trace a change

- Start with `streamlit_app.py` or the matching page in `pages/`.
  `iron_trail/sidebar.py` selects data. `ingest.load_and_clean` produces one
  row per set. Keep calculations in `analytics.py` and `metrics.py`, not in prompts.
- Use `iron_trail/ui.py` and `theme.py` for shared presentation.
  Keep Vault writes explicit in `vault_notes.py`.
- Distinguish Coach review in `iron_trail/coach/summary.py` from chat in
  `iron_trail/coach/chat.py`. On the Coach branch, read both `docs/adr/`
  decisions before changing `answer_chat_turn` or `coach/queries/`.
  Chat can request structured sets, never workout titles, descriptions, or notes.
- On the Health branch of development, start at `iron_trail/health/ingest.py`
  and run `python -m pytest -q tests/health`. Do not assume the beta has this package.

## Use Keel for substantial work

1. Read the GitHub issue, its parent, and comments. Check `keel_workstream`
   `list` first. Use `resume` for an existing slug, or `open` with the
   verified base for new work. Use `explore` and record findings for research.
2. Run `keel_advise_skills`. Use `how` for runtime flow, `why` for history,
   and `grill-docs` for unsettled requirements. Keep domain terms in
   `CONTEXT.md` rather than starting a second glossary. Record consequential
   trade-offs in `docs/adr/`. Use `architect` for shared interfaces and
   `pstack:tdd` for regressions.
3. Before parallel work, set the strategy, file ownership, dependencies, and
   exit checks. Launch only after `claim` returns `acquired: true`. Use
   `keel_worktree` for isolated sibling checkouts. Do not duplicate an active one.
4. Record evidence against the tested commit. Reconcile and audit before
   reporting completion. A closed issue does not prove a push or merge.
   Without Keel, record the same base, scope, and checks in the handoff.
