"""Groq (free-tier) classifier client — the fallback behind the frozen seam.

Ticket 23 / ADR-0007 addendum (2026-10-26): when no ``TYPESAFE_API_KEY``
resolves, Groq's free tier ``openai/gpt-oss-20b`` serves both frozen-contract
jobs from ONE POST with a single strict JSON schema — the wire shape verified
in ``docs/research/free-provider-options-2026-10-26.md`` Q1 (fetched
2026-10-26): OpenAI-compatible chat completion at
`https://api.groq.com/openai/v1/chat/completions`, `response_format` of type
`json_schema` with `strict: true`, whose constrained-decoding guarantee makes
the reply always-parseable `{"action": ..., "complete": ...}`.

Same seam, same typed output: the single strict verdict converts onto the
shared answer-map convention (ticket 17, `thera.classifier.verdicts`) and is
parsed by the same code the Jev client uses, so barge-in and endpointing
consume the identical `InterruptVerdict` / `CompletenessVerdict` they already
know. This client never invents a label or a confidence.

HONESTY (mirrored from the research doc):
  * **Confidence is uncalibrated.** A gpt-oss verdict carries no calibrated
    confidence — anything a generated field could say about its own certainty
    would be self-reported, not calibrated — so the schema deliberately omits
    a confidence field and every verdict leaves `confidence`/`probabilities`
    None. Nothing downstream may read them as calibrated (Jev's calibrated
    `confidence`/`probabilities` have no strict-JSON equivalent).
  * **Latency is unverified** until a real `GROQ_API_KEY` runs
    `backend/scripts/classifier_probe.py --provider groq` (p50/p99). No
    number here is a measurement.
  * **Free-tier ceilings are tight** (30 RPM / ~1K RPD per the rates page
    fetched 2026-10-26, plan-tab ambiguous in the source): the RPD ceiling
    argues for event-driven calls, not per-chunk endpointing polling.

Degradation contract — identical to the Jev client's (the classifier only
accelerates, never gates): missing key, HTTP 4xx/5xx, transport exception,
timeout, non-JSON body, missing/empty choices, unparsable completion
content, unknown action — every failure returns the neutral safe default
(`InterruptLabel.IGNORE`, or `False` for completeness, which defers
endpointing to the VAD floor) and logs a labelled reason. Nothing here ever
raises into app paths. The only fail-loud paths are constructor misuse and
an unknown question key passed to `evaluate()` (a call-site bug, ValueError);
the contract methods pass fixed keys and never raise.

The HTTP client and the clock are injectable, so tests never touch the
network and latency math is deterministic.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

import msgspec

from thera.classifier.jev_client import DEFAULT_CLASSIFIER_TIMEOUT_S
from thera.classifier.verdicts import (
    COMPLETE_QUESTION,
    DEFAULT_COMPLETENESS_THRESHOLD,
    INTERRUPT_QUESTION,
    CompletenessVerdict,
    InterruptVerdict,
    parse_completeness_answer,
    parse_interrupt_answer,
    require_shared_client_options,
)
from thera.contracts import InterruptLabel
from thera.latency import emit_latency

logger = logging.getLogger(__name__)

#: Free-tier fallback endpoint (OpenAI-compatible; research doc, fetched
#: 2026-10-26). The completions path is joined onto this base.
DEFAULT_GROQ_URL = "https://api.groq.com/openai/v1"
COMPLETIONS_PATH = "/chat/completions"

#: Research-doc pinning: strict-capable `openai/gpt-oss-20b` on the free plan
#: (verified against console.groq.com 2026-10-26).
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"

#: Ticket-23 env names (provider-namespaced like `TYPESAFE_*`/`NEBIUS_*`).
ENV_API_KEY = "GROQ_API_KEY"
ENV_MODEL = "GROQ_CLASSIFIER_MODEL"
ENV_URL = "GROQ_CLASSIFIER_URL"


class _Verdict(msgspec.Struct, frozen=True):
    """The strict `thera_verdict` schema object the single POST returns.

    `action` stays a `str` (not `Literal[...]`): an out-of-enum action from a
    malformed/untrusted response is *data to label*, not a parse crash — the
    shared parser degrades it to IGNORE with the pinned unknown-choice reason.
    """

    action: str
    complete: bool


class _GroqMessage(msgspec.Struct, frozen=True):
    content: str | None = None


class _GroqChoice(msgspec.Struct, frozen=True):
    message: _GroqMessage | None = None


class _GroqChatCompletion(msgspec.Struct, frozen=True):
    """Schema type for the OpenAI-compatible response body (B2 / ADR-0008):
    the single parsing authority at this trust boundary. Extra fields the
    vendor adds (usage, ids) are ignored by the struct, not trusted."""

    choices: list[_GroqChoice]


#: The ONE strict schema covering both frozen-contract jobs — exactly the
#: research doc's verified curl body (fetched 2026-10-26). The `action` enum
#: must equal the frozen `InterruptLabel` value set (`amend` stays absent);
#: all fields required + `additionalProperties: false` per strict mode.
#: A plain dict, not a frozen mapping: the real httpx transport serializes
#: `json=` with json.dumps, which cannot encode a MappingProxyType.
_VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["abort", "steer", "enqueue", "ignore"],
        },
        "complete": {"type": "boolean"},
    },
    "required": ["action", "complete"],
    "additionalProperties": False,
}

#: System prompt from the research doc's verified curl (verbatim framing).
_SYSTEM_PROMPT = (
    "You classify a spoken utterance against a running desktop task.\n"
    "action: abort (cancel in-flight task), steer (redirect/tweak the "
    "running task), enqueue (queue for after the task), ignore "
    "(backchat/not directed at the task).\n"
    "complete: is the utterance a self-contained finished instruction (true) "
    "or trailing mid-thought (false)?"
)


class _HttpClient(Protocol):
    """The only piece of httpx we rely on — same keyword-only `post` shape
    the Jev client's protocol declares, so one injected fake satisfies both."""

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
    ) -> Any: ...


class GroqClassifierClient:
    """Free-tier fallback classifier behind the frozen `ClassifierClient`."""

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
        require_shared_client_options(timeout, completeness_threshold, api_key)

        self.api_key = api_key if api_key is not None else os.getenv(ENV_API_KEY, "")
        self.url = url if url is not None else os.getenv(ENV_URL, DEFAULT_GROQ_URL)
        self.model = (
            model if model is not None else os.getenv(ENV_MODEL, DEFAULT_GROQ_MODEL)
        )
        self.timeout = float(timeout)
        self.completeness_threshold = float(completeness_threshold)
        self._clock = clock
        self._http = http_client if http_client is not None else self._build_transport()

    def _build_transport(self) -> _HttpClient:
        """Real transport, built *after* constructor validation so the
        validated `timeout` param actually reaches httpx."""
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
        verdict = parse_interrupt_answer(
            answers.get(INTERRUPT_QUESTION), answers.reason, answers.latency_ms
        )
        emit_latency(
            "classifier_interrupt", ms=verdict.latency_ms,
            degraded=verdict.degraded, choice=verdict.choice,
        )
        return verdict

    def completeness_detailed(self, partial_transcript: str) -> CompletenessVerdict:
        """Same call as `is_complete`, plus the converted probability."""
        answers = self._evaluate(partial_transcript, (COMPLETE_QUESTION,))
        verdict = parse_completeness_answer(
            answers.get(COMPLETE_QUESTION),
            answers.reason,
            answers.latency_ms,
            self.completeness_threshold,
        )
        emit_latency(
            "classifier_complete", ms=verdict.latency_ms,
            degraded=verdict.degraded, probability=verdict.probability,
        )
        return verdict

    def evaluate(
        self,
        transcript: str,
        question_keys: tuple[str, ...] = (INTERRUPT_QUESTION, COMPLETE_QUESTION),
    ) -> Mapping[str, Any]:
        """Both verdicts over one utterance in ONE POST — the ADR-0007
        addendum's correction of the stale "two prompts in practice" claim.

        The single strict `thera_verdict` schema carries `action` AND
        `complete`, so an evaluation can never need a second round trip.
        Returns the raw answers map (empty on any degradation), in the same
        convention the Jev client's `evaluate` returns.

        Raises ValueError only for an unknown question key — a call-site
        bug, never a data/degradation path.
        """
        return self._evaluate(transcript, question_keys).raw_answers()

    # -- internals -----------------------------------------------------------

    @dataclass(frozen=True)
    class _Evaluation:
        """Verdict of one POST plus why the whole call degraded, if it did."""

        per_question: Mapping[str, Any]
        reason: str | None = None
        latency_ms: float = 0.0

        def get(self, key: str) -> Any:
            return self.per_question.get(key)

        def raw_answers(self) -> Mapping[str, Any]:
            return dict(self.per_question)

    def _evaluate(self, transcript: str, question_keys: tuple[str, ...]) -> "GroqClassifierClient._Evaluation":
        """One HTTPS POST per evaluation: request -> response -> parse, the
        latency window covering the whole boundary like the Jev client's.

        Degrades, never raises, for *data and transport* failures. The one
        exception that can escape is ValueError for an unknown question key
        (raised before the network) — reachable only via `evaluate()` with
        unchecked keys; the contract methods pass fixed keys, so they never
        raise.
        """
        for key in question_keys:
            if key not in (INTERRUPT_QUESTION, COMPLETE_QUESTION):
                raise ValueError(f"unknown question key {key!r}")

        if not self.api_key:
            reason = f"{ENV_API_KEY} is not set; classifier cannot call Groq"
            logger.warning(reason)
            return GroqClassifierClient._Evaluation({}, reason)

        # One POST covering both jobs: the same single strict schema goes out
        # regardless of how many question keys the caller unpacks — the
        # response json may as well carry both fields.
        request_body = {
            "model": self.model,
            "reasoning_effort": "low",
            "temperature": 0,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                # Jev-parity, deliberate: the research doc's Q1 curl
                # (docs/research/free-provider-options-2026-10-26.md)
                # prefixed the task context — "EXECUTING: <task>\nUTTERANCE:
                # …" — but no task-state seam exists yet to feed it honestly,
                # so this client sends the utterance only. Revisit when a
                # task-state seam exists; this is a decision, not an omission.
                {"role": "user", "content": f"UTTERANCE: {transcript}"},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "thera_verdict",
                    "strict": True,
                    "schema": _VERDICT_SCHEMA,
                },
            },
        }

        start = self._clock()
        try:
            response = self._http.post(
                f"{self.url}{COMPLETIONS_PATH}",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=request_body,
            )
        except Exception as exc:  # timeout, network, transport — all degrade
            reason = f"classifier request failed: {exc}"
            logger.warning(reason)
            return GroqClassifierClient._Evaluation(
                {}, reason, (self._clock() - start) * 1000.0
            )

        status = getattr(response, "status_code", 200)
        if status >= 400:
            latency_ms = (self._clock() - start) * 1000.0
            reason = f"classifier returned HTTP {status}"
            logger.warning(reason)
            return GroqClassifierClient._Evaluation({}, reason, latency_ms)

        extracted = self._extract_verdict(response, question_keys)
        latency_ms = (self._clock() - start) * 1000.0

        if isinstance(extracted, str):  # corrupt payload reason
            logger.warning(extracted)
            return GroqClassifierClient._Evaluation({}, extracted, latency_ms)

        return GroqClassifierClient._Evaluation(extracted, None, latency_ms)

    @staticmethod
    def _extract_verdict(
        response: Any, question_keys: tuple[str, ...]
    ) -> Mapping[str, Any] | str:
        """Pull the strict-schema verdict out of the OpenAI-compatible reply
        and convert it onto the shared answer-map convention, scoped to the
        requested question keys.

        Returns the answers map, or a reason string when the body is
        corrupt/missing data (degrade, never raise). The schema type
        :class:`_GroqChatCompletion` is the single parsing authority at this
        trust boundary (B2/ADR-0008); a failure there maps onto a labelled
        degradation, never a fabricated verdict.
        """
        try:
            payload = response.json()
        except Exception as exc:
            return f"classifier response is not valid JSON: {exc}"
        try:
            parsed = msgspec.convert(payload, _GroqChatCompletion)
        except (msgspec.ValidationError, msgspec.DecodeError):
            if not isinstance(payload, dict):
                return (
                    f"classifier response is not a JSON object: "
                    f"{type(payload).__name__}"
                )
            # A 200 without a `choices` list is a vendor-side contract break;
            # the OpenAI-compatible shape always carries it. When `choices`
            # exists but a member lacks the required shape that is a different
            # break — say which, so a reader diffing the wire against this
            # parser is not told `choices` was missing when it was there.
            if "choices" in payload:
                payload_choices = payload["choices"]
                if isinstance(payload_choices, list):
                    return "classifier response 'choices[0]' is malformed"
                return (
                    "classifier response 'choices' is not a list: "
                    f"{type(payload_choices).__name__}"
                )
            return "classifier response missing 'choices' list"

        if not parsed.choices:
            return "classifier response has no completion choices"
        first = parsed.choices[0]
        content = first.message.content if first.message is not None else None
        if content is None:
            return "classifier response carries no completion message content"

        try:
            verdict = msgspec.json.decode(content, type=_Verdict)
        except msgspec.DecodeError:
            return "classifier completion is not a valid thera_verdict object"

        # Lossless conversion onto the shared answer map (ticket 17). The
        # strict boolean becomes the matching probability extreme — 1.0/0.0 —
        # so NO intermediate self-reported confidence is invented; unknown
        # actions flow through the shared parser's labelled degrade.
        answers: dict[str, Any] = {}
        if INTERRUPT_QUESTION in question_keys:
            answers[INTERRUPT_QUESTION] = {
                "type": "choice",
                "choice": verdict.action,
            }
        if COMPLETE_QUESTION in question_keys:
            answers[COMPLETE_QUESTION] = {
                "type": "noul",
                "noul": 1.0 if verdict.complete else 0.0,
            }
        return answers
