# Coach chat can compose queries over the full loaded history

Accepted for #19. This expands the five-query scope of #3 without changing
[ADR-0001](0001-typed-query-surface-for-coach-chat.md) or the chat privacy
boundary in [ADR-0002](0002-what-coach-chat-may-see.md).

## Decision

The five focused queries remain available. A sixth, `workouts`, lets the
model choose validated arguments rather than write code or SQL. Adding a
separate query for each comparison would duplicate filtering and ranking.
Sending the entire export would expose private text and make input costs
grow with every set.

Pandas numbers sessions across the current frame before applying any filters.
The date, start time when present, and workout ID distinguish sessions. Only
the local ordinal and dates reach the model. The selection prompt asks the
model to reuse session numbers and filters from the conversation. The answer
prompt asks it to cite those numbers. Without an unambiguous reference the
coach should ask for clarification. The page discards history on a frame
change. There is no shared query cache or stored copy of the dataset.

The plan intersects inclusive dates, exercise names, primary muscle,
movement pattern, session and set scope. Working sets are the default.
The model can request total counts, reps, volume, peak load or estimated
1RM, or individual sets. It can group by up to two dimensions and compare
disjoint windows with separate plans in one batch. Volume and estimated
1RM retain the dashboard definitions. Missing periods are not zeroes.

## Consequences

All matching rows contribute before ranking and limiting. A `workouts`
result reports set and session counts, the number of result rows before
limiting and whether evidence was truncated. The default is 12 rows and
the maximum is 24 per lookup. To fit the combined estimated input budget,
chat drops older conversation pairs first, then shortens ranked evidence.
If the catalogue and question cannot fit, no call runs. If even minimal
results cannot fit, the answer receives an explicit omission error.

Up to six lookups run in one round. Only a malformed batch gets one
low-effort repair under #13. Invalid arguments, ambiguous exercises and
empty matches go to the answer without another selection. All calls use
the original provider, timeout and per-call accounting. This does not
change hosted allowances, deployment settings or Coach review.
