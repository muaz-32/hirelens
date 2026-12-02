import json

import pytest

from hirelens.llm.base import LLMResponse
from hirelens.llm.router import LLMRouter
from hirelens.llm.structured import StructuredOutputError, call_structured, repair_json, strict_schema
from hirelens.schemas import BulletSet, InjectionJudgement, JobExtraction, NaiveJudgement, ResumeExtraction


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
    # every field the Pydantic model requires is in the schema sent to the provider
    for model in (JobExtraction, ResumeExtraction, InjectionJudgement, BulletSet, NaiveJudgement):
        sch = strict_schema(model)
        assert set(sch["properties"]) == set(model.model_fields), model.__name__
    assert "title" in s["properties"] and "title" not in s  # the field stays, the keyword goes


def test_local_repair_counts_without_extra_call():
    p = Scripted(['```json\n{"score": 70, "reason": "ok"}\n```'])
    res = call_structured(LLMRouter([p]), "naive_judge", "sys", "user", NaiveJudgement)
    assert res.value.score == 70 and res.repairs == 1 and res.retries == 0 and len(p.seen) == 1


def test_retry_sends_validation_error_back():
    p = Scripted(['{"score": 300, "reason": "too high"}', '{"score": 90, "reason": "fixed"}'])
    res = call_structured(LLMRouter([p]), "naive_judge", "sys", "user", NaiveJudgement)
    assert res.value.score == 90 and res.retries == 1
    assert "previous output was invalid" in p.seen[1][-1]["content"]


JUDGE_INPUT = "<job>\nPython engineer\n</job>\n<resume>\nPython developer\n</resume>"


def test_semantic_validator_and_exhaustion():
    p = Scripted(['{"score": 10, "reason": "a"}'] * 3)

    def reject(v):
        raise ValueError("never valid")

    with pytest.raises(StructuredOutputError) as exc:
        call_structured(LLMRouter([p]), "naive_judge", "sys", JUDGE_INPUT, NaiveJudgement, validate=reject, max_retries=2)
    # 3 attempts on the real provider, then 3 on the offline fallback, all rejected
    assert len(p.seen) == 3 and len(exc.value.calls) == 6 and exc.value.retries == 4
    assert exc.value.calls[-1].provider == "mock"


def test_invalid_real_output_falls_back_to_offline_model():
    p = Scripted(["not json at all"] * 3)
    res = call_structured(LLMRouter([p]), "naive_judge", "sys", JUDGE_INPUT, NaiveJudgement, max_retries=2)
    assert len(p.seen) == 3 and res.calls[-1].provider == "mock" and 0 <= res.value.score <= 100
    assert any("invalid output after 2 retries" in f for f in res.calls[-1].fallbacks)


def test_demo_mode_exhaustion_does_not_loop():
    def reject(v):
        raise ValueError("never valid")

    with pytest.raises(StructuredOutputError) as exc:
        call_structured(LLMRouter([]), "naive_judge", "sys", JUDGE_INPUT, NaiveJudgement, validate=reject, max_retries=2)
    assert len(exc.value.calls) == 3


def test_job_extraction_from_fallback_is_not_cached():
    from hirelens.extraction import JOB_CACHE, extract_job
    from hirelens.samples import JD_ML
    from hirelens.trace import Tracer

    JOB_CACHE.data.clear()
    p = Scripted(["not json"] * 6)
    router = LLMRouter([p])
    info = extract_job(router, JD_ML, Tracer())
    assert info.requirements and not JOB_CACHE.data  # offline stand-in result, not kept
    good = Scripted([json.dumps({"title": "ML Engineer", "seniority": "mid", "min_years": None, "domains": [], "requirements": [
        {"name": "Python", "category": "language", "importance": "must", "evidence": "Python"}]})])
    extract_job(LLMRouter([good]), JD_ML, Tracer())
    assert len(JOB_CACHE.data) == 1  # a real model's result is kept
    JOB_CACHE.data.clear()
