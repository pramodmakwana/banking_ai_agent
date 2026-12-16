from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, Stage
from app.llm.client import LLMClient
from app.llm.providers.fake import FakeProvider
from app.rag.chunker import parse_policy
from app.rag.ingest import DEFAULT_CORPUS, ingest_corpus
from app.rag.search import PolicySearch, SearchConfig, rrf

KYC = DEFAULT_CORPUS / "KYC-001-customer-identification.md"


def test_chunker_keeps_section_numbers_and_heading_path() -> None:
    meta, chunks = parse_policy(KYC)
    assert meta.policy_id == "KYC-001" and meta.version == "3.1"
    by_cite = {c.citation: c for c in chunks}
    chunk = by_cite["KYC-001#3.2"]
    assert chunk.chunk_id == "KYC-001@v3.1#3.2"
    assert chunk.heading_path.endswith(
        "3 Identity verification > 3.2 Name matching between sources"
    )
    assert "diacritics" in chunk.text


def test_every_policy_parses_with_unique_citations() -> None:
    for path in Path(DEFAULT_CORPUS).glob("*.md"):
        _, chunks = parse_policy(path)
        cites = [c.citation for c in chunks]
        assert len(cites) == len(set(cites)), path.name


def test_rrf_rewards_agreement() -> None:
    import uuid

    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    scores = rrf([[a, b, c], [b, a]])
    assert scores[a] == scores[b] > scores[c]


@pytest.fixture
def db(database_url: str):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM policy_chunks; DELETE FROM policy_documents"))
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def llm(settings: Settings) -> LLMClient:
    fake = FakeProvider(name="ollama")
    return LLMClient(
        settings, providers={"ollama": fake}, stage_targets={s: ("ollama", "m") for s in Stage}
    )


@pytest.mark.db
def test_ingest_is_idempotent(db: Session, llm: LLMClient) -> None:
    first = ingest_corpus(db, llm)
    assert first["documents"] == 10 and first["chunks"] > 50
    second = ingest_corpus(db, llm)
    assert second == {"documents": 0, "unchanged": 10, "chunks": 0}


@pytest.mark.db
def test_hybrid_search_finds_the_right_section(db: Session, llm: LLMClient) -> None:
    ingest_corpus(db, llm)
    result = PolicySearch(db, llm).search(
        "how old can a proof of address document be in days", SearchConfig(k=5, min_similarity=0.2)
    )
    assert result.found
    assert "DOC-002#2.1" in [p.citation for p in result.passages]
    top = result.passages[0]
    assert top.lexical_rank is not None and top.vector_rank is not None


@pytest.mark.db
def test_irrelevant_query_is_not_found(db: Session, llm: LLMClient) -> None:
    """RAG-5: nothing relevant means found=False, not a confident answer."""
    ingest_corpus(db, llm)
    result = PolicySearch(db, llm).search("zebra pancake volcano", SearchConfig(min_similarity=0.3))
    assert not result.found


@pytest.mark.db
def test_retrieval_eval_runs(db: Session, llm: LLMClient) -> None:
    from evals.retrieval import compare

    ingest_corpus(db, llm)
    results = compare(db, llm)
    assert set(results) == {"lexical", "vector", "hybrid"}
    # Lexical search alone already finds most sections on this corpus.
    assert results["hybrid"]["recall_at_5"] >= 0.6


@pytest.mark.db
def test_search_uses_the_policy_version_in_force(
    db: Session, llm: LLMClient, tmp_path: Path
) -> None:
    """A later version of DOC-002 changes the proof-of-address age limit. Cases are judged
    by the version in force on their application date (RAG-6)."""
    from datetime import date

    src = DEFAULT_CORPUS / "DOC-002-document-validity.md"
    old = src.read_text()
    new = (
        old.replace('version: "', 'version: "9.', 1)
        .replace("effective_date: ", "effective_date: 2027-06-01\n# was: ", 1)
        .replace("90 days", "60 days")
    )
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / src.name).write_text(old)
    (corpus / "DOC-002-v9.md").write_text(new)
    stats = ingest_corpus(db, llm, corpus)
    assert stats["documents"] == 2

    search = PolicySearch(db, llm)
    query = "maximum age of proof of address days"
    before = search.search(query, SearchConfig(use_vector=False, as_of=date(2026, 11, 20)))
    after = search.search(query, SearchConfig(use_vector=False, as_of=date(2027, 7, 1)))
    assert before.passages and after.passages
    assert all("@v9." not in p.chunk_id for p in before.passages)
    assert all("@v9." in p.chunk_id for p in after.passages)
    assert "90 days" in before.passages[0].text and "60 days" in after.passages[0].text
