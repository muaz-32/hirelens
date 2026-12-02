import json

import pytest

from hirelens.llm.base import LLMResponse
from hirelens.llm.router import LLMRouter
from hirelens.llm.structured import StructuredOutputError, call_structured, repair_json, strict_schema
from hirelens.schemas import JobExtraction, NaiveJudgement


class Scripted:
    """Fake provider returning scripted replies, recording the messages it saw."""

    name = "groq"

    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def complete(self, *, step, model, messages, json_schema, schema_name, max_tokens):
        self.seen.append(messages)
        return LLMResponse(self.replies.pop(0), "groq", model, 10, 5, 1.0, 0.0)


def test_repair_json():
    assert json.loads(repair_json('```json\n{"score": 5, "reason": "x",}\n```')) == {"score": 5, "reason": "x"}
    assert repair_json("no json here") is None


def test_strict_schema_is_closed_and_inlined():
    s = strict_schema(JobExtraction)
    assert "$defs" not in json.dumps(s) and "$ref" not in json.dumps(s)
    assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
    item = s["properties"]["requirements"]["items"]
    assert item["additionalProperties"] is False and "maxLength" not in json.dumps(s)


def test_local_repair_counts_without_extra_call():
    p = Scripted(['```json\n{"score": 70, "reason": "ok"}\n```'])
    res = call_structured(LLMRouter([p]), "naive_judge", "sys", "user", NaiveJudgement)
    assert res.value.score == 70 and res.repairs == 1 and res.retries == 0 and len(p.seen) == 1


def test_retry_sends_validation_error_back():
    p = Scripted(['{"score": 300, "reason": "too high"}', '{"score": 90, "reason": "fixed"}'])
    res = call_structured(LLMRouter([p]), "naive_judge", "sys", "user", NaiveJudgement)
    assert res.value.score == 90 and res.retries == 1
    assert "previous output was invalid" in p.seen[1][-1]["content"]


def test_semantic_validator_and_exhaustion():
    p = Scripted(['{"score": 10, "reason": "a"}'] * 3)

    def no_low_scores(v):
        if v.score < 50:
            raise ValueError("score must be >= 50")

    with pytest.raises(StructuredOutputError) as exc:
        call_structured(LLMRouter([p]), "naive_judge", "sys", "user", NaiveJudgement, validate=no_low_scores, max_retries=2)
    assert exc.value.retries == 2 and len(exc.value.calls) == 3
