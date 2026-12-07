from contextlib import asynccontextmanager
from datetime import date
import logging

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.alerts.policy_matcher import ensure_policies, match_policies
from app.database import (
    SessionLocal, get_session, initialize_database, list_documents, list_policies,
)
from app.generation.answer import AnswerGenerator
from app.ingestion.pipeline import IngestionPipeline
from app.models import RegulatoryDocument
from app.processing.status_tracker import set_document_status
from app.retrieval.hybrid_search import HybridSearch
from app.retrieval.reranker import Reranker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    with SessionLocal() as session:
        ensure_policies(session)
    yield


app = FastAPI(
    title="Regulatory RAG Assistant",
    description="RBI and SEBI regulatory research with lifecycle-aware citations.",
    version="1.0.0",
    lifespan=lifespan,
)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    as_of: date | None = None
    include_non_active: bool = False


class StatusRequest(BaseModel):
    status: str
    note: str = Field(min_length=5, max_length=2000)
    effective_date: date | None = None


def _serialize_document(document: RegulatoryDocument) -> dict:
    return {
        "id": document.id,
        "authority": document.authority,
        "title": document.title,
        "source_url": document.source_url,
        "published_at": document.published_at.isoformat() if document.published_at else None,
        "effective_date": (
            document.effective_date.isoformat() if document.effective_date else None
        ),
        "status": document.status,
        "document_type": document.document_type,
        "processing_status": document.processing_status,
        "relationship_note": document.relationship_note,
    }


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "regulatory-rag"}


@app.post("/ask")
def ask(request: AskRequest, session: Session = Depends(get_session)) -> dict:
    results = HybridSearch().search(
        session,
        request.question,
        as_of=request.as_of,
        include_non_active=request.include_non_active,
    )
    ranked = Reranker().rerank(request.question, results)
    answer, answer_mode = AnswerGenerator().generate(request.question, ranked)
    citations = [
        {
            "authority": item["document"].authority,
            "title": item["document"].title,
            "publication_date": item["document"].published_at.date().isoformat()
            if item["document"].published_at
            else None,
            "paragraph": item["chunk"].paragraph_number,
            "status": item["document"].status,
            "source_url": item["document"].source_url,
            "excerpt": item["chunk"].text,
            "score": round(item.get("rerank_score", item["score"]), 4),
        }
        for item in ranked
    ]
    return {"answer": answer, "answer_mode": answer_mode, "citations": citations}


@app.get("/documents")
def documents(session: Session = Depends(get_session)) -> list[dict]:
    return [_serialize_document(document) for document in list_documents(session)]


@app.post("/ingest/poll")
def poll(session: Session = Depends(get_session)) -> dict:
    try:
        return IngestionPipeline().poll_and_process(session)
    except Exception as exc:
        logger.exception("RSS ingestion failed")
        raise HTTPException(status_code=502, detail=f"RSS ingestion failed: {exc}") from exc


@app.patch("/documents/{document_id}/status")
def update_status(
    document_id: str, request: StatusRequest, session: Session = Depends(get_session)
) -> dict:
    try:
        document = set_document_status(
            session, document_id, request.status, request.note, request.effective_date
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _serialize_document(document)


@app.get("/policies")
def policies(session: Session = Depends(get_session)) -> list[dict]:
    ensure_policies(session)
    return [
        {"id": policy.id, "title": policy.title, "department": policy.department}
        for policy in list_policies(session)
    ]


@app.get("/documents/{document_id}/policy-impact")
def policy_impact(document_id: str, session: Session = Depends(get_session)) -> list[dict]:
    document = session.get(RegulatoryDocument, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if not document.local_path:
        raise HTTPException(status_code=409, detail="Document has not been downloaded and parsed")
    from app.ingestion.parser import parse_document

    ensure_policies(session)
    return match_policies(session, parse_document(document.local_path), document)