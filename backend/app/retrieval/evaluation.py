from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EvaluationCase:
    question: str
    expected_chunk_ids: tuple[str, ...]
    retrieved_chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class RetrievalMetrics:
    case_count: int
    recall_at_k: float
    mean_reciprocal_rank: float
    hit_rate_at_k: float


def _read_case(value: Any, line_number: int) -> EvaluationCase:
    if not isinstance(value, dict):
        raise ValueError(f"Line {line_number}: expected a JSON object.")
    question = value.get("question")
    expected = value.get("expected_chunk_ids")
    retrieved = value.get("retrieved_chunk_ids")
    if (
        not isinstance(question, str)
        or not question.strip()
        or not isinstance(expected, list)
        or not expected
        or not all(isinstance(item, str) and item for item in expected)
        or not isinstance(retrieved, list)
        or not all(isinstance(item, str) and item for item in retrieved)
    ):
        raise ValueError(
            f"Line {line_number}: require a question, non-empty expected_chunk_ids, "
            "and retrieved_chunk_ids string arrays."
        )
    return EvaluationCase(question.strip(), tuple(expected), tuple(retrieved))


def load_cases(path: Path) -> list[EvaluationCase]:
    cases = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"Line {line_number}: invalid JSON.") from error
        cases.append(_read_case(value, line_number))
    if not cases:
        raise ValueError("The evaluation dataset contains no cases.")
    return cases


def evaluate(cases: Sequence[EvaluationCase], k: int = 5) -> RetrievalMetrics:
    if not cases:
        raise ValueError("At least one evaluation case is required.")
    if k < 1:
        raise ValueError("k must be at least one.")

    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    hits: list[float] = []
    for case in cases:
        expected = set(case.expected_chunk_ids)
        top_results = case.retrieved_chunk_ids[:k]
        relevant = expected.intersection(top_results)
        recalls.append(len(relevant) / len(expected))
        hits.append(float(bool(relevant)))
        first_relevant_rank = next(
            (
                rank
                for rank, chunk_id in enumerate(case.retrieved_chunk_ids, start=1)
                if chunk_id in expected
            ),
            None,
        )
        reciprocal_ranks.append(1 / first_relevant_rank if first_relevant_rank else 0.0)

    return RetrievalMetrics(
        case_count=len(cases),
        recall_at_k=sum(recalls) / len(cases),
        mean_reciprocal_rank=sum(reciprocal_ranks) / len(cases),
        hit_rate_at_k=sum(hits) / len(cases),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Score recorded retrieval rankings against expected chunk IDs."
    )
    parser.add_argument("cases", type=Path, help="JSONL file with expected and retrieved chunk IDs")
    parser.add_argument("--k", type=int, default=5, help="Cutoff used for recall and hit rate")
    arguments = parser.parse_args()
    metrics = evaluate(load_cases(arguments.cases), arguments.k)
    print(json.dumps(metrics.__dict__, indent=2))


if __name__ == "__main__":
    main()
