from collections.abc import Generator

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import DATABASE_URL
from app.models import Base, Policy, RegulatoryDocument

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def initialize_database() -> None:
    Base.metadata.create_all(bind=engine)


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def save_document(session: Session, document: RegulatoryDocument) -> bool:
    existing = session.scalar(
        select(RegulatoryDocument).where(RegulatoryDocument.source_url == document.source_url)
    )
    if existing:
        return False
    session.add(document)
    session.commit()
    return True


def list_documents(session: Session, limit: int = 100) -> list[RegulatoryDocument]:
    return list(
        session.scalars(
            select(RegulatoryDocument)
            .order_by(RegulatoryDocument.discovered_at.desc())
            .limit(limit)
        )
    )


def list_policies(session: Session) -> list[Policy]:
    return list(session.scalars(select(Policy).order_by(Policy.title)))