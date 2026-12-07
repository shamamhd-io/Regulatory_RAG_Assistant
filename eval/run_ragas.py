import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

from app.config import OLLAMA_BASE_URL, OLLAMA_MODEL, RAGAS_EMBEDDING_MODEL

logger = logging.getLogger(__name__)
API_BASE_URL = os.getenv("RAGAS_API_BASE_URL", "http://localhost:8000").rstrip("/")
API_TIMEOUT_SECONDS = 600
TOKEN = re.compile(r"[a-z0-9]+")
STOP_WORDS = {
    "about", "after", "also", "and", "are", "because", "been", "being",
    "but", "can", "could", "does", "for", "from", "have", "into", "its",
    "must", "not", "our", "shall", "should", "that", "the", "their",
    "them", "there", "these", "this", "those", "through", "under", "was",
    "were", "what", "when", "where", "which", "who", "with", "would",
}


def _terms(text: str) -> set[str]:
    return {
        term
        for term in TOKEN.findall(text.lower())
        if len(term) > 3 and term not in STOP_WORDS
    }


def _finite_number(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _collect_cases(questions: list[dict]) -> list[dict]:
    cases = []
    for item in questions:
        question = item["question"]
        response = requests.post(
            f"{API_BASE_URL}/ask",
            json={
                "question": question,
                "include_non_active": True,
            },
            timeout=API_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        answer = response.json()
        citations = answer.get("citations", [])
        contexts = [
            (
                f"Authority: {citation['authority']}; title: {citation['title']}; "
                f"publication date: {citation.get('publication_date') or 'unknown'}; "
                f"status: {citation['status']}; source: {citation['source_url']}\n"
                f"{citation['excerpt']}"
            )
            for citation in citations
        ]
        cases.append(
            {
                "user_input": question,
                "response": answer["answer"],
                "retrieved_contexts": contexts,
                "reference": item["reference"],
                "expected_no_evidence": item.get("expected_no_evidence", False),
                "answer_mode": answer.get("answer_mode"),
                "citations": citations,
            }
        )
    return cases


def _fallback_metrics(cases: list[dict]) -> dict:
    if not cases:
        return {
            "retrieval_coverage": 0.0,
            "supported_answer_term_ratio": 0.0,
            "no_evidence_abstention_rate": 0.0,
            "unknown_status_warning_rate": 0.0,
        }

    retrieval_hits = 0
    grounded_ratios = []
    no_evidence_cases = []
    unknown_citations = []

    for case in cases:
        contexts = case["retrieved_contexts"]
        citations = case["citations"]
        answer_terms = _terms(case["response"])
        context_terms = _terms(" ".join(contexts))
        if citations:
            retrieval_hits += 1
            grounded_ratios.append(
                len(answer_terms & context_terms) / len(answer_terms)
                if answer_terms
                else 0.0
            )
        else:
            abstained = "not found" in case["response"].lower()
            grounded_ratios.append(1.0 if abstained else 0.0)
        if case["expected_no_evidence"]:
            no_evidence_cases.append(
                not citations and "not found" in case["response"].lower()
            )
        if any(citation["status"] != "active" for citation in citations):
            unknown_citations.append("status warning:" in case["response"].lower())

    return {
        "retrieval_coverage": retrieval_hits / len(cases),
        "supported_answer_term_ratio": sum(grounded_ratios) / len(grounded_ratios),
        "no_evidence_abstention_rate": (
            sum(no_evidence_cases) / len(no_evidence_cases)
            if no_evidence_cases
            else None
        ),
        "unknown_status_warning_rate": (
            sum(unknown_citations) / len(unknown_citations)
            if unknown_citations
            else None
        ),
    }


def _run_ragas(cases: list[dict]) -> tuple[str, dict, str | None]:
    if not any(case["retrieved_contexts"] for case in cases):
        return "skipped_no_retrieved_contexts", {}, None

    try:
        from datasets import Dataset
        from langchain_ollama import ChatOllama, OllamaEmbeddings
        from ragas import evaluate
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.llms import LangchainLLMWrapper
        from ragas.metrics import answer_relevancy, faithfulness
        from ragas.run_config import RunConfig

        dataset_rows = [
            {
                "user_input": case["user_input"],
                "response": case["response"],
                "retrieved_contexts": case["retrieved_contexts"],
                "reference": case["reference"],
            }
            for case in cases
        ]
        judge_llm = LangchainLLMWrapper(
            ChatOllama(
                model=OLLAMA_MODEL,
                base_url=OLLAMA_BASE_URL,
                temperature=0,
                num_predict=128,
            )
        )
        judge_embeddings = LangchainEmbeddingsWrapper(
            OllamaEmbeddings(
                model=RAGAS_EMBEDDING_MODEL,
                base_url=OLLAMA_BASE_URL,
            )
        )
        result = evaluate(
            Dataset.from_list(dataset_rows),
            metrics=[faithfulness, answer_relevancy],
            llm=judge_llm,
            embeddings=judge_embeddings,
            run_config=RunConfig(
                timeout=600,
                max_retries=1,
                max_wait=30,
                max_workers=1,
            ),
            raise_exceptions=False,
            show_progress=True,
        )
        frame = result.to_pandas()
        metric_values = {}
        for metric in ("faithfulness", "answer_relevancy"):
            values = [_finite_number(value) for value in frame[metric].tolist()]
            finite_values = [value for value in values if value is not None]
            metric_values[metric] = (
                sum(finite_values) / len(finite_values) if finite_values else None
            )
            for case, value in zip(cases, values, strict=True):
                case[metric] = value
        if not any(value is not None for value in metric_values.values()):
            return (
                "fallback_all_ragas_scores_missing",
                metric_values,
                "Ragas returned no finite metric scores.",
            )
        if any(value is None for value in metric_values.values()):
            return (
                "partial",
                metric_values,
                "One or more Ragas metrics had no finite scores.",
            )
        return "completed", metric_values, None
    except Exception as exc:
        logger.exception("Ragas evaluation failed; using explicit fallback metrics")
        return "fallback_ragas_error", {}, f"{type(exc).__name__}: {exc}"


def main() -> None:
    questions_path = Path(__file__).with_name("questions.json")
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    cases = _collect_cases(questions)
    output = Path(
        os.getenv("RAGAS_OUTPUT", str(Path(__file__).with_name("results.json")))
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "api_base_url": API_BASE_URL,
        "ragas_status": "fallback_local_judge_disabled",
        "ragas_metrics": {},
        "ragas_error": (
            "The Ollama judge can exhaust local resources. Set "
            "RAGAS_ENABLE_LLM_JUDGE=true to opt in to faithfulness and answer-relevancy "
            "scoring with the configured 600-second timeout."
        ),
        "fallback_metrics": _fallback_metrics(cases),
        "fallback_metrics_note": (
            "Heuristic checks only: source retrieval coverage, lexical overlap between "
            "answers and cited contexts, explicit abstention on no-evidence cases, and "
            "status warnings for unverified citations. These are not legal-correctness "
            "or compliance scores."
        ),
        "cases": cases,
    }
    if os.getenv("RAGAS_ENABLE_LLM_JUDGE", "").lower() == "true":
        result["ragas_status"] = "running"
        output.write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        status, metrics, error = _run_ragas(cases)
        result["ragas_status"] = status
        result["ragas_metrics"] = metrics
        result["ragas_error"] = error
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "cases"}, indent=2))
    print(f"Saved evaluation results to {output}")


if __name__ == "__main__":
    main()
