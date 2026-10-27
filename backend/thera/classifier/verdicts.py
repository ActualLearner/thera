"""Shared classifier verdict types and the common answer-map parsing.

Ticket 17 established the in-repo **answer-map convention** every classifier
client converts its vendor wire shape onto before parsing: answers keyed by
question id (``interrupt`` / ``complete``), each answer an object carrying its
vendor ``type`` plus the value fields (``choice`` / ``noul`` with optional
calibrated ``confidence`` / ``probabilities``). Ticket 23 adds the second
concrete client (Groq), so this shared slice moves out of the Jev module:
both clients emit the *identical* typed output the pipeline consumes
(:class:`InterruptVerdict` / :class:`CompletenessVerdict` — barge-in
isinstance-checks the former), degrade with the same pinned reasons (A7:
the wording below is test-pinned and must not drift through a refactor), and
share the strict constructor-misuse guards (A4).

Degradation contract (ADR-0007: the classifier only accelerates, never
gates): every data failure — unknown label, missing/corrupt answer — returns
the neutral safe default (`InterruptLabel.IGNORE`, or `False` for
completeness, which defers endpointing to the VAD floor) with a logged,
labelled reason. Nothing is ever invented.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Mapping

from thera.contracts import InterruptLabel

logger = logging.getLogger(__name__)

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


def require_shared_client_options(
    timeout: Any, completeness_threshold: Any, api_key: Any
) -> None:
    """The strict constructor guards every classifier client shares (A4):
    misuse is a call-site bug, so it fails loud; data never goes near here."""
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


def _warn(reason: str) -> None:
    logger.warning("classifier degraded: %s", reason)


def parse_interrupt_answer(
    answer: Any, evaluation_reason: str | None, latency_ms: float
) -> InterruptVerdict:
    """Typed interrupt verdict from one packed answer (or its degradation)."""
    if evaluation_reason is not None:
        return InterruptVerdict(
            label=InterruptLabel.IGNORE,
            latency_ms=latency_ms,
            degraded_reason=evaluation_reason,
        )
    # Corrupt or absent answer for this question → claim nothing: IGNORE.
    if not isinstance(answer, dict):
        reason = f"answer for '{INTERRUPT_QUESTION}' missing or not an object"
        _warn(reason)
        return InterruptVerdict(
            InterruptLabel.IGNORE, latency_ms, degraded_reason=reason
        )

    if answer.get("type") != "choice":
        reason = (
            f"answer for '{INTERRUPT_QUESTION}' has unexpected type "
            f"{answer.get('type')!r}"
        )
        _warn(reason)
        return InterruptVerdict(
            InterruptLabel.IGNORE, latency_ms, degraded_reason=reason
        )

    choice = answer.get("choice")
    if not isinstance(choice, str) or choice not in {label.value for label in InterruptLabel}:
        reason = f"unknown interrupt choice {choice!r}"
        _warn(reason)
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


def parse_completeness_answer(
    answer: Any,
    evaluation_reason: str | None,
    latency_ms: float,
    threshold: float,
) -> CompletenessVerdict:
    """Typed completeness verdict from one packed answer (or its degradation)."""
    if evaluation_reason is not None:
        return CompletenessVerdict(
            complete=False,
            latency_ms=latency_ms,
            degraded_reason=evaluation_reason,
        )
    if not isinstance(answer, dict):
        reason = f"answer for '{COMPLETE_QUESTION}' missing or not an object"
        _warn(reason)
        return CompletenessVerdict(
            False, latency_ms=latency_ms, degraded_reason=reason
        )

    if answer.get("type") != "noul":
        reason = (
            f"answer for '{COMPLETE_QUESTION}' has unexpected type "
            f"{answer.get('type')!r}"
        )
        _warn(reason)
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
        _warn(reason)
        return CompletenessVerdict(
            False, latency_ms=latency_ms, degraded_reason=reason
        )

    return CompletenessVerdict(
        complete=float(noul) >= threshold,
        latency_ms=latency_ms,
        probability=float(noul),
        threshold=threshold,
    )
