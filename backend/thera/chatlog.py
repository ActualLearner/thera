"""Chat log — the addressable record stream behind the HUD chat surface.

The HUD chat is also the audit log: one chronological stream of **records, not
prose**. Every record carries an ``id``, an epoch-seconds ``timestamp`` and a
``kind``, so a later correction surface can point at the exact record it wants
to amend. This ticket builds the stream; the correction surface does not exist
yet.

The stream is produced where the decisions happen — :class:`~thera.execution.
pipeline.Pipeline` — from the values it already has (``ActionSequence``,
``StepResult``, its own verdict). Four variants make up the closed union:

* :class:`TranscriptRecord` — what the user said.
* :class:`PlanRecord` — the agent's response: rationale, confidence, steps.
* :class:`ActionRecord` — one **completed** step and its structured outcome.
* :class:`VerdictRecord` — how the turn ended (success, or the honest detail).
* :class:`VisionRecord` — the Vision Gate's decision/active state (ticket 14),
  so the HUD can show the ``👁 Vision`` indicator and the optional popup.

New variants are added to the union and every ``match`` over it must stay
exhaustive (:func:`record_to_wire` ends in ``assert_never`` — B3/B5).

Storage scope: :class:`ChatLog` keeps its records in memory for the life of the
process and appends through an optional sink (the sidecar's stdout frame
writer). It is **not** a second on-disk store: episodes.db remains the durable
turn log. ``by_id`` is the lookup a future correction surface will use.

A sink failure is external transport trouble (closed stdout, dead shell), so it
degrades exactly like latency logging: the record stays in memory and no
exception escapes into the pipeline (A3).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Callable, ClassVar, TypeVar, assert_never

from thera.contracts import ActionSequence, Step, StepResult


class RecordKind(str, Enum):
    """Discriminator for the closed chat-record union."""

    TRANSCRIPT = "transcript"
    PLAN = "plan"
    ACTION = "action"
    VERDICT = "verdict"
    VISION = "vision"


@dataclass(frozen=True)
class ChatRecord:
    """Addressing fields every variant carries.

    ``kind`` is a ``ClassVar`` so it is not a constructor argument: the variant
    class *is* the tag, and the wire serializer writes it explicitly.
    """

    id: str
    timestamp: float
    kind: ClassVar[RecordKind]


@dataclass(frozen=True)
class TranscriptRecord(ChatRecord):
    """One committed user transcript. Blank turns never produce one."""

    text: str
    kind: ClassVar[RecordKind] = RecordKind.TRANSCRIPT


@dataclass(frozen=True)
class PlanRecord(ChatRecord):
    """The agent's plan for the turn — structured, plus its rationale."""

    rationale: str
    confidence: float
    steps: tuple[Step, ...] = ()
    kind: ClassVar[RecordKind] = RecordKind.PLAN


@dataclass(frozen=True)
class ActionRecord(ChatRecord):
    """One completed step, with everything the audit log needs to inspect it.

    ``step_index`` is 1-based, matching the HUD's progress display. The bounds
    check is a logic invariant (the pipeline and Executor agree on the step
    list), so violating it raises instead of producing a mis-numbered record.
    """

    step_index: int
    step_total: int
    step: Step
    ok: bool
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    reason: str | None = None
    kind: ClassVar[RecordKind] = RecordKind.ACTION

    def __post_init__(self) -> None:
        if self.step_total < 1 or not 1 <= self.step_index <= self.step_total:
            raise ValueError(
                "action record step_index must be within 1..step_total, "
                f"got {self.step_index}/{self.step_total}"
            )


@dataclass(frozen=True)
class VerdictRecord(ChatRecord):
    """How one turn ended. ``detail`` is the honest failure line, when any."""

    succeeded: bool
    detail: str | None = None
    kind: ClassVar[RecordKind] = RecordKind.VERDICT


@dataclass(frozen=True)
class VisionRecord(ChatRecord):
    """The Vision Gate's user-visible state (ticket 14).

    ``active`` is True while a screenshot is being captured/grounded; False
    otherwise. When False, ``reason`` carries the structured degradation tag
    (e.g. ``vision_disabled``) and ``message`` the honest user-facing line.
    ``popup`` is the backend's answer to "may the HUD raise a Vision-Needed
    popup for this record?" — the HUD renders, it does not decide.
    """

    active: bool
    message: str
    reason: str | None = None
    app: str | None = None
    popup: bool = False
    target: str | None = None
    kind: ClassVar[RecordKind] = RecordKind.VISION

    def __post_init__(self) -> None:
        # The HUD derives its indicator from `active`; a truthy string would
        # render a state the backend never decided (B5: logic, not data).
        if type(self.active) is not bool:
            raise ValueError(
                f"vision record active must be a boolean, got {type(self.active).__name__}"
            )
        if not isinstance(self.message, str):
            raise ValueError(
                f"vision record message must be a string, got {type(self.message).__name__}"
            )


#: The closed union every consumer must handle exhaustively.
AnyChatRecord = (
    TranscriptRecord | PlanRecord | ActionRecord | VerdictRecord | VisionRecord
)

#: Where the pipeline sends each record. The sidecar wires this to stdout.
RecordSink = Callable[[ChatRecord], None]

_R = TypeVar("_R", bound=ChatRecord)


class ChatLog:
    """Assigns ids/timestamps, keeps the records, and forwards to ``sink``.

    Parameters
    ----------
    sink:
        Optional transport (the sidecar frame writer). Failures are swallowed:
        the in-memory record stays available to the backend/correction surface
        and the pipeline is never interrupted by a dead transport.
    clock:
        Zero-argument epoch-seconds callable. Injected so tests are hermetic.
    id_factory:
        Zero-argument record-id callable. Defaults to a UUID4 hex string; ids
        are unique per process and never reused.
    """

    def __init__(
        self,
        sink: RecordSink | None = None,
        *,
        clock: Callable[[], float] = time.time,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self._sink = sink
        self._clock = clock
        self._id_factory = id_factory or (lambda: uuid.uuid4().hex)
        self._records: list[ChatRecord] = []

    # -- factories ---------------------------------------------------------

    def transcript(self, text: str) -> TranscriptRecord:
        """Record one committed transcript."""
        return self._add(
            TranscriptRecord(id=self._next_id(), timestamp=self._now(), text=text)
        )

    def plan(self, sequence: ActionSequence) -> PlanRecord:
        """Record the agent's structured response for the turn."""
        return self._add(
            PlanRecord(
                id=self._next_id(),
                timestamp=self._now(),
                rationale=sequence.rationale,
                confidence=sequence.confidence,
                steps=tuple(sequence.steps),
            )
        )

    def action(self, index: int, total: int, result: StepResult) -> ActionRecord:
        """Record one completed step. ``index`` is the Executor's 0-based index."""
        if not 0 <= index < total:
            raise ValueError(
                f"action index must be within 0..{total - 1}, got {index}"
            )
        return self._add(
            ActionRecord(
                id=self._next_id(),
                timestamp=self._now(),
                step_index=index + 1,
                step_total=total,
                step=result.step,
                ok=result.ok,
                exit_code=result.exit_code,
                stdout=result.stdout,
                stderr=result.stderr,
                reason=result.reason,
            )
        )

    def verdict(self, succeeded: bool, detail: str | None = None) -> VerdictRecord:
        """Record how the turn ended."""
        return self._add(
            VerdictRecord(
                id=self._next_id(),
                timestamp=self._now(),
                succeeded=succeeded,
                detail=detail,
            )
        )

    def vision(
        self,
        *,
        active: bool,
        message: str,
        reason: str | None = None,
        app: str | None = None,
        popup: bool = False,
        target: str | None = None,
    ) -> VisionRecord:
        """Record one Vision-Gate state change for the HUD indicator/popup."""
        return self._add(
            VisionRecord(
                id=self._next_id(),
                timestamp=self._now(),
                active=active,
                message=message,
                reason=reason,
                app=app,
                popup=popup,
                target=target,
            )
        )

    # -- inspection --------------------------------------------------------

    @property
    def records(self) -> tuple[ChatRecord, ...]:
        """The append-only stream, oldest record first."""
        return tuple(self._records)

    def by_id(self, record_id: str) -> ChatRecord | None:
        """The record with this id, or ``None`` — the correction-surface seam."""
        for record in self._records:
            if record.id == record_id:
                return record
        return None

    # -- internals ---------------------------------------------------------

    def _now(self) -> float:
        return float(self._clock())

    def _next_id(self) -> str:
        record_id = self._id_factory()
        if not isinstance(record_id, str) or not record_id:
            # A broken id source is a programming error: an unaddressable
            # record must never enter an audit log (B5).
            raise ValueError(f"record id must be a non-empty string, got {record_id!r}")
        return record_id

    def _add(self, record: _R) -> _R:
        self._records.append(record)
        if self._sink is not None:
            try:
                self._sink(record)
            except Exception:
                # The shell/sidecar can die at any moment; the record is still
                # in memory and the turn must not crash on a dead stdout (A3).
                pass
        return record


def _step_to_wire(step: Step) -> dict[str, object]:
    return {"tool": step.tool, "args": step.args}


def record_to_wire(record: AnyChatRecord) -> dict[str, object]:
    """The JSON shape the Tauri bridge relays to the HUD chat surface.

    Exhaustive by construction: an unhandled variant reaches ``assert_never``
    and crashes loudly instead of producing a half-serialised record (B5).
    """
    base: dict[str, object] = {
        "id": record.id,
        "timestamp": record.timestamp,
        "kind": record.kind.value,
    }
    match record:
        case TranscriptRecord():
            return {**base, "text": record.text}
        case PlanRecord():
            return {
                **base,
                "rationale": record.rationale,
                "confidence": record.confidence,
                "steps": [_step_to_wire(step) for step in record.steps],
            }
        case ActionRecord():
            return {
                **base,
                "step_index": record.step_index,
                "step_total": record.step_total,
                "step": _step_to_wire(record.step),
                "ok": record.ok,
                "exit_code": record.exit_code,
                "stdout": record.stdout,
                "stderr": record.stderr,
                "reason": record.reason,
            }
        case VerdictRecord():
            return {
                **base,
                "succeeded": record.succeeded,
                "detail": record.detail,
            }
        case VisionRecord():
            return {
                **base,
                "active": record.active,
                "message": record.message,
                "reason": record.reason,
                "app": record.app,
                "popup": record.popup,
                "target": record.target,
            }
        case _:  # pragma: no cover - exhaustiveness proof
            assert_never(record)


def chat_frame(record: AnyChatRecord) -> dict[str, object]:
    """One sidecar stdout frame: ``{"chat": <record>}``.

    The envelope keeps chat records distinguishable from frozen ``HudEvent``
    frames (``state``) and queue snapshots (``queue``) on the same stream.
    """
    return {"chat": record_to_wire(record)}


__all__ = [
    "ActionRecord",
    "AnyChatRecord",
    "ChatLog",
    "ChatRecord",
    "PlanRecord",
    "RecordKind",
    "RecordSink",
    "TranscriptRecord",
    "VerdictRecord",
    "VisionRecord",
    "chat_frame",
    "record_to_wire",
]
