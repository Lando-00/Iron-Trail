# IronTrail branch handoff, 20 December 2026

Use `main` for new work. [PR #17](https://github.com/Lando-00/Iron-Trail/pull/17)
merged the beta and its four topic branches at `ec79190`. The Health
integration preserves `334c530` and the agent guidance at `0e3462a`.
Only the Coach line remains separate. Keep its linked checkout and unpublished
commits until issue #3 lands. Do not recreate the historical branches below.

## Before consolidation

This snapshot describes the code before the onboarding docs. GitHub had three
branches and no pull requests. Local Git had ten branches. Seven topic tips
already belonged to a larger branch, but none had reached `origin/main`.

| Branch | Local tip | GitHub tip | Purpose and disposition |
| --- | --- | --- | --- |
| `main` | `334c530` | `588eeb5` | GitHub default. Local Phase 3.1 adds Samsung Health ZIP ingestion and summaries. Preserve this commit. Health Sync and reconciliation are placeholders. |
| `feature/azure-hosting` | `80fe3ed` | `80fe3ed` | Former beta base. Adds invite-only hosting, metered Coach calls, storage, and UI changes. Merged in #17. |
| `feature/persistent-dataset` | `afb4076` | Local only | One saved CSV per hosted account. Merged into Azure at `e61ba1e`. |
| `feature/mobile-polish` | `389d87d` | Local only | Responsive charts, touch controls, and theme picker. Merged into Azure at `45ca241`. |
| `security/threat-review` | `183be49` | Local only | PDF handling, provider permissions, billing, and dependency pins. Merged into Azure at `8aa3c2d`. |
| `fix/theme-ui-polish` | `aefa6a1` | Local only | Palette-aware tables and widgets. Already in Azure by direct ancestry. |
| `feature/coach-data-harness` | `f2e36a5` | `9aed77d` | In progress. GitHub has the design only. Eight local commits implement #4 through #12. Keep the linked checkout. |
| `feature/coach-clinician-rule` | `594d7b7` | Local only | #4 isolates chat grounding. Merged into Coach at `0471bbd`. The review rule is separate. |
| `feature/coach-mock-scriptable` | `4533b34` | Local only | #5 scripts per-call mock replies. Merged into Coach at `0471bbd`. |
| `feature/coach-per-call-effort` | `77ff6de` | Local only | #6 selects reasoning effort per call. Merged into Coach at `0471bbd`. |

## Integration evidence

Azure was 74 commits ahead of `origin/main`. Local `main` had one independent
code commit. `git merge-tree --write-tree 334c530 80fe3ed` produced tree
`42adac113fa9f93edd8baa0de27916967163137d` without conflicts. Python 3.12
passed 301 tests on Azure and 353 on the combined tree. This checks local
compatibility, not cloud deployment or release approval. Do not replay the
four included topics.

## What the CLI sessions left

The August beta handoff at `bff7178` predates theme fixes, diagnostics #1,
retry changes #2, and the operations guide at `80fe3ed`. The old deployment
report is historical. It does not identify today's running revision.

The Coach design session separated chat from weekly and monthly reviews.
[Spec #3](https://github.com/Lando-00/Iron-Trail/issues/3) and ADRs 0001 and
0002 on the Coach branch explain why Pandas runs a fixed set of queries
instead of model-written SQL. The model chooses a query, then answers from
the results. The five queries cover history, PRs, sets, placement, and
related exercises by movement pattern.

The local Coach suite passed 393 tests at `f2e36a5`. The work is not complete.
Start with #13, one repair attempt for malformed batches. Check #14 against
the two-call path and the three-call repair path to preserve 15 questions
per day. Finish #15 with a free-text exclusion test across all queries and
update the deployment docs. Track #16 separately for the review prompt.

## Refresh the snapshot

Use these read-only checks before acting on the table:

```powershell
git ls-remote --symref origin HEAD 'refs/heads/*'
git branch -avv
git worktree list
git branch --merged origin/main
git branch --merged feature/coach-data-harness
git log --oneline origin/feature/coach-data-harness..feature/coach-data-harness
git rev-list --left-right --count main...origin/main
gh issue list --state all
gh pr list --state all
```
