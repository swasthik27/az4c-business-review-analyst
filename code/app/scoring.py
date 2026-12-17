"""Scores a result against an expected answer, using the fields AZ4C says it scores.

Each field that applies to the case counts equally. The assignment does not
publish its own weights.
"""
from __future__ import annotations

from typing import Any


def _close(actual: Any, wanted: dict[str, float]) -> bool:
    is_number = isinstance(actual, (int, float)) and not isinstance(actual, bool)
    return is_number and abs(actual - wanted["value"]) <= wanted["tolerance"] + 1e-9


def score_fields(result: dict[str, Any], expected: dict[str, Any]) -> dict[str, bool]:
    codes = expected["reason_code"]
    fields = {
        "decision": result.get("decision") == expected["decision"],
        "reason_code": result.get("reason_code") in (codes if isinstance(codes, list) else [codes]),
        "needs_human": result.get("needs_human") is expected["needs_human"],
    }
    wanted = expected.get("amount")
    fields["amount"] = result.get("amount") is None if wanted is None else _close(result.get("amount"), wanted)
    if numbers := expected.get("key_numbers"):
        held = [*result.get("figures", {}).values(), result.get("amount")]
        fields["key_numbers"] = all(any(_close(n, w) for n in held) for w in numbers)
    if cited := expected.get("must_cite"):
        fields["must_cite"] = set(cited) <= set(result.get("citations", []))
    return fields


def score_case(result: dict[str, Any], expected: dict[str, Any]) -> float:
    fields = score_fields(result, expected)
    return round(sum(fields.values()) / len(fields), 4)
