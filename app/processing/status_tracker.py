import re
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models import LifecycleEvent, RegulatoryDocument

_RELATION_TERMS = {
    "repealed": ("repeals", "hereby repealed", "stands repealed", "is repealed"),
    "amended": ("amends", "amended", "modifies", "substituted"),
    "superseded": ("supersedes", "superseded by", "replaced by"),
}


def detect_lifecycle_language(text: str) -> list[str]:
    lowered = text.lower()
    return [
        status for status, phrases in _RELATION_TERMS.items()
        if any(phrase in lowered for phrase in phrases)
    ]


def set_document_status(
    session: Session,
    document_id: str,
    status: str,
    note: str,
    effective_date: date | datetime | None = None,
) -> RegulatoryDocument:
    allowed = {"active", "amended", "repealed", "superseded", "unknown"}
    if status not in allowed:
        raise ValueError(f"status must be one of {', '.join(sorted(allowed))}")
    document = session.get(RegulatoryDocument, document_id)
    if document is None:
        raise LookupError(f"Document not found: {document_id}")
    previous = document.status
    document.status = status
    if effective_date:
        document.effective_date = (
            datetime.combine(effective_date, datetime.min.time(), tzinfo=document.discovered_at.tzinfo)
            if isinstance(effective_date, date) and not isinstance(effective_date, datetime)
            else effective_date
        )
    session.add(
        LifecycleEvent(
            document_id=document_id,
            previous_status=previous,
            new_status=status,
            note=note,
            effective_date=document.effective_date,
        )
    )
    session.commit()
    session.refresh(document)
    return document


def candidate_references(text: str) -> list[str]:
    pattern = re.compile(r"\b(?:RBI|SEBI)[/-][A-Z0-9./-]{4,}\b", re.IGNORECASE)
    return list(dict.fromkeys(match.group(0) for match in pattern.finditer(text)))