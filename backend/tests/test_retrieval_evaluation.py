import json

import pytest

from app.retrieval.evaluation import EvaluationCase, evaluate, load_cases


def test_offline_retrieval_evaluation_scores_recall_hit_rate_and_mrr() -> None:
    cases = [
        EvaluationCase("Annual leave?", ("leave",), ("leave", "policy")),
        EvaluationCase("Probation?", ("probation",), ("overview", "probation")),
    ]

    metrics = evaluate(cases, k=2)

    assert metrics.case_count == 2
    assert metrics.recall_at_k == 1.0
    assert metrics.hit_rate_at_k == 1.0
    assert metrics.mean_reciprocal_rank == 0.75


def test_offline_retrieval_evaluation_loads_jsonl_and_rejects_bad_rows(
    tmp_path,
) -> None:
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(
        json.dumps(
            {
                "question": "Question?",
                "expected_chunk_ids": ["expected"],
                "retrieved_chunk_ids": ["expected"],
            }
        ),
        encoding="utf-8",
    )

    assert load_cases(dataset)[0].question == "Question?"

    dataset.write_text('{"question":"missing expected IDs"}', encoding="utf-8")
    with pytest.raises(ValueError, match="expected_chunk_ids"):
        load_cases(dataset)
