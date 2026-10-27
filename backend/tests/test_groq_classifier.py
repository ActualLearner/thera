"""GroqClassifierClient — the free-tier fallback at the frozen classifier seam.

Ticket 23 / ADR-0007 addendum (2026-10-26): when no ``TYPESAFE_API_KEY``
exists, Groq's free tier ``openai/gpt-oss-20b`` serves both frozen-contract
verdicts from ONE POST with a single strict JSON schema (research doc
``docs/research/free-provider-options-2026-10-26.md`` Q1, verified 2026-10-26).

Every test runs through the injected transport seam: no test here reaches
Groq. The wire shape asserted on is the research doc's verified curl shape:
an OpenAI-compatible chat completion whose ``choices[0].message.content`` is
the strict ``thera_verdict`` object ``{action, complete}``.

Failure semantics under test mirror the Jev client's degradation contract:
every failure — missing key, HTTP 4xx/5xx, timeout, non-JSON body, missing
choices, unparsable/unknown-shape content, unknown action — degrades to the
neutral safe default (``IGNORE`` / ``False``) with a labelled reason and
never raises into app paths. Nothing is invented.

The one-POST claim is pinned by a fake-call-count test: one evaluation that
wants both verdicts must make exactly one HTTP call.
"""

from __future__ import annotations

import logging
from typing import Any, cast

import httpx
import pytest

from thera.classifier import GroqClassifierClient, JevClassifierClient
from thera.classifier.groq_client import (
    DEFAULT_GROQ_MODEL,
    DEFAULT_GROQ_URL,
    ENV_API_KEY,
    ENV_MODEL,
    ENV_URL,
)
from thera.classifier.jev_client import (
    COMPLETE_QUESTION,
    DEFAULT_COMPLETENESS_THRESHOLD,
    INTERRUPT_QUESTION,
)
from thera.classifier.verdicts import CompletenessVerdict, InterruptVerdict
from thera.contracts import InterruptLabel
from tests.composition_fakes import groq_verdict_reply


# --------------------------------------------------------------------------
# Fakes: transport + clock (same shape test_jev_classifier.py relies on)
# --------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        if isinstance(self._payload, str) and self._payload == "<not-json>":
            raise ValueError("not JSON")
        return self._payload


class FakeHttpClient:
    """The seam that keeps tests network-free."""

    def __init__(self, response: FakeResponse | Exception | None) -> None:
        self.response = response
        self.calls: list[dict] = []

    def post(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class FakeClock:
    """Injectable monotonic clock; 5ms per read for deterministic latency."""

    def __init__(self, step_ms: float = 5.0) -> None:
        self._now = 0.0
        self._step = step_ms / 1000.0

    def __call__(self) -> float:
        now = self._now
        self._now += self._step
        return now


def _client(
    response: FakeResponse | Exception | None = None,
    api_key: str = "test-groq-key",
    http_client: FakeHttpClient | None = None,
    **kwargs: Any,
) -> GroqClassifierClient:
    defaults: dict[str, Any] = {
        "http_client": http_client if http_client is not None else FakeHttpClient(response),
        "clock": FakeClock(),
        "api_key": api_key,
    }
    defaults.update(kwargs)
    return GroqClassifierClient(**defaults)


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    monkeypatch.delenv(ENV_MODEL, raising=False)
    monkeypatch.delenv(ENV_URL, raising=False)


# --------------------------------------------------------------------------
# Happy path — the strict-schema verdict lands as the pipeline's typed output
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("abort", InterruptLabel.ABORT),
        ("steer", InterruptLabel.STEER),
        ("enqueue", InterruptLabel.ENQUEUE),
        ("ignore", InterruptLabel.IGNORE),
    ],
)
def test_classify_interrupt_maps_every_action(action: str, expected: InterruptLabel) -> None:
    client = _client(FakeResponse(200, groq_verdict_reply(action, True)))
    assert client.classify_interrupt("stop — do it differently") is expected


def test_is_complete_reflects_the_completeness_field() -> None:
    assert _client(FakeResponse(200, groq_verdict_reply("ignore", True))).is_complete(
        "open youtube"
    ) is True
    assert _client(FakeResponse(200, groq_verdict_reply("ignore", False))).is_complete(
        "ope"
    ) is False


def test_detailed_verdicts_are_the_shared_types_and_uncalibrated() -> None:
    """Same typed output as the Jev client — and, honestly, no confidence:
    the strict schema carries no confidence field, so the verdict must claim
    none (self-reported generator confidence is not calibrated, per the
    research doc)."""
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("steer", False)))
    client = _client(http_client=http)

    interrupt = client.classify_interrupt_detailed("use chromium instead")
    assert isinstance(interrupt, InterruptVerdict)
    assert interrupt.label is InterruptLabel.STEER
    assert interrupt.choice == "steer"
    assert interrupt.confidence is None
    assert interrupt.probabilities is None
    assert interrupt.degraded is False

    complete = client.completeness_detailed("open you")
    assert isinstance(complete, CompletenessVerdict)
    assert complete.complete is False
    # The strict boolean is converted losslessly onto the shared probability
    # scale: True → 1.0, False → 0.0 (no invented intermediate confidence).
    assert complete.probability == 0.0
    assert complete.threshold == DEFAULT_COMPLETENESS_THRESHOLD


def test_completeness_true_converts_to_full_probability() -> None:
    verdict = _client(
        FakeResponse(200, groq_verdict_reply("enqueue", True))
    ).completeness_detailed("when you can, open gmail")
    assert verdict.complete is True
    assert verdict.probability == 1.0


# --------------------------------------------------------------------------
# The one-POST claim (ADR-0007 addendum): one evaluation = one HTTP call
# --------------------------------------------------------------------------


def test_both_verdicts_in_one_post_pinned_by_call_count() -> None:
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("enqueue", True)))
    client = _client(http_client=http)
    answers = client.evaluate("after that open gmail", (INTERRUPT_QUESTION, COMPLETE_QUESTION))
    assert answers[INTERRUPT_QUESTION]["choice"] == "enqueue"
    assert answers[COMPLETE_QUESTION]["noul"] == pytest.approx(1.0)
    assert len(http.calls) == 1  # one round trip covers both jobs


def test_single_job_evaluation_is_also_one_post() -> None:
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("abort", True)))
    client = _client(http_client=http)
    client.classify_interrupt("stop")
    assert len(http.calls) == 1


# --------------------------------------------------------------------------
# Wire shape — the research doc's verified curl must be spelled exactly
# --------------------------------------------------------------------------


def test_request_shape_matches_the_research_curl() -> None:
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("ignore", True)))
    client = _client(http_client=http, api_key="k-groq")
    client.classify_interrupt("hello")

    call = http.calls[0]
    assert call["url"] == f"{DEFAULT_GROQ_URL}/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer k-groq"
    body = call["json"]
    assert body["model"] == DEFAULT_GROQ_MODEL
    assert body["temperature"] == 0
    assert body["reasoning_effort"] == "low"
    response_format = body["response_format"]
    assert response_format["type"] == "json_schema"
    schema = response_format["json_schema"]
    assert schema["name"] == "thera_verdict"
    assert schema["strict"] is True
    verdict_schema = schema["schema"]
    assert set(verdict_schema["properties"]) == {"action", "complete"}
    assert set(verdict_schema["properties"]["action"]["enum"]) == {
        label.value for label in InterruptLabel
    }
    assert verdict_schema["properties"]["complete"]["type"] == "boolean"
    assert verdict_schema["required"] == ["action", "complete"]
    assert verdict_schema["additionalProperties"] is False


def test_user_message_carries_the_utterance() -> None:
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("ignore", True)))
    client = _client(http_client=http)
    client.classify_interrupt("actually open chromium instead")
    user_messages = [
        m for m in http.calls[0]["json"]["messages"] if m["role"] == "user"
    ]
    assert len(user_messages) == 1
    assert "actually open chromium instead" in user_messages[0]["content"]


def test_env_key_model_and_url_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv(ENV_API_KEY, "env-groq-key")
    monkeypatch.setenv(ENV_MODEL, "qwen/qwen3.8-27b")
    monkeypatch.setenv(ENV_URL, "https://example.test/openai/v1")
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("abort", True)))
    client = GroqClassifierClient(http_client=http, clock=FakeClock(), api_key=None)
    client.classify_interrupt("stop")
    assert http.calls[0]["url"] == "https://example.test/openai/v1/chat/completions"
    assert http.calls[0]["headers"]["Authorization"] == "Bearer env-groq-key"
    assert http.calls[0]["json"]["model"] == "qwen/qwen3.8-27b"


# --------------------------------------------------------------------------
# Degradation: every failure = neutral safe default, never an exception
# --------------------------------------------------------------------------


def test_http_401_and_429_degrade_to_ignore_and_false() -> None:
    client = _client(FakeResponse(401, {"error": "unauthorized"}))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False
    client = _client(FakeResponse(429, {"error": "rate limited"}))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


def test_timeout_exception_degrades() -> None:
    client = _client(httpx.ReadTimeout("timed out"))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


@pytest.mark.parametrize(
    "payload",
    [
        "<not-json>",  # body refuses to parse
        "ok",  # non-object JSON
        {},  # 200 with no choices list
        {"choices": []},  # 200 with an empty choices list
        {"choices": [{}]},  # no message
        {"choices": [{"message": {"content": None}}]},  # no content
        {"choices": [{"message": {"content": "not json"}}]},  # content not JSON
        {"choices": [{"message": {"content": '{"action": "steer"}'}}]},  # missing field
        {
            "choices": [
                {"message": {"content": '{"action": "steer", "complete": "yes"}'}}
            ]
        },  # complete not a boolean
    ],
)
def test_corrupt_or_empty_bodies_degrade(payload: Any) -> None:
    client = _client(FakeResponse(200, payload))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


def test_choices_present_but_malformed_is_reasoned_apart_from_missing() -> None:
    """A 200 whose `choices` exists but whose member lacks the required shape
    is a different vendor break than a missing `choices` list — the labelled
    reason says which (degrade-not-crash unchanged), so nobody debugs a
    missing-list case that was actually a shape break."""
    malformed_verdict = _client(
        FakeResponse(200, {"choices": [{"message": {"content": 5}}]})
    ).classify_interrupt_detailed("stop")
    assert malformed_verdict.degraded is True
    assert (
        malformed_verdict.degraded_reason
        == "classifier response 'choices[0]' is malformed"
    )

    not_a_list = _client(FakeResponse(200, {"choices": 3})).classify_interrupt_detailed(
        "stop"
    )
    assert not_a_list.degraded is True
    assert (
        not_a_list.degraded_reason == "classifier response 'choices' is not a list: int"
    )

    missing = _client(FakeResponse(200, {})).classify_interrupt_detailed("stop")
    assert missing.degraded is True
    assert missing.degraded_reason == "classifier response missing 'choices' list"


def test_unknown_action_degrades_with_the_labelled_reason() -> None:
    """Outside strict mode a malformed generator answer *can* say something
    not in the enum; claiming it would be inventing a label. The degrade is
    labelled, never fabricated."""
    client = _client(
        FakeResponse(
            200,
            groq_verdict_reply("amend", True),
        )
    )
    verdict = client.classify_interrupt_detailed("patch that")
    assert verdict.label is InterruptLabel.IGNORE
    assert verdict.degraded is True
    assert verdict.degraded_reason is not None
    assert "unknown interrupt choice" in verdict.degraded_reason


def test_failure_reasons_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = _client(FakeResponse(401, {}))
    with caplog.at_level(logging.WARNING, logger="thera.classifier.groq_client"):
        client.classify_interrupt("stop")
    assert any("HTTP 401" in record.message for record in caplog.records)


def test_key_missing_degrades_not_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    http = FakeHttpClient(FakeResponse(200, groq_verdict_reply("abort", True)))
    client = _client(http_client=http, api_key="")
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False
    verdict = client.classify_interrupt_detailed("stop")
    assert verdict.degraded_reason is not None
    assert "GROQ_API_KEY is not set" in verdict.degraded_reason
    assert http.calls == []  # no network attempt without a key


# --------------------------------------------------------------------------
# Constructor misuse: fail loud (A4, same policy as the Jev client)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("timeout", [0, -1.0, "2"])
def test_bad_timeout_raises(timeout: Any) -> None:
    with pytest.raises(ValueError):
        GroqClassifierClient(timeout=timeout)


@pytest.mark.parametrize("bad", [-0.1, 1.1, 1.5])
def test_bad_threshold_raises(bad: float) -> None:
    with pytest.raises(ValueError):
        GroqClassifierClient(completeness_threshold=bad)
