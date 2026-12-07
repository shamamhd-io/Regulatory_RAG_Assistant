
from datetime import date, datetime
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.alerts.policy_matcher import ensure_policies, match_policies
from app.generation.answer import AnswerGenerator, extract_penal_interest_rates
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.downloader import download_document
from app.ingestion.parser import parse_document
from app.ingestion.rss_poller import poll_feeds
from app.models import Base, Chunk, Policy, RegulatoryDocument
from app.processing.embedder import Embedder
from app.processing.chunker import chunk_text
from app.processing.status_tracker import set_document_status
from app.retrieval.hybrid_search import HybridSearch
from app.retrieval.reranker import Reranker


class NoopVectorStore:
    def __init__(self):
        self.deleted = []

    def upsert(self, chunk_id, vector, payload):
        return None

    def search(self, vector, limit=20):
        return []

    def delete(self, chunk_ids):
        self.deleted.extend(chunk_ids)


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def test_hybrid_search_filters_by_lifecycle_and_date():
    session = _session()
    embedder = Embedder("hash")
    text = "Customer due diligence requires identity verification and ongoing monitoring."
    vector = embedder.embed([text])[0]

    active = RegulatoryDocument(
        id="active-1",
        authority="RBI",
        title="Active Direction",
        source_url="https://example.test/active",
        status="active",
        effective_date=datetime(2025, 1, 1),
    )

    repealed = RegulatoryDocument(
        id="repealed-1",
        authority="RBI",
        title="Old Circular",
        source_url="https://example.test/old",
        status="repealed",
    )

    future = RegulatoryDocument(
        id="future-1",
        authority="SEBI",
        title="Future Direction",
        source_url="https://example.test/future",
        status="active",
        effective_date=datetime(2099, 1, 1),
    )
    published_only = RegulatoryDocument(
        id="published-1",
        authority="RBI",
        title="Published Direction",
        source_url="https://example.test/published",
        status="active",
        published_at=datetime(2025, 1, 1),
    )

    session.add_all([active, repealed, future, published_only])
    session.flush()

    session.add_all([
        Chunk(
            id="c1",
            document_id=active.id,
            paragraph_number="4.2",
            text=text,
            embedding_json=json.dumps(vector),
        ),
        Chunk(
            id="c2",
            document_id=repealed.id,
            paragraph_number="2",
            text=text,
            embedding_json=json.dumps(vector),
        ),
        Chunk(
            id="c3",
            document_id=future.id,
            paragraph_number="1",
            text=text,
            embedding_json=json.dumps(vector),
        ),
        Chunk(
            id="c4",
            document_id=published_only.id,
            paragraph_number="1",
            text=text,
            embedding_json=json.dumps(vector),
        ),
    ])

    session.commit()
    search = HybridSearch(embedder, NoopVectorStore())

    results = search.search(
        session,
        "customer due diligence identity",
        as_of=date(2025, 2, 1),
    )

    assert {item["document"].id for item in results} == {"active-1", "published-1"}

    assert [
        item["document"].id
        for item in search.search(session, "customer due diligence identity")
    ] == ["active-1", "published-1"]

    assert search.search(
        session,
        "customer due diligence",
        as_of=date(2024, 1, 1),
    ) == []


def test_unknown_status_is_explained_for_extracted_rates():
    document = RegulatoryDocument(
        id="rbi-penal",
        authority="RBI",
        title="Penal Interest on shortfall in CRR and SLR requirements",
        source_url="https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=1",
        status="unknown",
        published_at=datetime(2026, 12, 4),
    )
    text = (
        "Existing Rate Revised Rate (With immediate effect) "
        "Bank Rate plus 3.0 percentage points (8.75 per cent) "
        "Bank Rate plus 5.0 percentage points (10.75 per cent) "
        "Bank Rate plus 3.0 percentage points (9.25 per cent) "
        "Bank Rate plus 5.0 percentage points (11.25 per cent) "
        "Bank Rate is revised upwards by 50 basis points from 5.75 per cent "
        "to 6.25 per cent. Yours faithfully."
    )
    source = {
        "document": document,
        "chunk": type("ChunkStub", (), {"text": text})(),
    }

    extracted = extract_penal_interest_rates([source])
    answer, mode = AnswerGenerator().generate(
        "What is the revised penal interest on CRR and SLR shortfalls?",
        [source],
    )

    assert extracted is not None
    assert extracted["existing"] == ["8.75", "10.75"]
    assert extracted["revised"] == ["9.25", "11.25"]
    assert extracted["bank_rate_existing"] == "5.75"
    assert extracted["bank_rate_revised"] == "6.25"
    assert extracted["publication_date"] == "December 4, 2026"
    assert "Status warning: retrieved source status is unknown" in answer
    assert "9.25%" in answer and "11.25%" in answer
    assert mode == "verified_extractive"


def test_reindexing_local_file_replaces_stale_chunks_without_changing_status(tmp_path):
    session = _session()
    path = tmp_path / "circular.txt"
    vector_store = NoopVectorStore()
    pipeline = IngestionPipeline(
        embedder=Embedder("hash"),
        vector_store=vector_store,
    )
    path.write_text("1. Business continuity plans are tested annually.", encoding="utf-8")
    first = pipeline.index_local_file(session, str(path), "SEBI", "BCP Circular")
    stale_ids = {chunk.id for chunk in first.chunks}
    set_document_status(
        session,
        first.id,
        "active",
        "Reviewed against the official source",
        date.today(),
    )

    path.write_text("1. Disaster recovery plans are tested annually.", encoding="utf-8")
    second = pipeline.index_local_file(session, str(path), "SEBI", "BCP Circular")

    assert second.id == first.id
    assert second.status == "active"
    assert len(second.chunks) == 1
    assert {chunk.id for chunk in second.chunks}.isdisjoint(stale_ids)
    assert set(vector_store.deleted) == stale_ids


def test_lifecycle_status_change_is_audited():
    session = _session()

    document = RegulatoryDocument(
        id="doc-1",
        authority="SEBI",
        title="Example Circular",
        source_url="https://example.test/doc",
        status="unknown",
    )

    session.add(document)
    session.commit()

    updated = set_document_status(
        session,
        "doc-1",
        "active",
        "Verified against official source",
        date(2026, 1, 1),
    )

    assert updated.status == "active"
    assert updated.effective_date.date() == date(2026, 1, 1)


def test_no_sources_returns_not_found_without_guessing():
    answer, mode = AnswerGenerator().generate(
        "Question with no evidence",
        [],
    )

    assert "Not found" in answer
    assert mode == "no_sources"


def test_local_document_indexes_tracks_review_signals_and_retrieves_with_citation(
    tmp_path,
):
    session = _session()

    text_path = tmp_path / "circular.txt"

    text_path.write_text(
        "1. Customer due diligence requires identity verification and ongoing monitoring. "
        "This circular supersedes RBI/2025-26/123.",
        encoding="utf-8",
    )

    pipeline = IngestionPipeline(
        embedder=Embedder("hash"),
        vector_store=NoopVectorStore(),
    )

    document = pipeline.index_local_file(
        session,
        str(text_path),
        "RBI",
        "Customer Due Diligence Circular",
    )

    assert document.processing_status == "indexed"
    assert document.status == "unknown"
    assert "superseded" in document.relationship_note
    assert "RBI/2025-26/123" in document.relationship_note

    assert HybridSearch(
        Embedder("hash"),
        NoopVectorStore(),
    ).search(
        session,
        "identity verification customer due diligence",
    ) == []

    set_document_status(
        session,
        document.id,
        "active",
        "Verified against the official source",
        date.today(),
    )

    results = HybridSearch(
        Embedder("hash"),
        NoopVectorStore(),
    ).search(
        session,
        "identity verification customer due diligence",
    )

    answer, mode = AnswerGenerator(
        base_url="http://127.0.0.1:1"
    ).generate(
        "What is required for customer due diligence?",
        results,
    )

    assert results
    assert results[0]["document"].id == document.id
    assert results[0]["chunk"].paragraph_number == "1"
    assert mode == "extractive"
    assert "identity verification" in answer


def test_rss_poll_discovers_only_sebi_circulars_and_deduplicates(monkeypatch):
    session = _session()

    feeds = {
        "RBI": (
            "<rss><channel>"
            "<item><title>RBI notification</title>"
            "<link>https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=1</link>"
            "</channel></rss>"
        ),
        "SEBI": (
            "<rss><channel>"
            "<item><title>SEBI circular</title>"
            "<link>https://www.sebi.gov.in/legal/circulars/"
            "test-circular.html</link></item>"
            "<item><title>SEBI press release</title>"
            "<link>https://www.sebi.gov.in/media-and-notifications/"
            "press-releases/test.html</link></item>"
            "</channel></rss>"
        ),
    }

    class Response:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            return None

    monkeypatch.setattr(
        "app.ingestion.rss_poller.RSS_FEEDS",
        {
            authority: f"https://feeds.test/{authority.lower()}"
            for authority in feeds
        },
    )

    monkeypatch.setattr(
        "app.ingestion.rss_poller.requests.get",
        lambda url, **kwargs: Response(
            feeds["RBI" if url.endswith("/rbi") else "SEBI"]
        ),
    )

    discovered = poll_feeds(session)

    assert {
        (item.authority, item.title, item.status)
        for item in discovered
    } == {
        ("RBI", "RBI notification", "unknown"),
        ("SEBI", "SEBI circular", "unknown"),
    }

    assert poll_feeds(session) == []


def test_downloader_follows_official_sebi_pdf_iframe(monkeypatch, tmp_path):
    page_url = (
        "https://www.sebi.gov.in/legal/circulars/dec-2026/sample-circular.html"
    )
    pdf_url = "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/sample.pdf"
    page = f'<iframe src="{pdf_url}"></iframe>'.encode()
    pdf = b"%PDF-1.7\nsample"
    requested = []

    class Response:
        def __init__(self, url, content, content_type):
            self.url = url
            self.content = content
            self.headers = {"content-type": content_type}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield self.content

    responses = {
        page_url: Response(page_url, page, "text/html"),
        pdf_url: Response(pdf_url, pdf, "application/pdf"),
    }

    def fake_get(url, **kwargs):
        requested.append(url)
        return responses[url]

    monkeypatch.setattr("app.ingestion.downloader.RAW_DIR", tmp_path)
    monkeypatch.setattr("app.ingestion.downloader.requests.get", fake_get)

    path = download_document(page_url, "SEBI_test")

    assert path.suffix == ".pdf"
    assert path.read_bytes() == pdf
    assert requested == [page_url, pdf_url]


def test_downloader_rejects_non_official_host():
    with pytest.raises(ValueError, match="official RBI/SEBI"):
        download_document("https://example.test/circular.pdf", "not-official")


def test_parser_rejects_captcha_pages_instead_of_indexing_them(tmp_path):
    challenge = tmp_path / "challenge.html"
    challenge.write_text(
        "Please enable JavaScript. Your support ID is 123. "
        "Testing whether you are a human visitor. What code is in the image?",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="access challenge"):
        parse_document(challenge)


def test_chunker_splits_oversized_paragraphs_without_losing_text():
    text = " ".join(f"word{index}" for index in range(50))

    chunks = chunk_text(text, max_chars=40, overlap_paragraphs=0)

    assert len(chunks) > 1
    assert all(len(chunk.text) <= 40 for chunk in chunks)
    assert " ".join(chunk.text for chunk in chunks) == text


def test_chunker_keeps_paragraph_citation_within_database_limit():
    text = "\n\n".join(f"{index}. Requirement {index} applies." for index in range(1, 100))

    chunks = chunk_text(text, max_chars=1400)

    assert chunks
    assert all(len(chunk.paragraph_number) <= 64 for chunk in chunks)


def test_reranker_fallback_rejects_irrelevant_results(monkeypatch):
    from app.retrieval import reranker

    monkeypatch.setattr(reranker, "EMBEDDING_BACKEND", "hash")
    unrelated = {
        "score": 0.9,
        "lexical_score": 0.5,
        "lexical_match_count": 1,
        "chunk": type("ChunkStub", (), {"text": "Customer onboarding procedures."})(),
    }

    assert Reranker().rerank("penal interest on CRR and SLR", [unrelated]) == []


def test_policy_matching_flags_specific_continuity_impact_not_penal_interest():
    session = _session()
    ensure_policies(session)
    assert session.query(Policy).count() == 10

    continuity = RegulatoryDocument(
        id="sebi-bcp",
        authority="SEBI",
        title="Business Continuity Plan and Disaster Recovery",
        source_url="https://www.sebi.gov.in/legal/circulars/example.html",
        status="unknown",
    )
    continuity_text = (
        "Market Infrastructure Institutions must maintain tested business continuity "
        "and disaster recovery plans, alternate processing arrangements, and recovery "
        "objectives for critical services."
    )
    continuity_matches = match_policies(session, continuity_text, continuity)

    assert continuity_matches
    assert {item["department"] for item in continuity_matches} & {
        "Information Security",
        "Digital Banking",
    }
    assert all(item["review_required"] for item in continuity_matches)
    assert all(
        "not a finding of non-compliance" in item["suggested_action"]
        for item in continuity_matches
    )

    penal_interest = RegulatoryDocument(
        id="rbi-penal",
        authority="RBI",
        title="Penal Interest on CRR and SLR shortfalls",
        source_url="https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=2",
        status="unknown",
    )
    assert match_policies(
        session,
        "Penal interest on CRR and SLR shortfalls changes with the Bank Rate.",
        penal_interest,
    ) == []
