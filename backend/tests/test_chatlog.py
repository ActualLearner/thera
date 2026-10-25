"""Chat log record stream (ticket 15).

Every record the chat/audit surface shows is addressable: `id` + `timestamp` +
`kind`. The wire form is what the Tauri bridge relays to the HUD, so these
tests pin the exact JSON shape the TS renderer consumes.
"""

from __future__ import annotations

import pytest
from thera.contracts import Tool

from thera.chatlog import (
    ActionRecord,
    ChatLog,
    ChatRecord,
    PlanRecord,
    RecordKind,
    TranscriptRecord,
    VerdictRecord,
    VisionRecord,
    chat_frame,
    record_to_wire,
)
from thera.contracts import ActionSequence, Step, StepResult


def _clock(*values: float):
    ticks = iter(values)
    return lambda: next(ticks)


def _ids(*values: str):
    stamps = iter(values)
    return lambda: next(stamps)


def _step(tool: Tool = "xdg-open", **args) -> Step:
    return Step(tool=tool, args=args or {"target": "https://example.test"})


def test_every_record_carries_id_timestamp_and_kind():
    log = ChatLog(
        clock=_clock(10.0, 11.0, 12.0, 13.0),
        id_factory=_ids("r1", "r2", "r3", "r4"),
    )

    transcript = log.transcript("open youtube")
    plan = log.plan(
        ActionSequence(
            steps=[_step()], confidence=0.9, rationale="open the browser"
        )
    )
    action = log.action(
        0, 1, StepResult(step=_step(), exit_code=0, stdout="ok")
    )
    verdict = log.verdict(True)

    assert (transcript.id, transcript.timestamp, transcript.kind) == (
        "r1",
        10.0,
        RecordKind.TRANSCRIPT,
    )
    assert (plan.id, plan.timestamp, plan.kind) == ("r2", 11.0, RecordKind.PLAN)
    assert (action.id, action.timestamp, action.kind) == (
        "r3",
        12.0,
        RecordKind.ACTION,
    )
    assert (verdict.id, verdict.timestamp, verdict.kind) == (
        "r4",
        13.0,
        RecordKind.VERDICT,
    )


def test_ids_are_unique_by_default_and_records_are_addressable():
    log = ChatLog()
    first = log.transcript("one")
    second = log.verdict(True)

    assert first.id != second.id
    assert log.by_id(first.id) is first
    assert log.by_id(second.id) is second
    assert log.by_id("does-not-exist") is None


def test_sink_receives_records_in_order_and_records_stay_in_memory():
    seen = []
    log = ChatLog(sink=seen.append, clock=_clock(1.0, 2.0))

    log.transcript("hello")
    log.verdict(False, "planner down")

    assert [type(r) for r in seen] == [TranscriptRecord, VerdictRecord]
    assert log.records == tuple(seen)


def test_a_failing_sink_does_not_break_the_pipeline_path():
    class DeadTransport:
        def __call__(self, _record):
            raise BrokenPipeError("stdout closed")

    log = ChatLog(sink=DeadTransport())

    record = log.transcript("still recorded")

    assert record.text == "still recorded"
    assert log.by_id(record.id) is record


def test_action_record_is_one_based_and_bounded():
    log = ChatLog()
    result = StepResult(step=_step("bash", cmd="false"), exit_code=3, stderr="nope")

    record = log.action(1, 3, result)

    assert (record.step_index, record.step_total) == (2, 3)
    assert record.step == result.step
    assert record.exit_code == 3
    assert record.ok is False
    assert record.stderr == "nope"

    with pytest.raises(ValueError):
        ActionRecord(
            id="bad",
            timestamp=1.0,
            step_index=0,
            step_total=3,
            step=result.step,
            ok=True,
            exit_code=0,
        )
    with pytest.raises(ValueError):
        ActionRecord(
            id="bad",
            timestamp=1.0,
            step_index=4,
            step_total=3,
            step=result.step,
            ok=True,
            exit_code=0,
        )


# ---------------------------------------------------------------------------
# Wire shape (the Tauri bridge relays exactly this to the HUD)
# ---------------------------------------------------------------------------


def test_transcript_wire_shape():
    record = TranscriptRecord(id="r1", timestamp=10.5, text="open youtube")
    assert record_to_wire(record) == {
        "id": "r1",
        "timestamp": 10.5,
        "kind": "transcript",
        "text": "open youtube",
    }


def test_plan_wire_shape_carries_structured_steps():
    record = PlanRecord(
        id="r2",
        timestamp=11.0,
        rationale="open the browser",
        confidence=0.9,
        steps=(_step(), _step("bash", cmd="echo hi")),
    )
    assert record_to_wire(record) == {
        "id": "r2",
        "timestamp": 11.0,
        "kind": "plan",
        "rationale": "open the browser",
        "confidence": 0.9,
        "steps": [
            {"tool": "xdg-open", "args": {"target": "https://example.test"}},
            {"tool": "bash", "args": {"cmd": "echo hi"}},
        ],
    }


def test_action_wire_shape_is_structured_not_prose():
    result = StepResult(
        step=_step("bash", cmd="false"),
        exit_code=3,
        stdout="out",
        stderr="err",
        reason="no_grounding",
    )
    record = ActionRecord(
        id="r3",
        timestamp=12.0,
        step_index=2,
        step_total=3,
        step=result.step,
        ok=False,
        exit_code=result.exit_code,
        stdout=result.stdout,
        stderr=result.stderr,
        reason=result.reason,
    )
    assert record_to_wire(record) == {
        "id": "r3",
        "timestamp": 12.0,
        "kind": "action",
        "step_index": 2,
        "step_total": 3,
        "step": {"tool": "bash", "args": {"cmd": "false"}},
        "ok": False,
        "exit_code": 3,
        "stdout": "out",
        "stderr": "err",
        "reason": "no_grounding",
    }


def test_verdict_wire_shape_carries_the_honest_detail():
    record = VerdictRecord(
        id="r4", timestamp=13.0, succeeded=False, detail="planner down"
    )
    assert record_to_wire(record) == {
        "id": "r4",
        "timestamp": 13.0,
        "kind": "verdict",
        "succeeded": False,
        "detail": "planner down",
    }


def test_chat_frame_wraps_one_record_for_the_sidecar_wire():
    record = VerdictRecord(id="r4", timestamp=13.0, succeeded=True)
    assert chat_frame(record) == {
        "chat": {
            "id": "r4",
            "timestamp": 13.0,
            "kind": "verdict",
            "succeeded": True,
            "detail": None,
        }
    }


# ---------------------------------------------------------------------------
# B3: exhaustive union — an unhandled future variant must crash, not degrade
# ---------------------------------------------------------------------------


def _wire_kind(record) -> str:
    from typing import assert_never

    match record:
        case TranscriptRecord():
            return "transcript"
        case PlanRecord():
            return "plan"
        case ActionRecord():
            return "action"
        case VerdictRecord():
            return "verdict"
        case VisionRecord():
            return "vision"
        case _:  # pragma: no cover - unreachable while the union is exhaustive
            assert_never(record)


def test_the_record_union_is_exhaustive_and_future_variants_crash():
    variants = [
        TranscriptRecord(id="a", timestamp=1.0, text="hi"),
        PlanRecord(id="b", timestamp=2.0, rationale="", confidence=1.0),
        ActionRecord(
            id="c",
            timestamp=3.0,
            step_index=1,
            step_total=1,
            step=_step(),
            ok=True,
            exit_code=0,
        ),
        VerdictRecord(id="d", timestamp=4.0, succeeded=True),
        VisionRecord(id="e", timestamp=5.0, active=True, message="looking"),
    ]
    assert [_wire_kind(v) for v in variants] == [
        "transcript",
        "plan",
        "action",
        "verdict",
        "vision",
    ]
    assert [record_to_wire(v)["kind"] for v in variants] == [
        "transcript",
        "plan",
        "action",
        "verdict",
        "vision",
    ]

    class FutureRecord(ChatRecord):
        kind = RecordKind.VERDICT

    # B5: an unhandled variant is a logic bug, so the exhaustive match raises
    # rather than silently serialising a partial record.
    future = FutureRecord(id="e", timestamp=5.0)
    with pytest.raises(AssertionError):
        _wire_kind(future)
    with pytest.raises(AssertionError):
        record_to_wire(future)
