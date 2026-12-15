# ADR 0004: Read-only text-to-SQL over hashed views

**Status:** accepted, MVP

**Context.** Investigators ask questions of case history ("has this passport number
been used on another application?"). Letting a model write SQL against the production
schema risks data changes, PII exposure and expensive queries.

**Decision.** The model may only query three views that expose hashed identifiers and
no raw PII. Every query is parsed and validated (single SELECT, view allow-list, no
denied functions, forced LIMIT), and runs in a read-only transaction under the
`analytics_reader` role, which can read the views and nothing else, with a statement
timeout and an unconditional rollback. A failed validation falls back to reviewed SQL.

**Consequences.** Several independent layers would each have to fail before data
leaked or changed. The SQL eval measures both answer accuracy and the block rate for
attack queries in CI. Questions outside the views cannot be answered, by design.
