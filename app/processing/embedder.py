import hashlib
import math
import re
from collections import Counter

from app.config import EMBEDDING_BACKEND, EMBEDDING_MODEL

TOKEN = re.compile(r"[a-z0-9]+")


class Embedder:
    def __init__(self, backend: str | None = None, model_name: str | None = None):
        self.backend = (backend or EMBEDDING_BACKEND).lower()
        self.model_name = model_name or EMBEDDING_MODEL
        self._model = None
        if self.backend not in {"hash", "bge"}:
            raise ValueError("EMBEDDING_BACKEND must be 'hash' or 'bge'")

    @property
    def dimension(self) -> int:
        return 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.backend == "bge":
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError("BGE embeddings require sentence-transformers") from exc
            if self._model is None:
                self._model = SentenceTransformer(self.model_name)
            embeddings = self._model.encode(
                texts, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False
            )
            return embeddings.tolist()
        return [self._hash_embedding(text) for text in texts]

    @staticmethod
    def _hash_embedding(text: str, dimensions: int = 384) -> list[float]:
        values = [0.0] * dimensions
        counts = Counter(TOKEN.findall(text.lower()))
        for token, count in counts.items():
            index = int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big") % dimensions
            values[index] += 1.0 + math.log(count)
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]