import logging
import re

import requests

from app.config import OLLAMA_BASE_URL, OLLAMA_MODEL, REQUEST_TIMEOUT_SECONDS
from app.generation.prompts import SYSTEM_PROMPT, build_prompt

logger = logging.getLogger(__name__)


def extract_penal_interest_rates(sources: list[dict]) -> dict | None:
    """Extract existing and revised rates from the RBI source table."""

    for item in sources:
        document = item["document"]
        text = item["chunk"].text

        if document.authority != "RBI" or "penal interest" not in document.title.lower():
            continue

        match = re.search(
            r"Existing Rate\s+Revised Rate\s+"
            r"\(With immediate effect\)\s*"
            r"(?P<table>.*?)\s+Yours faithfully",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )

        if not match:
            logger.warning("Could not locate penal-interest rate table.")
            continue

        values = re.findall(
            r"Bank Rate plus [35]\.0 percentage points "
            r"\((\d+\.\d+) per cent\)",
            match.group("table"),
            flags=re.IGNORECASE,
        )

        if len(values) != 4:
            logger.warning("Unexpected penal-interest table values: %s", values)
            continue

        bank_rate = re.search(
            r"Bank Rate is revised upwards by \d+ basis points from "
            r"(?P<existing>\d+\.\d+) per cent to (?P<revised>\d+\.\d+) per cent",
            text,
            flags=re.IGNORECASE,
        )
        return {
            "existing": values[:2],
            "revised": values[2:],
            "bank_rate_existing": bank_rate.group("existing") if bank_rate else None,
            "bank_rate_revised": bank_rate.group("revised") if bank_rate else None,
            "publication_date": (
                document.published_at.date().strftime("%B %d, %Y").replace(" 0", " ")
                if document.published_at
                else None
            ),
        }

    return None


def _status_warning(sources: list[dict]) -> str:
    unverified = sorted(
        {
            item["document"].status
            for item in sources
            if item["document"].status != "active"
        }
    )
    if not unverified:
        return ""
    statuses = ", ".join(unverified)
    return (
        f"Status warning: retrieved source status is {statuses}; "
        "its current legal effect has not been verified. Check the official source.\n\n"
    )


class AnswerGenerator:
    def __init__(self, base_url: str = OLLAMA_BASE_URL, model: str = OLLAMA_MODEL):
        self.base_url = base_url.rstrip("/")
        self.model = model

    def generate(self, question: str, sources: list[dict]) -> tuple[str, str]:
        if not sources:
            return "Not found in the indexed active regulatory sources.", "no_sources"

        # Deterministic safeguard for the RBI penal-interest rate table.
        rates = extract_penal_interest_rates(sources)

        if rates and (
            "penal interest" in question.lower()
            or ("crr" in question.lower() and "slr" in question.lower())
        ):
            existing = rates["existing"]
            revised = rates["revised"]

            date_text = f" dated {rates['publication_date']}" if rates["publication_date"] else ""
            answer_lines = [
                f"According to the RBI circular{date_text}, the revised penal-interest rates "
                "on CRR and SLR shortfalls are:",
                f"- Bank Rate + 3 percentage points: {revised[0]}% "
                f"(existing: {existing[0]}%).",
                f"- Bank Rate + 5 percentage points: {revised[1]}% "
                f"(existing: {existing[1]}%).",
                "The circular states these revised rates take effect immediately.",
            ]
            if rates["bank_rate_existing"] and rates["bank_rate_revised"]:
                answer_lines.append(
                    "The circular also states that the Bank Rate changed from "
                    f"{rates['bank_rate_existing']}% to {rates['bank_rate_revised']}%."
                )
            return _status_warning(sources) + "\n".join(answer_lines), "verified_extractive"

        prompt = build_prompt(question, sources)

        try:
            response = requests.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    "options": {
                        "temperature": 0.1,
                        "num_predict": 80,
                    },
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            answer = response.json()["message"]["content"].strip()

            if not answer:
                raise ValueError("Ollama returned an empty answer")

            return _status_warning(sources) + answer, "ollama"

        except (requests.RequestException, KeyError, ValueError) as exc:
            logger.warning(
                "Ollama unavailable; returning source-grounded excerpts: %s", exc
            )
            excerpts = "\n\n".join(
                f"{item['chunk'].text} [{item['document'].authority} | "
                f"{item['document'].title} | paragraph "
                f"{item['chunk'].paragraph_number}]"
                for item in sources[:3]
            )
            return (
                _status_warning(sources)
                + f"Local extractive response (Ollama unavailable):\n\n{excerpts}",
                "extractive",
            )
