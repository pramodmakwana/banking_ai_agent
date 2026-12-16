# ADR 0003: Five specialist agents under a deterministic supervisor

**Status:** accepted, MVP

**Context.** One agent doing extraction, investigation, retrieval, drafting and
self-checking is hard to evaluate: a wrong decision could come from a misread
document, a missing policy passage or a bad assessment. Banks also need to know which
component made which claim.

**Decision.** Split the work into five agents (Document Intelligence, Policy & RAG,
Investigation & Analytics, Action & Integration, Evaluator & Critic). A LangGraph
supervisor with fixed edges passes one shared, typed state between them. Agents do not
call each other or choose the next agent; the only conditional edge is the critic
sending the case back to assessment, bounded by a retry limit.

**Consequences.** The flow is predictable, checkpointed and replayable from any node,
and every eval metric maps to one agent, so failures can be blamed precisely. We give
up open-ended agent collaboration, which is the right trade for a regulated workflow.
Each agent can run on a different model by setting its stage in the config.
