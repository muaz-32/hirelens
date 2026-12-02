import pytest
import httpx

from hirelens.llm.base import ProviderError
from hirelens.llm.openai_compat import OpenAICompatProvider, _format_level
from hirelens.llm.router import DailyBudget, LLMRouter


class Failing:
    def __init__(self, name, status):
        self.name, self.status, self.calls = name, status, 0

    def complete(self, **_):
        self.calls += 1
        raise ProviderError(f"{self.name}: HTTP {self.status}", self.status)


def test_fallback_chain_ends_in_mock():
    groq, gemini = Failing("groq", 429), Failing("gemini", 503)
    resp = LLMRouter([groq, gemini]).call("naive_judge", [{"role": "user", "content": "<job>\nx\n</job>\n<resume>\ny\n</resume>"}], None, "S", 100)
    assert resp.provider == "mock" and resp.fallbacks == ["groq: HTTP 429", "gemini: HTTP 503"]
    assert groq.calls == gemini.calls == 1


def test_budget_exhaustion_skips_real_providers():
    groq = Failing("groq", 429)
    budget = DailyBudget(0)
    resp = LLMRouter([groq], budget).call("naive_judge", [{"role": "user", "content": "<job>\nx\n</job><resume>\ny\n</resume>"}], None, "S", 100)
    assert resp.provider == "mock" and groq.calls == 0 and "budget" in resp.fallbacks[0]


def _provider(handler):
    return OpenAICompatProvider("groq", "test-key", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_openai_compat_parses_usage_and_cost():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}})

    r = _provider(handler).complete(step="extract_job", model="openai/gpt-oss-20b", messages=[], json_schema=None, schema_name="S", max_tokens=10)
    assert r.input_tokens == 1000 and r.cost_usd == (1000 * 0.17 + 500 * 0.36) / 1e6


def test_rate_limit_raises_provider_error():
    try:
        _provider(lambda req: httpx.Response(429)).complete(step="classify", model="openai/gpt-oss-20b", messages=[], json_schema=None, schema_name="S", max_tokens=10)
    except ProviderError as exc:
        assert exc.status == 429
    else:
        raise AssertionError("expected ProviderError")


def test_rejected_response_format_steps_down():
    _format_level.clear()
    seen = []

    def handler(req):
        body = __import__("json").loads(req.content)
        seen.append(body.get("response_format", {}).get("type"))
        if body.get("response_format", {}).get("type") == "json_schema":
            return httpx.Response(400, json={"error": "unsupported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    _provider(handler).complete(step="extract_job", model="openai/gpt-oss-20b", messages=[], json_schema={"type": "object"}, schema_name="S", max_tokens=10)
    assert seen == ["json_schema", "json_object"]
    _format_level.clear()


def _ok(content="{}", finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": {}})


def _call(provider, model="openai/gpt-oss-20b"):
    return provider.complete(step="extract_job", model=model, messages=[], json_schema=None, schema_name="S", max_tokens=10)


def test_gpt_oss_on_groq_asks_for_low_reasoning():
    bodies = []

    def handler(req):
        bodies.append(__import__("json").loads(req.content))
        return _ok()

    _call(_provider(handler))
    assert bodies[0]["reasoning_effort"] == "low" and bodies[0]["include_reasoning"] is False
    gemini = OpenAICompatProvider("gemini", "k", client=httpx.Client(transport=httpx.MockTransport(handler)))
    _call(gemini, model="gemini-3.5-flash-lite")
    assert "reasoning_effort" not in bodies[1]


def test_short_429_is_waited_out_once():
    replies = [httpx.Response(429, headers={"retry-after": "0"}), _ok()]
    assert _call(_provider(lambda req: replies.pop(0))).text == "{}"
    long_wait = [httpx.Response(429, headers={"retry-after": "30"}), _ok()]
    with pytest.raises(ProviderError):
        _call(_provider(lambda req: long_wait.pop(0)))
    twice = [httpx.Response(429, headers={"retry-after": "0"})] * 2 + [_ok()]
    with pytest.raises(ProviderError):
        _call(_provider(lambda req: twice.pop(0)))


def test_cut_off_or_empty_output_is_a_provider_error():
    with pytest.raises(ProviderError, match="cut off"):
        _call(_provider(lambda req: _ok('{"title": "ML', finish="length")))
    with pytest.raises(ProviderError, match="empty"):
        _call(_provider(lambda req: _ok("")))


def test_schema_validation_failure_does_not_step_down_format():
    _format_level.clear()
    p = _provider(lambda req: httpx.Response(400, json={"error": {"code": "json_validate_failed"}}))
    with pytest.raises(ProviderError, match="JSON-schema"):
        p.complete(step="extract_job", model="openai/gpt-oss-20b", messages=[], json_schema={"type": "object"}, schema_name="S", max_tokens=10)
    assert _format_level == {}
