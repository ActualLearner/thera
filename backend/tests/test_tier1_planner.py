"""Tier1Planner: transcript + optional pc_profile -> ActionSequence.

The network boundary is injected, so no test here reaches Nebius. We assert on
the *shape* the planner produces and on how it validates model output — never
on prompt text.
"""

from __future__ import annotations

import json

import pytest

from thera.planning.tier1 import (
    PlannerError,
    Tier1Planner,
    validate_sequence,
)


# --------------------------------------------------------------------------
# Fake HTTP client
# --------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeHttpClient:
    def __init__(self, response: FakeResponse | Exception) -> None:
        self.response = response
        self.calls: list[dict] = []

    def post(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _chat_completion(content: str) -> FakeResponse:
    return FakeResponse(
        200,
        {"choices": [{"message": {"role": "assistant", "content": content}}]},
    )


def _plan_json(steps: list[dict], confidence: float = 0.9) -> str:
    return json.dumps(
        {"steps": steps, "confidence": confidence, "rationale": "test"}
    )


def _planner(response) -> tuple[Tier1Planner, FakeHttpClient]:
    client = FakeHttpClient(response)
    planner = Tier1Planner(
        api_key="test-key",
        base_url="https://api.example.test/v1",
        model="nano-test",
        http_client=client,
    )
    return planner, client


# --------------------------------------------------------------------------
# Schema validation (the planner's own contract)
# --------------------------------------------------------------------------


def test_valid_sequence_passes_validation():
    from thera.contracts import ActionSequence, Step

    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://youtube.com"})])
    validate_sequence(seq)  # must not raise


def test_screenshot_is_rejected_by_validation():
    from thera.contracts import ActionSequence, Step

    seq = ActionSequence(steps=[Step("screenshot", {})])
    with pytest.raises(PlannerError):
        validate_sequence(seq)


def test_unknown_tool_is_rejected_by_validation():
    from thera.contracts import ActionSequence, Step

    seq = ActionSequence(steps=[Step("format_disk", {})])
    with pytest.raises(PlannerError):
        validate_sequence(seq)


def test_empty_sequence_is_rejected():
    from thera.contracts import ActionSequence

    with pytest.raises(PlannerError):
        validate_sequence(ActionSequence(steps=[]))


# --------------------------------------------------------------------------
# Planner -> ActionSequence
# --------------------------------------------------------------------------


def test_plan_parses_model_json_into_action_sequence():
    planner, _ = _planner(
        _chat_completion(
            _plan_json([{"tool": "xdg-open", "args": {"target": "https://youtube.com"}}])
        )
    )

    seq = planner.plan("open youtube")

    assert [s.tool for s in seq.steps] == ["xdg-open"]
    assert seq.steps[0].args == {"target": "https://youtube.com"}
    assert seq.confidence == 0.9


def test_groq_key_plans_without_nebius(monkeypatch):
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.delenv("GROQ_PLANNER_MODEL", raising=False)
    monkeypatch.delenv("GROQ_PLANNER_URL", raising=False)
    client = FakeHttpClient(
        _chat_completion(_plan_json([
            {"tool": "xdg-open", "args": {"target": "https://youtube.com"}}
        ]))
    )

    sequence = Tier1Planner(http_client=client).plan("open youtube")

    assert sequence.steps[0].args == {"target": "https://youtube.com"}
    assert client.calls[0]["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert client.calls[0]["headers"]["Authorization"] == "Bearer test-groq-key"
    assert client.calls[0]["json"]["model"] == "openai/gpt-oss-20b"


def test_plan_sends_transcript_in_request():
    planner, client = _planner(
        _chat_completion(_plan_json([{"tool": "xdg-open", "args": {"target": "https://x"}}]))
    )

    planner.plan("open youtube")

    assert len(client.calls) == 1
    body = client.calls[0]["json"]
    assert body["model"] == "nano-test"
    serialised = json.dumps(body)
    assert "open youtube" in serialised


def test_plan_includes_pc_profile_when_supplied():
    planner, client = _planner(
        _chat_completion(_plan_json([{"tool": "xdg-open", "args": {"target": "https://x"}}]))
    )

    planner.plan("open youtube", pc_profile={"desktop_apps": ["firefox"]})

    serialised = json.dumps(client.calls[0]["json"])
    assert "firefox" in serialised


def test_plan_uses_configured_base_url_and_auth_header():
    planner, client = _planner(
        _chat_completion(_plan_json([{"tool": "xdg-open", "args": {"target": "https://x"}}]))
    )

    planner.plan("open youtube")

    call = client.calls[0]
    assert call["url"].startswith("https://api.example.test/v1")
    assert call["headers"]["Authorization"] == "Bearer test-key"


def test_plan_rejects_model_emitting_screenshot():
    planner, _ = _planner(
        _chat_completion(_plan_json([{"tool": "screenshot", "args": {}}]))
    )

    with pytest.raises(PlannerError):
        planner.plan("look at my screen")


def test_plan_raises_planner_error_on_null_content():
    # A provider returning content: null must surface as PlannerError, not
    # escape as AttributeError/TypeError from _strip_code_fence.
    planner, _ = _planner(_chat_completion(None))

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_plan_raises_planner_error_on_non_string_tool():
    # A dict tool would explode with an unhashable-type TypeError inside
    # validate_sequence; the parser must reject it as PlannerError.
    planner, _ = _planner(
        _chat_completion(_plan_json([{"tool": {"name": "xdg-open"}}]))
    )

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_plan_raises_planner_error_on_non_object_step():
    planner, _ = _planner(_chat_completion(_plan_json(["open youtube"])))

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_plan_raises_planner_error_on_non_list_steps():
    class NonListResponse(FakeResponse):
        def json(self) -> dict:
            return {"choices": [{"message": {"content": '{"steps": 5}'}}]}

    planner, _ = _planner(NonListResponse(200, {}))

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_plan_raises_on_malformed_json():
    planner, _ = _planner(_chat_completion("definitely not json"))

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_plan_raises_on_http_error():
    planner, _ = _planner(FakeResponse(500, {}))

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_transport_failure_does_not_expose_the_planner_key():
    planner = Tier1Planner(
        api_key="sensitive-test-key",
        http_client=FakeHttpClient(RuntimeError("failed with sensitive-test-key")),
    )

    with pytest.raises(PlannerError) as caught:
        planner.plan("open youtube")

    assert "sensitive-test-key" not in str(caught.value)
    assert "RuntimeError" in str(caught.value)


def test_plan_raises_clearly_when_api_key_missing():
    planner = Tier1Planner(api_key="", base_url="https://x/v1", model="nano")

    with pytest.raises(PlannerError):
        planner.plan("open youtube")


def test_tolerates_model_wrapping_json_in_markdown_fence():
    fenced = "```json\n" + _plan_json(
        [{"tool": "xdg-open", "args": {"target": "https://x"}}]
    ) + "\n```"
    planner, _ = _planner(_chat_completion(fenced))

    seq = planner.plan("open youtube")

    assert seq.steps[0].tool == "xdg-open"


# --------------------------------------------------------------------------
# Configuration defaults
# --------------------------------------------------------------------------


def test_model_defaults_from_env(monkeypatch):
    monkeypatch.setenv("GROQ_PLANNER_MODEL", "model-from-env")
    planner = Tier1Planner(api_key="k", base_url="https://x/v1")

    assert planner.model == "model-from-env"


def test_planner_has_a_model_default_without_env(monkeypatch):
    monkeypatch.delenv("GROQ_PLANNER_MODEL", raising=False)
    planner = Tier1Planner(api_key="k", base_url="https://x/v1")

    assert planner.model  # a sensible, non-empty default


# --------------------------------------------------------------------------
# Real httpx wire shape (MockTransport, still no network)
# --------------------------------------------------------------------------


def test_planner_over_httpx_mock_transport_sends_expected_wire_shape():
    import httpx

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": _plan_json(
                                [{"tool": "xdg-open", "args": {"target": "https://youtube.com"}}]
                            ),
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    planner = Tier1Planner(
        api_key="secret", base_url="https://api.example.test/v1", model="nano", http_client=client
    )

    seq = planner.plan("open youtube")

    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["auth"] == "Bearer secret"
    assert captured["body"]["model"] == "nano"
    assert seq.steps[0].tool == "xdg-open"


def test_planner_over_httpx_reports_http_error_status():
    import httpx

    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(429, json={}))
    )
    planner = Tier1Planner(
        api_key="k", base_url="https://x/v1", model="nano", http_client=client
    )

    with pytest.raises(PlannerError):
        planner.plan("open youtube")
