
import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import POLICY_DIR
from app.models import Policy, RegulatoryDocument


TOKEN = re.compile(r"[a-z]+")
logger = logging.getLogger(__name__)

STOP_WORDS = {
    "about", "above", "after", "again", "also", "among", "and",
    "any", "are", "because", "been", "before", "being", "below",
    "between", "both", "but", "can", "could", "did", "does",
    "each", "either", "else", "for", "from", "further", "had",
    "has", "have", "having", "here", "how", "into", "its",
    "just", "may", "might", "more", "most", "must", "not",
    "only", "other", "our", "out", "over", "same", "should",
    "some", "such", "than", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "those", "through",
    "under", "until", "upon", "very", "was", "were", "what",
    "when", "where", "which", "while", "who", "will", "with",
    "would", "your", "shall", "section", "following", "provided",
    "amended", "amendment", "regulation", "regulations",
    "circular", "direction", "directions", "reserve", "bank",
    "banks", "india", "authority", "document", "documents",
    "effective", "date", "change", "changes", "new", "existing",
    "following", "policy", "policies", "subject", "requirement",
    "requirements", "provision", "provisions", "specified",
    "including", "respectively", "thereof", "hereby", "related",
}
IMPORTANT_ACRONYMS = {"aml", "api", "bcp", "crr", "dr", "kyc", "mii", "slr"}
MIN_OVERLAP_TERMS = 3
MIN_POLICY_COVERAGE = 0.04


def _is_eligible(token: str) -> bool:
    return (
        (len(token) > 3 or token in IMPORTANT_ACRONYMS)
        and token not in STOP_WORDS
    )


def _tokens(text: str) -> set[str]:
    return {token for token in TOKEN.findall(text.lower()) if _is_eligible(token)}


def _phrases(text: str) -> set[str]:
    words = TOKEN.findall(text.lower())
    return {
        f"{left} {right}"
        for left, right in zip(words, words[1:])
        if _is_eligible(left) and _is_eligible(right)
    }


def ensure_policies(session: Session) -> int:
    added = 0

    for path in sorted(POLICY_DIR.glob("*.md")):
        policy_id = path.stem

        if session.get(Policy, policy_id):
            continue

        session.add(
            Policy(
                id=policy_id,
                title=path.stem.replace("_", " ").title(),
                path=str(path),
                department=_department(path.stem),
            )
        )
        added += 1

    if added:
        session.commit()

    return added


def _department(stem: str) -> str:
    mapping = {
        "kyc": "Customer Compliance",
        "aml": "Financial Crime Compliance",
        "onboarding": "Operations",
        "credit": "Credit Risk",
        "fraud": "Fraud Risk",
        "data": "Data Protection",
        "cybersecurity": "Information Security",
        "digital": "Digital Banking",
        "loan": "Collections",
        "audit": "Internal Audit",
    }

    return next(
        (
            department
            for prefix, department in mapping.items()
            if stem.startswith(prefix)
        ),
        "Compliance",
    )


def match_policies(
    session: Session,
    regulatory_text: str,
    document: RegulatoryDocument,
    limit: int = 5,
) -> list[dict]:

    regulatory_terms = _tokens(regulatory_text)

    if not regulatory_terms:
        return []
    regulatory_phrases = _phrases(regulatory_text)

    matches = []

    policies = session.scalars(select(Policy)).all()

    for policy in policies:
        try:
            with open(policy.path, encoding="utf-8") as policy_file:
                policy_text = policy_file.read()
        except OSError:
            logger.warning("Cannot read internal policy file %s", policy.path, exc_info=True)
            continue

        policy_terms = _tokens(policy_text)
        policy_phrases = _phrases(policy_text)

        if not policy_terms or not policy_phrases:
            continue

        overlap = regulatory_terms & policy_terms
        phrase_overlap = regulatory_phrases & policy_phrases

        if len(overlap) < MIN_OVERLAP_TERMS or not phrase_overlap:
            continue

        score = len(overlap) / len(policy_terms)
        if score < MIN_POLICY_COVERAGE:
            continue

        matches.append(
            {
                "policy_id": policy.id,
                "policy": policy.title,
                "department": policy.department,
                "score": round(score, 4),
                "matched_terms": sorted(overlap | phrase_overlap)[:12],
                "review_required": True,
                "suggested_action": (
                    "Compliance should review potentially affected "
                    "sections. This is not a finding of non-compliance."
                ),
                "document_id": document.id,
            }
        )

    return sorted(
        matches,
        key=lambda item: item["score"],
        reverse=True,
    )[:limit]
