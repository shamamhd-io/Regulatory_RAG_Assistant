import hashlib
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urldefrag, urlparse

import feedparser
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import RSS_FEEDS, REQUEST_TIMEOUT_SECONDS, USER_AGENT
from app.models import RegulatoryDocument

logger = logging.getLogger(__name__)



def _published(entry: dict) -> datetime | None:
    raw = entry.get("published") or entry.get("updated")

    if not raw:
        return None

    raw = raw.strip()

    # First try the standard email/RSS date format.
    try:
        value = parsedate_to_datetime(raw)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value
    except (TypeError, ValueError, OverflowError):
        pass

    # Fallback for SEBI format: 03 Dec, 2026 +0530
    try:
        return datetime.strptime(raw, "%d %b, %Y %z")
    except (TypeError, ValueError, OverflowError):
        return None



def _is_circular(authority: str, entry: dict) -> bool:
    """Conservatively identify regulatory circulars."""

    link = entry.get("link", "").strip()
    parsed_url = urlparse(link)
    hostname = (parsed_url.hostname or "").lower()
    path = parsed_url.path.lower()

    if parsed_url.scheme != "https":
        return False

    if authority == "RBI":
        return hostname == "rbi.org.in" or hostname.endswith(".rbi.org.in")

    return (
        (hostname == "sebi.gov.in" or hostname.endswith(".sebi.gov.in"))
        and path.startswith("/legal/circulars/")
    )



def poll_feeds(session: Session) -> list[RegulatoryDocument]:
    discovered: list[RegulatoryDocument] = []
    for authority, feed_url in RSS_FEEDS.items():
        try:
            response = requests.get(
                feed_url,
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            if feed.bozo and not feed.entries:
                raise ValueError(f"Could not parse feed: {feed.bozo_exception}")
            authority_discovered = 0
            for entry in feed.entries:
                link = urldefrag(entry.get("link", "").strip())[0]
                title = (entry.get("title") or "").strip()
                if not link or not title or not _is_circular(authority, entry):
                    continue
                exists = session.scalar(
                    select(RegulatoryDocument.id).where(RegulatoryDocument.source_url == link)
                )
                if exists:
                    continue
                stable_source = entry.get("id") or link
                document_id = f"{authority}_{hashlib.sha256(stable_source.encode()).hexdigest()[:20]}"
                lowered = title.lower()
                doc_type = "master_direction" if "master direction" in lowered else "circular"
                document = RegulatoryDocument(
                    id=document_id,
                    authority=authority,
                    title=title,
                    source_url=link,
                    summary=entry.get("summary", ""),
                    published_at=_published(entry),
                    discovered_at=datetime.now(timezone.utc),
                    document_type=doc_type,
                    status="unknown",
                )
                session.add(document)
                authority_discovered += 1
                discovered.append(document)
            session.commit()
            logger.info("%s: discovered %d regulatory items", authority, authority_discovered)
        except (requests.RequestException, ValueError):
            session.rollback()
            logger.exception("Failed to poll %s feed (%s)", authority, feed_url)
    return discovered