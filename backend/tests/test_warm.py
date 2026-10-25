"""CDP/AX pre-warming: scheduling, dedup, degradation, pipeline wiring.

All hermetic: the warmer, the spawner, the CDP session, and the clock are
in-process fakes. Nothing opens a socket or starts a thread.
"""

from __future__ import annotations

from typing import get_args

import pytest

from thera.contracts import ActionSequence, Step
from thera.execution.executor import Executor
from thera.execution.pipeline import Pipeline
import thera.grounding.warm as warm_module
from thera.grounding.warm import (
    AppSighting,
    CdpWarmup,
    WarmFailed,
    WarmOutcome,
    WarmReady,
    WarmService,
    WarmTag,
    describe_outcome,
    sightings_from_sequence,
)

# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class ManualSpawner:
    """Deterministic spawn seam: tasks wait until the test drains them."""

    def __init__(self) -> None:
        self.tasks: list = []
        self.calls = 0

    def __call__(self, task) -> None:
        self.calls += 1
        self.tasks.append(task)

    def drain(self) -> None:
        while self.tasks:
            self.tasks.pop(0)()


class FakeWarmer:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[AppSighting] = []

    def warm(self, sighting: AppSighting) -> None:
        self.calls.append(sighting)
        if self.error is not None:
            raise self.error


class FakeSession:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, dict]] = []
        self.closed = False

    def call(self, method: str, params: dict) -> str:
        self.calls.append((method, params))
        if self.error is not None:
            raise self.error
        return '{"nodes": []}'

    def close(self) -> None:
        self.closed = True


class RecordingController:
    def __init__(self, log: list[str] | None = None) -> None:
        self.seen: list[Step] = []
        self.log = log

    def execute(self, step: Step):
        from thera.contracts import StepResult

        self.seen.append(step)
        if self.log is not None:
            self.log.append("execute")
        return StepResult(step=step, exit_code=0)


class StubPlanner:
    def __init__(self, sequence: ActionSequence) -> None:
        self.sequence = sequence

    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        return self.sequence


class StubSTT:
    def transcribe(self, audio: bytes) -> str:
        return "do the thing"


class RecordingWarm:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.sequences: list[ActionSequence] = []

    def observe_sequence(self, sequence: ActionSequence) -> int:
        self.log.append("warm")
        self.sequences.append(sequence)
        return 1


# --------------------------------------------------------------------------
# Union shape (B3) + exhaustive description
# --------------------------------------------------------------------------

_OUTCOMES: tuple[WarmOutcome, ...] = (
    WarmReady(at=1.0),
    WarmFailed(reason="no chrome"),
)


def test_outcome_union_has_one_variant_per_discriminator():
    assert {type(outcome) for outcome in _OUTCOMES} == set(get_args(WarmOutcome))
    assert {outcome.tag for outcome in _OUTCOMES} == set(WarmTag)


def test_warmskipped_variant_is_gone():
    """M-D: `WarmSkipped` was documented as the "not scheduled" outcome but
    no production path ever constructed it — observe() returns False for
    invalid or duplicate sightings and leaves the recorded outcome untouched.
    The union now contains exactly what `observe` can produce."""

    assert not hasattr(warm_module, "WarmSkipped")
    assert get_args(WarmOutcome) == (WarmReady, WarmFailed)
    assert not any(member.name == "SKIPPED" for member in WarmTag)


def test_describe_outcome_is_exhaustive_for_every_variant():
    descriptions = [describe_outcome(outcome) for outcome in _OUTCOMES]
    assert len(set(descriptions)) == len(descriptions)
    assert "failed" in descriptions[1]


def test_outcome_bookkeeping_is_bounded_for_many_apps():
    """L-5: the outcome dict was keyed by app name with no cap, so a
    long-lived process sighted across many windows grew without limit.
    Eviction keeps the most recent results."""

    warmer = FakeWarmer()
    spawner = ManualSpawner()
    service = WarmService(warmer, spawn=spawner)

    for index in range(200):
        assert service.observe(AppSighting(f"app-{index}")) is True
        spawner.drain()

    assert service.outcome_for("app-0") is None, "oldest sighted apps are evicted"
    assert isinstance(service.outcome_for("app-199"), WarmReady), "recent results survive"


# --------------------------------------------------------------------------
# Scheduling, dedup, degradation
# --------------------------------------------------------------------------


def test_observe_schedules_without_running_the_warmer_inline():
    warmer = FakeWarmer()
    spawner = ManualSpawner()
    service = WarmService(warmer, spawn=spawner)

    assert service.observe(AppSighting("Chrome", "Chrome")) is True

    assert spawner.calls == 1
    assert warmer.calls == []  # the action path did not do the work
    assert service.outcome_for("Chrome") is None


def test_drained_warm_is_ready_and_deduplicated():
    warmer = FakeWarmer()
    spawner = ManualSpawner()
    service = WarmService(warmer, spawn=spawner, clock=lambda: 7.0)

    service.observe(AppSighting("Chrome"))
    spawner.drain()

    assert service.outcome_for("chrome") == WarmReady(at=7.0)
    assert service.is_warm("CHROME") is True

    # Already warm: no second session and no extra spawn.
    assert service.observe(AppSighting("Chrome")) is False
    assert spawner.calls == 1
    assert len(warmer.calls) == 1


def test_in_flight_sighting_is_not_scheduled_twice():
    warmer = FakeWarmer()
    spawner = ManualSpawner()
    service = WarmService(warmer, spawn=spawner)

    assert service.observe(AppSighting("Chrome")) is True
    assert service.observe(AppSighting("Chrome")) is False
    assert spawner.calls == 1


def test_warm_failure_degrades_and_allows_a_retry():
    warmer = FakeWarmer(error=RuntimeError("chrome is not running"))
    spawner = ManualSpawner()
    service = WarmService(warmer, spawn=spawner)

    service.observe(AppSighting("Chrome"))
    spawner.drain()

    outcome = service.outcome_for("Chrome")
    assert isinstance(outcome, WarmFailed)
    assert "chrome is not running" in outcome.reason
    assert service.is_warm("Chrome") is False

    warmer.error = None
    assert service.observe(AppSighting("Chrome")) is True
    spawner.drain()
    assert service.is_warm("Chrome") is True


def test_spawner_failure_degrades_instead_of_escaping():
    def broken_spawn(task):
        raise RuntimeError("scheduler down")

    service = WarmService(FakeWarmer(), spawn=broken_spawn)

    assert service.observe(AppSighting("Chrome")) is False
    outcome = service.outcome_for("Chrome")
    assert isinstance(outcome, WarmFailed)
    assert "scheduler down" in outcome.reason


@pytest.mark.parametrize("app", ["", "   ", None, 42])
def test_unusable_app_name_is_ignored(app):
    service = WarmService(FakeWarmer(), spawn=ManualSpawner())

    assert service.observe(AppSighting(app)) is False
    assert service.outcome_for("") is None


def test_constructor_rejects_a_warmer_without_warm():
    with pytest.raises(ValueError):
        WarmService(object())


# --------------------------------------------------------------------------
# Sightings from a planned sequence
# --------------------------------------------------------------------------


def test_sightings_come_from_window_bearing_steps_only():
    sequence = ActionSequence(
        steps=[
            Step("gui_click", {"target": "Save", "window_hint": "Chrome"}),
            Step("wmctrl", {"action": "close", "window": "Spotify"}),
            Step("xdotool", {"action": "windowactivate", "window": "Terminal"}),
            Step("xdotool", {"action": "key", "key": "Return"}),
            Step("bash", {"command": "echo hi"}),
        ]
    )

    assert sightings_from_sequence(sequence) == [
        AppSighting("Chrome", "Chrome"),
        AppSighting("Spotify", "Spotify"),
        AppSighting("Terminal", "Terminal"),
    ]


def test_x_window_ids_are_not_treated_as_app_sightings():
    sequence = ActionSequence(
        steps=[Step("wmctrl", {"action": "close", "window": "0x03a0000a"})]
    )
    assert sightings_from_sequence(sequence) == []


def test_malformed_args_never_raise():
    sequence = ActionSequence(
        steps=[Step("wmctrl", {"action": "close", "window": 42})]
    )
    assert sightings_from_sequence(sequence) == []


def test_observe_sequence_schedules_every_distinct_app():
    warmer = FakeWarmer()
    spawner = ManualSpawner()
    service = WarmService(warmer, spawn=spawner)
    sequence = ActionSequence(
        steps=[
            Step("gui_click", {"target": "Save", "window_hint": "Chrome"}),
            Step("wmctrl", {"action": "close", "window": "Spotify"}),
            Step("wmctrl", {"action": "activate", "window": "chrome"}),
        ]
    )

    assert service.observe_sequence(sequence) == 2
    spawner.drain()
    assert [sighting.app for sighting in warmer.calls] == ["Chrome", "Spotify"]


# --------------------------------------------------------------------------
# CdpWarmup
# --------------------------------------------------------------------------


def test_cdp_warmup_reads_the_ax_tree_and_closes_the_session():
    session = FakeSession()
    seen: list[AppSighting] = []

    def open_session(sighting):
        seen.append(sighting)
        return session

    CdpWarmup(open_session).warm(AppSighting("Chrome", "Chrome"))

    assert seen == [AppSighting("Chrome", "Chrome")]
    assert session.calls == [("Accessibility.getFullAXTree", {})]
    assert session.closed is True


def test_cdp_warmup_closes_the_session_even_when_the_read_fails():
    session = FakeSession(error=RuntimeError("target closed"))

    def open_session(_sighting):
        return session

    with pytest.raises(RuntimeError):
        CdpWarmup(open_session).warm(AppSighting("Chrome"))
    assert session.closed is True


def test_cdp_warmup_close_failure_does_not_mask_a_successful_warm():
    class BadClose(FakeSession):
        def close(self) -> None:
            raise OSError("already gone")

    session = BadClose()

    def open_session(_sighting):
        return session

    CdpWarmup(open_session).warm(AppSighting("Chrome"))  # no raise
    assert session.calls == [("Accessibility.getFullAXTree", {})]


# --------------------------------------------------------------------------
# Pipeline wiring: scheduled before dispatch, never on the action path
# --------------------------------------------------------------------------


def _pipeline(sequence: ActionSequence, warm=None, log=None):
    controller = RecordingController(log)
    pipeline = Pipeline(
        stt=StubSTT(),
        planner=StubPlanner(sequence),
        executor=Executor(controller),
        warm=warm,
    )
    return pipeline, controller


def test_pipeline_schedules_the_warm_before_dispatch():
    log: list[str] = []
    warm = RecordingWarm(log)
    sequence = ActionSequence(
        steps=[Step("gui_click", {"target": "Save", "window_hint": "Chrome"})]
    )
    pipeline, controller = _pipeline(sequence, warm=warm, log=log)

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is True
    assert log == ["warm", "execute"]
    assert warm.sequences == [sequence]
    assert controller.seen == sequence.steps


def test_pipeline_is_not_blocked_and_still_succeeds_when_the_warm_never_runs():
    warmer = FakeWarmer()
    spawner = ManualSpawner()
    warm = WarmService(warmer, spawn=spawner)
    sequence = ActionSequence(
        steps=[Step("gui_click", {"target": "Save", "window_hint": "Chrome"})]
    )
    pipeline, controller = _pipeline(sequence, warm=warm)

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is True
    assert controller.seen == sequence.steps
    assert warmer.calls == []  # off the action path
    assert spawner.tasks  # scheduled, not run


def test_pipeline_still_succeeds_when_a_synchronous_warm_fails():
    warmer = FakeWarmer(error=RuntimeError("chrome crashed"))

    def run_inline(task):
        task()

    warm = WarmService(warmer, spawn=run_inline)
    sequence = ActionSequence(
        steps=[Step("gui_click", {"target": "Save", "window_hint": "Chrome"})]
    )
    pipeline, controller = _pipeline(sequence, warm=warm)

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is True
    assert isinstance(warm.outcome_for("Chrome"), WarmFailed)


def test_pipeline_does_not_warm_a_sequence_it_refuses_to_dispatch():
    log: list[str] = []
    warm = RecordingWarm(log)
    sequence = ActionSequence(
        steps=[Step("gui_click", {"target": "Save", "window_hint": "Chrome"})],
        confidence=0.1,
    )
    pipeline, controller = _pipeline(sequence, warm=warm, log=log)

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    assert controller.seen == []
    assert warm.sequences == []
    assert "warm" not in log
