# ADR 0002: One 768-dimension embedding column

**Status:** accepted, Phase 0

**Decision.** `policy_chunks.embedding` is `vector(768)`, the size of `nomic-embed-text`.
OpenAI embeddings are requested with `dimensions=768`, so both providers fit the same
column and index. Switching embedding provider requires re-embedding the corpus,
which the ingestion command does in one pass.
