# Coach chat may see set-level structured data, but never free text

Answering questions about rep schemes and session placement requires per-set
detail, which is finer-grained than the "deterministic aggregates only" rule the
beta was launched on. We widened the boundary for **Coach chat** to **structured
data** — exercise name, weight, reps, set type, set order, dates — and
simultaneously made the exclusion of **free text** explicit: workout titles and
descriptions and exercise notes never reach the model.

This ADR governs Coach chat. Coach review already includes workout titles in the
session list it sends, and bringing it under the same rule is not part of this
work.

## Considered options

Sending everything deterministic, notes included, was considered and rejected.
Notes are where injury and pain text lives, the beta already has a second
member, and the EU-data-zone reasoning behind the hosted deployment was built
around health data specifically. Widening that far would also require amending a
published beta commitment. An explicit user-facing opt-in for notes was the
middle option; it was deferred rather than rejected, because it adds a consent
and storage surface for a capability nobody has asked for yet.

## Consequences

`prompts.py` instructed the model to "suggest 'check in with a clinician' if
pain signals show up in the user's session notes" while notes were never in the
context — a rule that had been dead text since it was written. That instruction
sits in the shared rules block used by **Coach review**, not in the chat prompt,
which only ever inherited the do-not-invent-numbers line from it. Removing it is
therefore a Coach review change and is tracked separately; this ADR records that
it should not be quietly enabled by putting notes into any context.

Free text remains untrusted input wherever it is handled, independently of
whether it reaches the model. Exercise names and workout titles are
user-controlled and are already treated as data rather than instructions; that
does not change.
