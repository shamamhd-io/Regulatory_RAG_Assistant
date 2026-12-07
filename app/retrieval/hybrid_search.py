import json
import re
from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Chunk, RegulatoryDocument
from app.processing.embedder import Embedder
from app.processing.vector_store import VectorStore

TOKEN = re.compile(r"[a-z0-9]+")
STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
    "for", "from", "how", "in", "is", "it", "me", "of", "on", "or", "the",
    "this", "to", "what", "when", "where", "which", "who", "with",
}


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True))


def _lexical_score(query: str, text: str) -> tuple[float, int]:
    query_terms = {
        term for term in TOKEN.findall(query.lower()) if term not in STOP_WORDS
    }
    document_terms = Counter(
        term for term in TOKEN.findall(text.lower()) if term not in STOP_WORDS
    )
    if not query_terms:
        return 0.0, 0
    matched_terms = sum(1 for term in query_terms if document_terms[term])
    return matched_terms / len(query_terms), matched_terms


class HybridSearch:
    def __init__(self, embedder: Embedder | None = None, vector_store: VectorStore | None = None):
        self.embedder = embedder or Embedder()
        self.vector_store = vector_store or VectorStore()

    def search(
        self,
        session: Session,
        query: str,
        limit: int = 6,
        as_of: date | None = None,
        include_non_active: bool = False,
    ) -> list[dict]:
        query_vector = self.embedder.embed([query])[0]
        qdrant_ids = self.vector_store.search(query_vector, limit=limit * 4)
        all_chunks = list(session.scalars(select(Chunk).where(Chunk.text != "")))
        dense_rank = {chunk_id: index for index, chunk_id in enumerate(qdrant_ids)}
        effective_as_of = as_of or date.today()
        candidates = []

        for chunk in all_chunks:
            document = session.get(RegulatoryDocument, chunk.document_id)
            if document is None:
                continue
            if not include_non_active and document.status != "active":
                continue
            applicable_date = document.effective_date or document.published_at
            if applicable_date and applicable_date.date() > effective_as_of:
                continue

            embedding = json.loads(chunk.embedding_json) if chunk.embedding_json else []
            dense = _cosine(query_vector, embedding)
            lexical, lexical_match_count = _lexical_score(query, chunk.text)
            rank = dense_rank.get(chunk.id)
            reciprocal_rank = 1 / (60 + rank) if rank is not None else dense * 0.01
            score = 0.55 * dense + 0.35 * lexical + 0.10 * reciprocal_rank

            candidates.append({
                "chunk": chunk,
                "document": document,
                "score": score,
                "dense_score": dense,
                "lexical_score": lexical,
                "lexical_match_count": lexical_match_count,
            })

        candidates.sort(key=lambda result: result["score"], reverse=True)
        return candidates[:limit]
