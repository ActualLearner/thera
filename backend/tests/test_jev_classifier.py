"""JevClassifierClient — hosted ClassifierClient behind the frozen contract.

Every test runs through the injected transport seam: no test here reaches
TypeSafe. The wire shapes asserted on are the ones from the official API
reference (https://docs.typesafe.ai/api, fetched 2026-10-17): request
`{state, model, questions: {...}}`, response `{model, answers: {...}, usage}`.

Failure semantics under test: every degradation path — missing key, HTTP
401/429, timeout, corrupt body, unknown label — returns the neutral safe
default (`IGNORE` / `False`) and never raises into app paths. Constructor
misuse is the one fail-loud path (ValueError).
"""

from __future__ import annotations

import json
import logging
import math

import pytest

from thera.classifier import JevClassifierClient
from thera.classifier.jev_client import (
    COMPLETE_QUESTION,
    DEFAULT_CLASSIFIER_TIMEOUT_S,
    DEFAULT_COMPLETENESS_THRESHOLD,
    INTERRUPT_QUESTION,
    InterruptVerdict,
    CompletenessVerdict,
)
from thera.contracts import InterruptLabel


# --------------------------------------------------------------------------
# Fakes: transport + clock
# --------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | str) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        if isinstance(self._payload, str):
            raise ValueError(f"not JSON: {self._payload}")
        return self._payload


class FakeHttpClient:
    """The seam that keeps tests network-free."""

    def __init__(self, response: FakeResponse | Exception) -> None:
        self.response = response
        self.calls: list[dict] = []

    def post(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class FakeClock:
    """Injectable monotonic clock; advances 5ms per read for deterministic
    latency math."""

    def __init__(self, step_ms: float = 5.0) -> None:
        self._now = 0.0
        self._step = step_ms / 1000.0

    def __call__(self) -> float:
        now = self._now
        self._now += self._step
        return now


# --------------------------------------------------------------------------
# Response builders (exact documented shape)
# --------------------------------------------------------------------------


def _choice_answer(choice: str, confidence: float = 0.81) -> dict:
    return {
        "type": "choice",
        "choice": choice,
        "probabilities": {
            "abort": 0.05,
            "steer": 0.88,
            "enqueue": 0.02,
            "ignore": 0.05,
        },
        "confidence": confidence,
    }


def _noul_answer(value: float) -> dict:
    return {"type": "noul", "noul": value}


def _answers_response(**answers: dict) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "model": "jev-1.13.0",
            "answers": answers,
            "usage": {"input_tokens": 300, "output_tokens": 30},
        },
    )


def _client(
    response: FakeResponse | Exception | None = None,
    api_key: str = "test-key",
    http_client: FakeHttpClient | None = None,
    **kwargs,
) -> JevClassifierClient:
    defaults: dict = {
        "http_client": http_client if http_client is not None else FakeHttpClient(response),
        "clock": FakeClock(),
        "api_key": api_key,
    }
    defaults.update(kwargs)
    return JevClassifierClient(**defaults)


def _clear_env(monkeypatch) -> None:
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_MODEL", raising=False)
    monkeypatch.delenv("TYPESAFE_URL", raising=False)


# --------------------------------------------------------------------------
# Happy path
# --------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["abort", "steer", "enqueue", "ignore"])
def test_classify_interrupt_happy_parse(choice: str) -> None:
    client = _client(_answers_response(interrupt=_choice_answer(choice)))
    assert client.classify_interrupt("stop, never mind") == InterruptLabel(choice)


def test_is_complete_happy_parse_above_threshold() -> None:
    client = _client(_answers_response(complete=_noul_answer(0.95)))
    assert client.is_complete("open youtube") is True


def test_detailed_verdicts_expose_raw_answer() -> None:
    """The ticket-09/10 seam: raw probability + confidence stay accessible."""
    client = _client(
        _answers_response(
            interrupt=_choice_answer("steer", confidence=0.77),
            complete=_noul_answer(0.42),
        )
    )
    interrupt = client.classify_interrupt_detailed("use firefox instead")
    assert isinstance(interrupt, InterruptVerdict)
    assert interrupt.label is InterruptLabel.STEER
    assert interrupt.choice == "steer"
    assert interrupt.confidence == pytest.approx(0.77)
    assert interrupt.probabilities is not None
    assert interrupt.degraded is False

    complete = client.completeness_detailed("open you")
    assert isinstance(complete, CompletenessVerdict)
    assert complete.complete is False
    assert complete.probability == pytest.approx(0.42)
    assert complete.threshold == DEFAULT_COMPLETENESS_THRESHOLD


def test_packed_evaluate_both_questions_one_post() -> None:
    """ADR-0007: both questions over the same state in one POST."""
    http = FakeHttpClient(
        _answers_response(
            interrupt=_choice_answer("enqueue"),
            complete=_noul_answer(0.9),
        )
    )
    client = _client(http_client=http)
    answers = client.evaluate("after that open youtube, stop")
    assert answers[INTERRUPT_QUESTION]["choice"] == "enqueue"
    assert answers[COMPLETE_QUESTION]["noul"] == pytest.approx(0.9)
    assert len(http.calls) == 1  # one round trip, not two


# --------------------------------------------------------------------------
# Wire shape (what one POST must look like)
# --------------------------------------------------------------------------


def test_request_shape_matches_api_reference() -> None:
    http = FakeHttpClient(_answers_response(interrupt=_choice_answer("ignore")))
    client = _client(http_client=http, api_key="k-test")
    client.classify_interrupt("hello")

    call = http.calls[0]
    assert call["url"] == "https://api.typesafe.ai/v1/systemone"
    assert call["headers"]["Authorization"] == "Bearer k-test"
    body = call["json"]
    assert body["state"] == "hello"
    assert body["model"] == "jev-latest"
    question = body["questions"][INTERRUPT_QUESTION]
    assert question["type"] == "choice"
    # The four-label criteria set from ADR-0007; `amend` must not reappear.
    assert set(question["criteria"]) == {
        "abort", "steer", "enqueue", "ignore",
    }


def test_completeness_request_is_noul_question() -> None:
    http = FakeHttpClient(_answers_response(complete=_noul_answer(0.5)))
    client = _client(http_client=http)
    client.is_complete("open you")

    question = http.calls[0]["json"]["questions"][COMPLETE_QUESTION]
    assert question["type"] == "noul"
    assert {"true", "false"} <= set(question["criteria"])


def test_transport_seam_keeps_tests_network_free() -> None:
    """The injected fake is the only transport; nothing dials out."""
    http = FakeHttpClient(_answers_response(interrupt=_choice_answer("abort")))
    client = _client(http_client=http)
    client.classify_interrupt("stop")
    assert len(http.calls) == 1
    # The default timeout is the documented accelerator cap, reachable for
    # tuning by injection — not network-dependent.
    assert DEFAULT_CLASSIFIER_TIMEOUT_S == 2.0


# --------------------------------------------------------------------------
# Degradation: every failure = neutral safe default, never an exception
# --------------------------------------------------------------------------


def test_unknown_label_degrades_to_ignore() -> None:
    client = _client(_answers_response(interrupt=_choice_answer("amend")))
    assert client.classify_interrupt("patch that") is InterruptLabel.IGNORE


def test_http_401_degrades_to_ignore_and_false() -> None:
    client = _client(FakeResponse(401, {"error": "unauthorized"}))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


def test_http_429_degrades_to_ignore_and_false() -> None:
    client = _client(FakeResponse(429, {"error": "rate limited"}))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


def test_http_529_overloaded_degrades() -> None:
    """TypeSafe documents 529 for overload; it must degrade too."""
    client = _client(FakeResponse(529, {"error": "overloaded"}))
    assert client.is_complete("open you") is False


def test_timeout_exception_degrades() -> None:
    import httpx

    client = _client(httpx.ReadTimeout("timed out"))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


@pytest.mark.parametrize(
    "payload",
    [
        None,  # not JSON at all
        "ok",  # non-object JSON
        {},  # 200 with no answers map
        {"answers": {}},  # answers map missing both questions
        {"answers": {"interrupt": {"type": "choice", "choice": 42}}},  # wrong type
        {"answers": {"complete": {"type": "score", "score": 1.0}}},  # question mismatch
        {"answers": {"complete": {"type": "noul", "noul": float("nan")}}},
        {"answers": {"complete": {"type": "noul", "noul": 1.5}}},  # out of range
    ],
)
def test_corrupt_or_empty_bodies_degrade(payload) -> None:
    client = _client(FakeResponse(200, payload))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


def test_missing_answer_for_question_degrades() -> None:
    client = _client(FakeResponse(200, {"answers": {}}))
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False


def test_degraded_reason_is_recorded_on_the_verdict() -> None:
    client = _client(_answers_response(interrupt=_choice_answer("wat")))
    verdict = client.classify_interrupt_detailed("stop")
    assert verdict.degraded is True
    assert "unknown interrupt choice" in verdict.degraded_reason


def test_degradation_is_logged(caplog) -> None:
    client = _client(FakeResponse(401, {}))
    with caplog.at_level(logging.WARNING, logger="thera.classifier.jev_client"):
        client.classify_interrupt("stop")
    assert any("HTTP 401" in record.message for record in caplog.records)


def test_key_missing_degrades_not_raises(monkeypatch) -> None:
    """No key is an auth-shaped failure: same best-effort semantics."""
    _clear_env(monkeypatch)
    client = _client(
        _answers_response(interrupt=_choice_answer("abort")), api_key=""
    )
    assert client.classify_interrupt("stop") is InterruptLabel.IGNORE
    assert client.is_complete("open you") is False
    verdict = client.classify_interrupt_detailed("stop")
    assert "TYPESAFE_API_KEY is not set" in verdict.degraded_reason


def test_env_key_used_when_constructor_arg_absent(monkeypatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("TYPESAFE_API_KEY", "env-key")
    http = FakeHttpClient(_answers_response(interrupt=_choice_answer("ignore")))
    client = JevClassifierClient(
        http_client=http, clock=FakeClock(), api_key=None
    )
    client.classify_interrupt("hello")
    assert http.calls[0]["headers"]["Authorization"] == "Bearer env-key"


def test_env_model_and_url_overrides(monkeypatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("TYPESAFE_MODEL", "jev-1.13.0")
    monkeypatch.setenv("TYPESAFE_URL", "https://example.test/v1/systemone")
    http = FakeHttpClient(_answers_response(interrupt=_choice_answer("abort")))
    client = JevClassifierClient(
        http_client=http, clock=FakeClock(), api_key="k"
    )
    client.classify_interrupt("stop")
    assert http.calls[0]["url"] == "https://example.test/v1/systemone"
    assert http.calls[0]["json"]["model"] == "jev-1.13.0"


# --------------------------------------------------------------------------
# Threshold semantics for is_complete
# --------------------------------------------------------------------------


def test_threshold_meaning_probability_at_threshold_is_complete() -> None:
    client = _client(_answers_response(complete=_noul_answer(0.8)), completeness_threshold=0.8)
    assert client.is_complete("open youtube") is True


def test_threshold_below_is_not_complete() -> None:
    client = _client(_answers_response(complete=_noul_answer(0.799)))
    assert client.is_complete("open you") is False


def test_custom_threshold_is_honored() -> None:
    client = _client(
        _answers_response(complete=_noul_answer(0.6)), completeness_threshold=0.5
    )
    assert client.is_complete("open youtube") is True
    verdict = client.completeness_detailed("open youtube")
    assert verdict.threshold == 0.5
    assert verdict.probability == pytest.approx(0.6)


# --------------------------------------------------------------------------
# Constructor misuse: fail loud (ValueError)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("timeout", [0, -1.0])
def test_bad_timeout_raises(timeout) -> None:
    with pytest.raises(ValueError):
        JevClassifierClient(timeout=timeout)


def test_bad_threshold_raises() -> None:
    for bad in (-0.1, 1.1, 1.5):
        with pytest.raises(ValueError):
            JevClassifierClient(completeness_threshold=bad)


def test_non_string_api_key_raises() -> None:
    with pytest.raises(ValueError):
        JevClassifierClient(api_key=123)


def test_unknown_question_key_raises_value_error() -> None:
    """Asking for a question we never defined is a call-site bug, not data."""
    client = _client(_answers_response())
    with pytest.raises(ValueError):
        client.evaluate("x", ("nosuch",))


# --------------------------------------------------------------------------
# Latency math through the injected clock
# --------------------------------------------------------------------------


def test_latency_computed_from_injected_clock() -> None:
    """Fake monotonic clock: each read advances 5ms; a call reads start+end,
    so the measured latency is deterministic."""
    http = FakeHttpClient(_answers_response(interrupt=_choice_answer("steer")))
    clock = FakeClock(step_ms=5.0)
    client = _client(http, clock=clock, api_key="k")

    verdict = client.classify_interrupt_detailed("use firefox")
    assert verdict.latency_ms == pytest.approx(5.0)  # exactly one tick apart
    assert math.isfinite(verdict.latency_ms)


def test_clock_used_from_constructor_arg() -> None:
    """An explicitly injected clock overrides the default `perf_counter`."""
    http = FakeHttpClient(_answers_response(complete=_noul_answer(0.9)))
    clock = FakeClock(step_ms=12.0)
    client = JevClassifierClient(
        http_client=http, clock=clock, api_key="k"
    )
    verdict = client.completeness_detailed("open youtube")
    assert verdict.latency_ms == pytest.approx(12.0)
