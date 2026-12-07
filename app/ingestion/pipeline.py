import logging
import uuid
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.alerts.policy_matcher import ensure_policies, match_policies
from app.ingestion.downloader import download_document
from app.ingestion.parser import parse_document
from app.ingestion.rss_poller import poll_feeds
from app.models import Chunk, RegulatoryDocument
from app.processing.chunker import chunk_text
from app.processing.embedder import Embedder
from app.processing.status_tracker import candidate_references, detect_lifecycle_language
from app.processing.vector_store import VectorStore

logger = logging.getLogger(__name__)


class IngestionPipeline:
    def __init__(self, embedder: Embedder | None = None, vector_store: VectorStore | None = None):
        self.embedder = embedder or Embedder()
        self.vector_store = vector_store or VectorStore()

    def process_document(
        self,
        session: Session,
        document: RegulatoryDocument,
        source_path: str | Path | None = None,
    ) -> int:
        indexed_chunk_ids = set()
        database_committed = False
        try:
            if source_path is not None:
                path = Path(source_path)
            elif document.local_path and document.source_url.startswith("file://"):
                path = Path(document.local_path)
            else:
                path = download_document(document.source_url, document.id)
            text = parse_document(path)
            if len(text) < 40:
                raise ValueError("Downloaded document contains too little extractable text")
            document.local_path = str(path)
            document.processing_status = "parsed"
            candidates = detect_lifecycle_language(text)
            references = candidate_references(text)
            review_notes = []
            if candidates:
                review_notes.append("Lifecycle language detected: " + ", ".join(candidates))
            if references:
                review_notes.append("Potential regulatory references: " + ", ".join(references))
            if review_notes:
                document.relationship_note = (
                    "; ".join(review_notes) + "; requires authoritative human confirmation."
                )
            text_chunks = chunk_text(text)
            vectors = self.embedder.embed([chunk.text for chunk in text_chunks])
            ensure_policies(session)
            existing_chunk_ids = set(
                session.scalars(
                    select(Chunk.id).where(Chunk.document_id == document.id)
                )
            )
            for item, vector in zip(text_chunks, vectors, strict=True):
                chunk_id = str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"{document.id}:{item.paragraph_number}:{item.text}",
                    )
                )
                indexed_chunk_ids.add(chunk_id)
                session.merge(
                    Chunk(
                        id=chunk_id,
                        document_id=document.id,
                        paragraph_number=item.paragraph_number,
                        text=item.text,
                        embedding_json=VectorStore.serialize(vector),
                    )
                )
                self.vector_store.upsert(
                    chunk_id,
                    vector,
                    {
                        "document_id": document.id,
                        "authority": document.authority,
                        "title": document.title,
                        "status": document.status,
                    },
                )
            stale_chunk_ids = existing_chunk_ids - indexed_chunk_ids
            if stale_chunk_ids:
                session.execute(
                    delete(Chunk).where(Chunk.id.in_(stale_chunk_ids))
                )
            document.processing_status = "indexed"
            session.add(document)
            session.commit()
            database_committed = True
            if stale_chunk_ids:
                try:
                    self.vector_store.delete(sorted(stale_chunk_ids))
                except Exception:
                    logger.exception(
                        "Could not remove %d stale Qdrant vectors for document %s",
                        len(stale_chunk_ids),
                        document.id,
                    )
            policy_matches = match_policies(session, text, document)
            logger.info(
                "Processed %s into %d chunks; %d potential policy impacts",
                document.id, len(text_chunks), len(policy_matches),
            )
            return len(text_chunks)
        except Exception:
            session.rollback()
            if not database_committed and indexed_chunk_ids:
                try:
                    self.vector_store.delete(sorted(indexed_chunk_ids))
                except Exception:
                    logger.exception(
                        "Could not remove vectors from failed document indexing for %s",
                        document.id,
                    )
            document.processing_status = "error"
            session.add(document)
            session.commit()
            logger.exception("Could not process document %s", document.id)
            raise

    def poll_and_process(self, session: Session) -> dict:
        documents = poll_feeds(session)
        processed = 0
        failures = []
        for document in documents:
            try:
                self.process_document(session, document)
                processed += 1
            except Exception as exc:
                failures.append({"document_id": document.id, "error": str(exc)})
        return {"discovered": len(documents), "processed": processed, "failures": failures}

    def index_local_file(
        self, session: Session, path: str, authority: str, title: str, status: str = "unknown"
    ) -> RegulatoryDocument:
        file_path = Path(path).resolve()
        identifier = f"{authority}_{uuid.uuid5(uuid.NAMESPACE_URL, str(file_path))}"
        source_url = f"file://{file_path}"
        document = session.get(RegulatoryDocument, identifier)
        if document is None:
            document = RegulatoryDocument(
                id=identifier,
                authority=authority,
                title=title,
                source_url=source_url,
                local_path=str(file_path),
                status=status,
                processing_status="discovered",
            )
            session.add(document)
        else:
            if document.source_url != source_url:
                raise ValueError(f"Local document identifier collision: {identifier}")
            document.title = title
            document.local_path = str(file_path)
            document.processing_status = "discovered"
        session.commit()
        self.process_document(session, document)
        session.refresh(document)
        return document