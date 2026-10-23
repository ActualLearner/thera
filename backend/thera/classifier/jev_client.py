"""Jev (TypeSafe System-One) client — the hosted ClassifierClient.

Handles both frozen-contract jobs over `POST https://api.typesafe.ai/v1/systemone`:

  * `classify_interrupt` — one `choice` question with criteria
    `abort / steer / enqueue / ignore` (ADR-0007; `amend` is deliberately
    absent, `steer` covers it).
  * `is_complete` — one `noul` boolean question, thresholded into a plain bool
    for the endpointing accelerator (ticket 09).

Wire format is verified against the official API reference
(https://docs.typesafe.ai/api, fetched 2026-10-17): the request body is
`{state, model, questions: {<id>: Question}}` and the response body is
`{model, answers: {<id>: Answer}, usage}` — answers come back under the same
question ids we send. The wrapper key is **`answers`**, and a `noul` answer
carries only `{type, noul}` (no per-answer confidence; choice answers carry
`choice`, `probabilities`, `confidence`).

HONESTY NOTE: real-target p50/p99 are **unverified until a real
TYPESAFE_API_KEY is used** — the vendor claims 70-500ms typical and a
third-party voice-agent benchmark saw ~150ms, but nothing here has been
measured against the live endpoint (no key on this machine). Run
`backend/scripts/classifier_probe.py` with a key before trusting the <100ms
target.

Degradation contract (ADR-0007: the classifier only accelerates, never gates):
every failure mode — missing key, auth error, HTTP 4xx/5xx, timeout, network
error, corrupt/unparseable body, unknown label — returns the neutral *safe*
default (`InterruptLabel.IGNORE`, or `False` for completeness, which defers
endpointing to the VAD floor) and logs the reason. Nothing here ever raises
into app paths. The only fail-loud paths are constructor misuse and an
unknown question key passed to `evaluate()` (a call-site bug, ValueError);
the contract methods pass fixed keys and never raise.

The HTTP client and the clock are injectable, so tests never touch the
network and latency math is deterministic.
"""

from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

import msgspec

from thera.contracts import InterruptLabel
from thera.latency import emit_latency

logger = logging.getLogger(__name__)

#: Conservative hard cap. The classifier's target latency is <100ms typical
#: (per-call), but its *contractual* role is accelerator-only: endpointing
#: falls back to the VAD floor (~400ms silence) regardless, and a late
#: interrupt label degrades to `ignore` at the consumer. 2s bounds the worst
#: case so no consumer path can ever stall behind this call.
DEFAULT_CLASSIFIER_TIMEOUT_S = 2.0

#: Default vendor endpoint (official API reference). Override only in tests
#: or if TypeSafe publishes a different route.
DEFAULT_TYPESAFE_URL = "https://api.typesafe.ai/v1/systemone"

#: `jev-latest` until thresholds are tuned, per ADR-0007; pin to `jev-1.13.0`
#: once the dispatch-confidence threshold is calibrated against real data.
DEFAULT_TYPESAFE_MODEL = "jev-latest"

#: Key name used by TypeSafe. NEBIUS_API_KEY is deliberately *not* a fallback
#: here: Jev is not a Nebius product (ADR-0007 records this as a deliberate
#: criteria-over-sentiment call), and coupling the endpoint to a Nebius env
#: var would imply sponsor infrastructure that does not serve it.
ENV_API_KEY = "TYPESAFE_API_KEY"
ENV_MODEL = "TYPESAFE_MODEL"
ENV_URL = "TYPESAFE_URL"

#: Question ids we name in the request; answers come back under these keys.
INTERRUPT_QUESTION = "interrupt"
COMPLETE_QUESTION = "complete"

#: Minimum `noul` probability before `is_complete` reports True. Chosen high
#: on purpose: a premature "complete" ends the user's turn mid-thought, which
#: is a worse failure than never accelerating (the VAD floor always fires
#: eventually). 0.8 says "report complete only when the model is clearly
#: sure"; the exact constant is provisional until p50/p99 + threshold
#: behaviour are measured with a real key (probe script).
DEFAULT_COMPLETENESS_THRESHOLD = 0.8


@dataclass(frozen=True)
class InterruptVerdict:
    """Raw answer behind `classify_interrupt`, for tickets 09/10 and the probe.

    `label` is the degraded-safe `IGNORE` whenever `degraded_reason` is set.
    """

    label: InterruptLabel
    latency_ms: float = 0.0
    choice: str | None = None
    probabilities: Mapping[str, float] | None = None
    confidence: float | None = None
    degraded_reason: str | None = None

    @property
    def degraded(self) -> bool:
        return self.degraded_reason is not None


@dataclass(frozen=True)
class CompletenessVerdict:
    """Raw answer behind `is_complete`, for the ticket-09 seam and the probe.

    `complete` is the thresholded bool the frozen contract wants; `probability`
    is the raw `noul` value so callers can apply their own (tuned) threshold.
    """

    complete: bool
    latency_ms: float = 0.0
    probability: float | None = None
    threshold: float = DEFAULT_COMPLETENESS_THRESHOLD
    degraded_reason: str | None = None

    @property
    def degraded(self) -> bool:
        return self.degraded_reason is not None


class _TypesafeResponse(msgspec.Struct, frozen=True):
    """Schema type for the documented TypeSafe response body (B2 / ADR-0008).

    The wire shape per the official API reference (fetched 2026-10-17) is
    ``{model, answers: {<id>: Answer}, usage}``. This struct validates the one
    thing the boundary guarantees — a JSON object carrying an ``answers``
    object keyed by question id. Per-question answer *contents* stay with the
    per-question validators, whose ``degraded_reason`` wording is test-pinned:
    ADR-0008 §2 forbids a boundary conversion from rewriting those strings.
    """

    answers: dict[str, Any]


class _HttpClient(Protocol):
    """The only piece of httpx we rely on — one `post` with the keyword args
    we actually send (keyword-only, matching httpx's real signature so the
    default transport satisfies the protocol without a cast)."""

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
    ) -> Any: ...


class JevClassifierClient:
    """Hosted classifier behind the frozen `ClassifierClient` contract."""

    def __init__(
        self,
        api_key: str | None = None,
        url: str | None = None,
        model: str | None = None,
        http_client: _HttpClient | None = None,
        timeout: float = DEFAULT_CLASSIFIER_TIMEOUT_S,
        completeness_threshold: float = DEFAULT_COMPLETENESS_THRESHOLD,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        # -- Constructor misuse is the one fail-loud path (ValueError) -------
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
            raise ValueError(f"timeout must be a number, got {type(timeout).__name__}")
        if timeout <= 0:
            raise ValueError(f"timeout must be > 0, got {timeout!r}")
        if not isinstance(completeness_threshold, (int, float)) or isinstance(
            completeness_threshold, bool
        ):
            raise ValueError(
                "completeness_threshold must be a number, "
                f"got {type(completeness_threshold).__name__}"
            )
        if not 0.0 <= completeness_threshold <= 1.0:
            raise ValueError(
                f"completeness_threshold must be within [0, 1], "
                f"got {completeness_threshold!r}"
            )
        if api_key is not None and not isinstance(api_key, str):
            raise ValueError(f"api_key must be a string, got {type(api_key).__name__}")

        self.api_key = api_key if api_key is not None else os.getenv(ENV_API_KEY, "")
        self.url = (
            url if url is not None else os.getenv(ENV_URL, DEFAULT_TYPESAFE_URL)
        )
        self.model = (
            model if model is not None else os.getenv(ENV_MODEL, DEFAULT_TYPESAFE_MODEL)
        )
        self.timeout = float(timeout)
        self.completeness_threshold = float(completeness_threshold)
        self._clock = clock
        self._http = http_client if http_client is not None else self._build_transport()

    def _build_transport(self) -> _HttpClient:
        """Real transport. Built *after* constructor validation, so the
        validated `timeout` param actually reaches httpx (round-1 review MED:
        it previously hardcoded the default, making the knob dead)."""
        import httpx

        return httpx.Client(timeout=self.timeout)

    # -- Frozen contract ----------------------------------------------------

    def classify_interrupt(self, transcript: str) -> InterruptLabel:
        """Contract method: degrade to `IGNORE` on anything unexpected."""
        return self.classify_interrupt_detailed(transcript).label

    def is_complete(self, partial_transcript: str) -> bool:
        """Contract method: degrade to `False` (VAD floor governs) on failure."""
        return self.completeness_detailed(partial_transcript).complete

    # -- Rich seams for tickets 09/10 and the latency probe ------------------

    def classify_interrupt_detailed(self, transcript: str) -> InterruptVerdict:
        """Same call as `classify_interrupt`, plus the raw answer fields."""
        answers = self._evaluate(transcript, (INTERRUPT_QUESTION,))
        verdict = self._parse_interrupt(
            answers.get(INTERRUPT_QUESTION), answers.reason, answers.latency_ms
        )
        emit_latency(
            "classifier_interrupt", ms=verdict.latency_ms,
            degraded=verdict.degraded, choice=verdict.choice,
        )
        return verdict

    def completeness_detailed(self, partial_transcript: str) -> CompletenessVerdict:
        """Same call as `is_complete`, plus the raw `noul` probability."""
        answers = self._evaluate(partial_transcript, (COMPLETE_QUESTION,))
        verdict = self._parse_completeness(
            answers.get(COMPLETE_QUESTION), answers.reason, answers.latency_ms
        )
        emit_latency(
            "classifier_complete", ms=verdict.latency_ms,
            degraded=verdict.degraded, probability=verdict.probability,
        )
        return verdict

    def evaluate(
        self, transcript: str, question_keys: tuple[str, ...] = (INTERRUPT_QUESTION, COMPLETE_QUESTION)
    ) -> Mapping[str, Any]:
        """Packed evaluation: both questions over the same state in one POST.

        ADR-0007: parallel question evaluation adds almost no latency, so a
        call site that wants both answers at once packs them into one request
        instead of two round trips. Returns the raw answers map (empty on
        any degradation).

        Raises ValueError only for an unknown question key — a call-site bug,
        never a data/degradation path. The frozen contract methods never
        raise: they pass fixed question keys and degrade.
        """
        return self._evaluate(transcript, question_keys).raw_answers()

    # -- internals -----------------------------------------------------------

    @dataclass(frozen=True)
    class _Evaluation:
        """Answers of one POST plus why the whole call degraded, if it did."""

        per_question: Mapping[str, Any]
        reason: str | None = None
        latency_ms: float = 0.0

        def get(self, key: str) -> Any:
            return self.per_question.get(key)

        def raw_answers(self) -> Mapping[str, Any]:
            return dict(self.per_question)

    def _evaluate(self, state: str, question_keys: tuple[str, ...]) -> "JevClassifierClient._Evaluation":
        """One HTTPS POST: request -> response -> JSON parse, latency covering
        the whole window (round-1 review LOW 3 — the boundary now matches the
        probe's `evaluate()` wall time).

        Degrades, never raises, for *data and transport* failures: missing
        key, transport exception, HTTP 4xx/5xx, unparseable body. The one
        exception that can escape is ValueError for an unknown question key
        (raised by `_question` before the network) — reachable only via
        `evaluate()` with unchecked keys; the contract methods pass fixed
        keys, so they never raise.
        """
        if not self.api_key:
            reason = f"{ENV_API_KEY} is not set; classifier cannot call TypeSafe"
            logger.warning(reason)
            return JevClassifierClient._Evaluation({}, reason)

        request_body = {
            "state": state,
            "model": self.model,
            "questions": {key: self._question(key) for key in question_keys},
        }

        start = self._clock()
        try:
            response = self._http.post(
                self.url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=request_body,
            )
        except Exception as exc:  # timeout, network, transport — all degrade
            reason = f"classifier request failed: {exc}"
            logger.warning(reason)
            return JevClassifierClient._Evaluation(
                {}, reason, (self._clock() - start) * 1000.0
            )

        status = getattr(response, "status_code", 200)
        if status >= 400:
            # Degrade before any parse; nothing further to include in the
            # measured window.
            latency_ms = (self._clock() - start) * 1000.0
            reason = f"classifier returned HTTP {status}"
            logger.warning(reason)
            return JevClassifierClient._Evaluation({}, reason, latency_ms)

        # The measured window includes the response parse, not just the POST,
        # so client-emitted latency records and the probe's `evaluate()` wall
        # time measure the same boundary (round-1 review LOW 3).
        answers = self._extract_answers(response)
        latency_ms = (self._clock() - start) * 1000.0

        if isinstance(answers, str):  # corrupt payload reason
            logger.warning(answers)
            return JevClassifierClient._Evaluation({}, answers, latency_ms)

        return JevClassifierClient._Evaluation(answers, None, latency_ms)

    @classmethod
    def _question(cls, key: str) -> dict:
        """Typed question definitions per ADR-0007 (criteria are free-form)."""
        if key == INTERRUPT_QUESTION:
            return {
                "type": "choice",
                "instructions": (
                    "The user spoke while Thera was executing a task. "
                    "Classify what this utterance does to the running task."
                ),
                "criteria": {
                    "abort": (
                        "Cancel the in-flight task immediately (e.g. 'stop', "
                        "'never mind', 'leave it', 'abort')"
                    ),
                    "steer": (
                        "Redirect or tweak the current task mid-flight "
                        "(e.g. 'actually do X instead', 'use Firefox instead'). "
                        "Any correction to the running task lands here."
                    ),
                    "enqueue": (
                        "Queue work for after the task completes "
                        "(e.g. 'when you're done, open X', 'after that do Y')"
                    ),
                    "ignore": (
                        "Not directed at the running task — backchat, "
                        "commentary, or speech to someone else"
                    ),
                },
            }
        if key == COMPLETE_QUESTION:
            return {
                "type": "noul",
                "instructions": (
                    "Is this partial transcript a complete spoken thought, i.e. "
                    "would it stand alone as a finished instruction or remark?"
                ),
                "criteria": {
                    "true": (
                        "The utterance is self-contained and done — a complete "
                        "request or statement"
                    ),
                    "false": (
                        "The utterance trails off mid-thought; more speech is "
                        "expected to follow"
                    ),
                },
            }
        raise ValueError(f"unknown question key {key!r}")  # call-site bug, not data

    @staticmethod
    def _extract_answers(response: Any) -> Mapping[str, Any] | str:
        """Pull the `answers` map out of the documented response shape.

        Returns the map, or a reason string when the body is corrupt/missing
        data (degrade, never raise). The schema type :class:`_TypesafeResponse`
        is the single parsing authority at this trust boundary (B2/ADR-0008):
        every structural failure maps onto the same labelled degradation the
        isinstance chain produced — the wording is preserved verbatim.
        """
        try:
            payload = response.json()
        except Exception as exc:
            return f"classifier response is not valid JSON: {exc}"
        try:
            parsed = msgspec.convert(payload, _TypesafeResponse)
        except (msgspec.ValidationError, msgspec.DecodeError):
            if not isinstance(payload, dict):
                return (
                    f"classifier response is not a JSON object: "
                    f"{type(payload).__name__}"
                )
            # A 200 without an `answers` object is a vendor-side contract
            # break; the official shape always carries it.
            return "classifier response missing 'answers' map"
        return parsed.answers

    def _parse_interrupt(
        self, answer: Any, evaluation_reason: str | None, latency_ms: float
    ) -> InterruptVerdict:
        if evaluation_reason is not None:
            return InterruptVerdict(
                label=InterruptLabel.IGNORE,
                latency_ms=latency_ms,
                degraded_reason=evaluation_reason,
            )
        # Corrupt or absent answer for this question → claim nothing: IGNORE.
        if not isinstance(answer, dict):
            reason = f"answer for '{INTERRUPT_QUESTION}' missing or not an object"
            self._warn(reason)
            return InterruptVerdict(
                InterruptLabel.IGNORE, latency_ms, degraded_reason=reason
            )

        if answer.get("type") != "choice":
            reason = (
                f"answer for '{INTERRUPT_QUESTION}' has unexpected type "
                f"{answer.get('type')!r}"
            )
            self._warn(reason)
            return InterruptVerdict(
                InterruptLabel.IGNORE, latency_ms, degraded_reason=reason
            )

        choice = answer.get("choice")
        if not isinstance(choice, str) or choice not in {label.value for label in InterruptLabel}:
            reason = f"unknown interrupt choice {choice!r}"
            self._warn(reason)
            return InterruptVerdict(
                InterruptLabel.IGNORE, latency_ms, degraded_reason=reason
            )

        probabilities = answer.get("probabilities")
        confidence = answer.get("confidence")
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            confidence = None
        if not isinstance(probabilities, dict):
            probabilities = None
        return InterruptVerdict(
            label=InterruptLabel(choice),
            latency_ms=latency_ms,
            choice=choice,
            probabilities=probabilities,
            confidence=confidence,
        )

    def _parse_completeness(
        self, answer: Any, evaluation_reason: str | None, latency_ms: float
    ) -> CompletenessVerdict:
        if evaluation_reason is not None:
            return CompletenessVerdict(
                complete=False,
                latency_ms=latency_ms,
                degraded_reason=evaluation_reason,
            )
        if not isinstance(answer, dict):
            reason = f"answer for '{COMPLETE_QUESTION}' missing or not an object"
            self._warn(reason)
            return CompletenessVerdict(
                False, latency_ms=latency_ms, degraded_reason=reason
            )

        if answer.get("type") != "noul":
            reason = (
                f"answer for '{COMPLETE_QUESTION}' has unexpected type "
                f"{answer.get('type')!r}"
            )
            self._warn(reason)
            return CompletenessVerdict(
                False, latency_ms=latency_ms, degraded_reason=reason
            )

        noul = answer.get("noul")
        if (
            not isinstance(noul, (int, float))
            or isinstance(noul, bool)
            or not math.isfinite(noul)
            or not 0.0 <= noul <= 1.0
        ):
            reason = f"answer for '{COMPLETE_QUESTION}' has invalid noul {noul!r}"
            self._warn(reason)
            return CompletenessVerdict(
                False, latency_ms=latency_ms, degraded_reason=reason
            )

        return CompletenessVerdict(
            complete=float(noul) >= self.completeness_threshold,
            latency_ms=latency_ms,
            probability=float(noul),
            threshold=self.completeness_threshold,
        )

    @staticmethod
    def _warn(reason: str) -> None:
        logger.warning("classifier degraded: %s", reason)
