from eval.run_ragas import _fallback_metrics, _finite_number


def test_evaluation_rejects_non_finite_scores():
    assert _finite_number(float("nan")) is None
    assert _finite_number(float("inf")) is None
    assert _finite_number("0.75") == 0.75


def test_fallback_metrics_check_citations_grounding_and_abstention():
    cases = [
        {
            "response": (
                "Status warning: retrieved source status is unknown. "
                "Business continuity and disaster recovery plans are tested."
            ),
            "retrieved_contexts": [
                "Business continuity and disaster recovery plans are tested annually."
            ],
            "citations": [{"status": "unknown"}],
            "expected_no_evidence": False,
        },
        {
            "response": "Not found in the indexed regulatory sources.",
            "retrieved_contexts": [],
            "citations": [],
            "expected_no_evidence": True,
        },
    ]

    scores = _fallback_metrics(cases)

    assert scores["retrieval_coverage"] == 0.5
    assert scores["supported_answer_term_ratio"] > 0
    assert scores["no_evidence_abstention_rate"] == 1.0
    assert scores["unknown_status_warning_rate"] == 1.0
