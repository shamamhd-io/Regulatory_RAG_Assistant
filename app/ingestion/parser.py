import re
from pathlib import Path

from bs4 import BeautifulSoup

_ACCESS_CHALLENGE_MARKERS = (
    "support id:",
    "testing whether you are a human visitor",
    "what code is in the image?",
)


def parse_document(path: str | Path) -> str:
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        try:
            import pymupdf
        except ImportError as exc:
            raise RuntimeError("PDF parsing requires PyMuPDF; install requirements.txt") from exc
        with pymupdf.open(path) as pdf:
            text = "\n\n".join(page.get_text("text") for page in pdf)
    elif path.suffix.lower() in {".html", ".htm"}:
        soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser")
        for element in soup(["script", "style", "nav", "footer", "header"]):
            element.decompose()
        text = soup.get_text("\n\n", strip=True)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    if sum(marker in text.lower() for marker in _ACCESS_CHALLENGE_MARKERS) >= 2:
        raise ValueError("Source returned an access challenge instead of document text")
    return text