import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TextChunk:
    paragraph_number: str
    text: str


PARAGRAPH_MARKER = re.compile(
    r"(?im)^\s*((?:paragraph|para|clause|section)\s+[\w.-]+|"
    r"\d+(?:\.\d+){0,4}\.?)(?:[\s:.)-]+)"
)
PARAGRAPH_LABEL_MAX_LENGTH = 64


def _format_paragraph_numbers(numbers: list[str]) -> str:
    unique_numbers = list(dict.fromkeys(numbers))
    label = ", ".join(unique_numbers)
    if len(label) > PARAGRAPH_LABEL_MAX_LENGTH:
        label = f"{unique_numbers[0]}, ... {unique_numbers[-1]}"
    if len(label) > PARAGRAPH_LABEL_MAX_LENGTH:
        label = label[: PARAGRAPH_LABEL_MAX_LENGTH - 3] + "..."
    return label


def _split_oversized_paragraph(paragraph: str, max_chars: int) -> list[str]:
    parts = []
    while len(paragraph) > max_chars:
        sentence_boundary = paragraph.rfind(". ", 0, max_chars)
        if sentence_boundary >= max_chars // 2:
            split_at = sentence_boundary + 1
        else:
            split_at = paragraph.rfind(" ", 0, max_chars)
            if split_at < max_chars // 2:
                split_at = max_chars
        parts.append(paragraph[:split_at].strip())
        paragraph = paragraph[split_at:].strip()
    if paragraph:
        parts.append(paragraph)
    return parts


def chunk_text(text: str, max_chars: int = 1400, overlap_paragraphs: int = 1) -> list[TextChunk]:
    if max_chars < 1:
        raise ValueError("max_chars must be a positive integer")
    if overlap_paragraphs < 0:
        raise ValueError("overlap_paragraphs must not be negative")

    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    paragraphs = [paragraph for paragraph in paragraphs if paragraph]
    chunks: list[TextChunk] = []
    current: list[tuple[str, str]] = []
    current_size = 0
    inferred_number = 0

    def flush() -> None:
        if current:
            chunks.append(
                TextChunk(
                    paragraph_number=_format_paragraph_numbers(
                        [number for number, _ in current]
                    ),
                    text=" ".join(value for _, value in current),
                )
            )

    for paragraph in paragraphs:
        marker = PARAGRAPH_MARKER.match(paragraph)
        if marker:
            number = marker.group(1).rstrip(".")
        else:
            inferred_number += 1
            number = str(inferred_number)
        for part in _split_oversized_paragraph(paragraph, max_chars):
            if current and current_size + len(part) > max_chars:
                previous = current[-overlap_paragraphs:] if overlap_paragraphs else []
                flush()
                current = previous.copy()
                current_size = sum(len(value) for _, value in current)
            current.append((number, part))
            current_size += len(part)
    flush()
    return chunks