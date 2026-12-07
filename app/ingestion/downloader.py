import hashlib
import logging
import re
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from app.config import MAX_DOCUMENT_BYTES, RAW_DIR, REQUEST_TIMEOUT_SECONDS, USER_AGENT

logger = logging.getLogger(__name__)

OFFICIAL_DOMAINS = ("rbi.org.in", "sebi.gov.in")


def _is_official_https_url(url: str) -> bool:
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in OFFICIAL_DOMAINS
    )


def _fetch(url: str) -> tuple[str, bytes, str]:
    with requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=REQUEST_TIMEOUT_SECONDS,
        stream=True,
    ) as response:
        response.raise_for_status()
        final_url = response.url
        if not _is_official_https_url(final_url):
            raise ValueError("Official regulatory download redirected to a non-official URL")
        chunks = []
        total = 0
        for block in response.iter_content(chunk_size=64 * 1024):
            if not block:
                continue
            total += len(block)
            if total > MAX_DOCUMENT_BYTES:
                raise ValueError(
                    f"Document exceeds configured limit ({MAX_DOCUMENT_BYTES} bytes)"
                )
            chunks.append(block)
        return response.headers.get("content-type", "").lower(), b"".join(chunks), final_url


def _pdf_attachments(html: bytes, page_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    attachments = []
    seen = set()

    for element in soup.find_all(["a", "iframe", "embed", "object"]):
        for attribute in ("href", "src", "data"):
            value = element.get(attribute)
            if not value:
                continue
            resolved = urljoin(page_url, unquote(value))
            parsed = urlparse(resolved)
            candidates = [resolved]
            for values in parse_qs(parsed.query).values():
                candidates.extend(values)

            for candidate in candidates:
                candidate = unquote(candidate).strip()
                parsed_candidate = urlparse(candidate)
                if (
                    parsed_candidate.path.lower().endswith(".pdf")
                    and _is_official_https_url(candidate)
                    and candidate not in seen
                ):
                    seen.add(candidate)
                    attachments.append(candidate)

    return attachments


def download_document(url: str, document_id: str):
    if not _is_official_https_url(url):
        raise ValueError("Regulatory downloads must use an official RBI/SEBI HTTPS URL")

    content_type, content, final_url = _fetch(url)
    suffix = ".pdf" if "pdf" in content_type or urlparse(final_url).path.lower().endswith(".pdf") else ".html"
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", document_id)[:48]
    target = RAW_DIR / f"{safe_id}-{hashlib.sha256(url.encode()).hexdigest()[:10]}{suffix}"
    target.write_bytes(content)

    if suffix == ".html":
        for attachment_url in _pdf_attachments(content, final_url):
            attachment_type, attachment, final_attachment_url = _fetch(attachment_url)
            if not (
                "pdf" in attachment_type
                or attachment.startswith(b"%PDF-")
                or urlparse(final_attachment_url).path.lower().endswith(".pdf")
            ):
                logger.warning("Ignoring non-PDF attachment linked from %s", final_url)
                continue
            attachment_name = (
                f"{safe_id}-{hashlib.sha256(final_attachment_url.encode()).hexdigest()[:10]}.pdf"
            )
            attachment_path = RAW_DIR / attachment_name
            attachment_path.write_bytes(attachment)
            logger.info("Downloaded official PDF attachment %s (%d bytes)", attachment_name, len(attachment))
            return attachment_path

    logger.info("Downloaded %s (%d bytes)", target.name, len(content))
    return target