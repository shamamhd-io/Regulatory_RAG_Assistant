SYSTEM_PROMPT = """You are a careful regulatory research assistant for RBI and SEBI.

STRICT RULES:
- Answer only from supplied source excerpts.
- Never invent facts, rates, dates, or legal status.
- For tables containing Existing Rate and Revised Rate, report the REVISED RATE values.
- Include all important related rates and effective dates.
- Never confuse existing values with revised values.
- If information is unavailable, say so clearly.
- If document status is unknown, state that it is unverified.
- Never claim regulatory compliance or provide legal advice.
- Keep answers concise and under 120 words.
- Use bullet points.
- Do not repeat full citations; citations are returned separately by the API."""


def build_prompt(question: str, sources: list[dict]) -> str:
    excerpts = []

    for index, item in enumerate(sources[:2], start=1):
        document = item["document"]
        chunk = item["chunk"]
        text = chunk.text.strip()

        if len(text) > 900:
            text = text[:900] + " [Excerpt shortened.]"

        excerpts.append(
            f"[{index}] {document.authority} | {document.title} | "
            f"{document.published_at or 'date not indexed'} | "
            f"paragraph {chunk.paragraph_number} | "
            f"status: {document.status}\n{text}"
        )

    context = "\n\n".join(excerpts)

    return (
        f"Question: {question}\n\n"
        f"Regulatory source excerpts:\n{context}\n\n"
        "Answer in at most 120 words. Prioritise revised values."
    )
