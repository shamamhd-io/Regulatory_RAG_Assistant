from app.config import EMBEDDING_BACKEND, RERANKER_MODEL

MIN_CROSS_ENCODER_SCORE = 0.05
MIN_FALLBACK_LEXICAL_SCORE = 0.25
MIN_FALLBACK_MATCHED_TERMS = 2


class Reranker:
    def __init__(self, model_name: str = RERANKER_MODEL):
        self.model_name = model_name
        self._model = None

    def rerank(self, query: str, results: list[dict], top_k: int = 3) -> list[dict]:
        if not results:
            return []

        candidates = results[:6]

        if EMBEDDING_BACKEND != "bge":
            return self._fallback(candidates, top_k)

        try:
            from sentence_transformers import CrossEncoder
        except ImportError:
            return self._fallback(candidates, top_k)

        if self._model is None:
            self._model = CrossEncoder(self.model_name)

        scores = self._model.predict(
            [(query, item["chunk"].text) for item in candidates]
        )

        reranked = [
            {**item, "rerank_score": float(score)}
            for item, score in zip(candidates, scores, strict=True)
        ]

        return sorted(
            (
                item for item in reranked
                if item["rerank_score"] >= MIN_CROSS_ENCODER_SCORE
            ),
            key=lambda result: result["rerank_score"],
            reverse=True,
        )[:top_k]

    @staticmethod
    def _fallback(results: list[dict], top_k: int) -> list[dict]:
        relevant = [
            item for item in results
            if item.get("lexical_score", 0.0) >= MIN_FALLBACK_LEXICAL_SCORE
            and item.get("lexical_match_count", 0) >= MIN_FALLBACK_MATCHED_TERMS
        ]
        return sorted(relevant, key=lambda result: result["score"], reverse=True)[:top_k]
