"""Composition root (ticket 18): the real boot function.

The booted composition is the real app wiring — real Pipeline, Executor,
LinuxController, BargeInController, DeferredQueue, ChatLog, Tier1Planner and
the real provider clients — with only the external-machine seams faked per
:class:`tests.composition_fakes`. No test here touches the network, spawns a
process, sleeps, or needs a display.
"""

from __future__ import annotations

import io
import json
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, cast

from thera.classifier.groq_client import GroqClassifierClient
from thera.classifier.jev_client import JevClassifierClient
from thera.composition import (
    Composition,
    CompositionApp,
    EpisodesListed,
    EpisodesUnavailable,
    KeysChanged,
    KeysListed,
    KeysProbeStarted,
    KeysUnavailable,
    ProviderSeams,
    SettingsChanged,
    SettingsListed,
    SettingsUnavailable,
    boot,
    memory_frame,
)
from thera.contracts import ActionSequence, Episode, InterruptLabel, Step, StepResult
from thera.execution.executor import Executor
from thera.execution.linux import LinuxController
from thera.execution.pipeline import Pipeline
from thera.interrupts.barge_in import BargeInController, Ignore
from thera.keys import KeyLeg, KeyStore, ProbeResult
from thera.memory.episodes import EpisodeStats, EpisodeStore
from thera.memory.search import MemorySearchService
from thera.planning.tier1 import Tier1Planner
from thera.queue.deferred import DeferredQueue
from thera.settings import SettingsStatus, SettingsStore
from tests.composition_fakes import (
    FakeHttpClient,
    GatedRunner,
    canned_profile_factory,
    classifier_label_reply,
    groq_verdict_reply,
    tier1_plan_reply,
)


@dataclass
class Booted:
    """The composed app plus the fakes a test uses to observe it."""

    composition: Composition
    lines: list[str] = field(default_factory=list)
    tier1: FakeHttpClient | None = None
    interrupt_classifier: FakeHttpClient | None = None
    runner: GatedRunner | None = None


def _settings_file(tmp_path: Path, values: dict | None = None) -> Path:
    path = tmp_path / "settings.json"
    if values is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values), encoding="utf-8")
    return path


def _compose(
    tmp_path: Path,
    *,
    settings: dict | None = None,
    tier1_replies: list | None = None,
    classifier_replies: list | None = None,
    runner: GatedRunner | None = None,
    no_classifier_key: bool = False,
    no_tier1_key: bool = False,
) -> Booted:
    tier1 = FakeHttpClient(*(tier1_replies or []))
    interrupt_classifier = FakeHttpClient(*(classifier_replies or []))
    lines: list[str] = []
    composed = boot(
        _settings_file(tmp_path, settings),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        classifier_api_key="" if no_classifier_key else "test-classifier-key",
        tier1_api_key="" if no_tier1_key else "test-tier1-key",
        seams=ProviderSeams(
            tier1_http=tier1,
            classifier_http=interrupt_classifier,
            controller_runner=runner if runner is not None else GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=lines.append,
        ),
    )
    return Booted(
        composition=composed,
        lines=lines,
        tier1=tier1,
        interrupt_classifier=interrupt_classifier,
        runner=runner,
    )


# ---------------------------------------------------------------------------
# Frame helpers (parse the real stdout lines the writer produced)
# ---------------------------------------------------------------------------


def _chat_records(booted: Booted) -> list[dict[str, Any]]:
    return [
        frame["chat"] for frame in map(json.loads, booted.lines) if "chat" in frame
    ]


def _chat_kinds(booted: Booted) -> list[str]:
    return [record["kind"] for record in _chat_records(booted)]


def _queue_snapshots(booted: Booted) -> list[list[dict[str, str]]]:
    return [
        frame["queue"] for frame in map(json.loads, booted.lines) if "queue" in frame
    ]


# ---------------------------------------------------------------------------
# The full construction
# ---------------------------------------------------------------------------


def test_boot_constructs_the_full_composition_from_a_settings_path(tmp_path):
    booted = _compose(
        tmp_path,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo hi"}}])
        ],
    )
    composed = booted.composition

    assert isinstance(composed.settings, SettingsStore)
    assert isinstance(composed.memory, MemorySearchService)
    assert isinstance(composed.episode_store, EpisodeStore)
    assert composed.episode_store.path == tmp_path / "memory" / "episodes.db"
    assert isinstance(composed.controller, LinuxController)
    assert isinstance(composed.executor, Executor)
    assert isinstance(composed.barge_in, BargeInController)
    assert isinstance(composed.planner, Tier1Planner)
    assert isinstance(composed.app, CompositionApp)

    # The cross-seam wiring the composition exists to guarantee:
    assert composed.executor.abort_token is composed.barge_in.abort_token

    # A booted pipeline talks on the real sidecar stdout frames, and a typed
    # goal reached the Tier-1 seam through the injected HTTP transport.
    composed.app.invoke("say something")
    assert booted.tier1 is not None and len(booted.tier1.calls) == 1
    assert "transcript" in _chat_kinds(booted)


def _stt_notes(stderr: str) -> list[str]:
    """The boot's `stt:` note lines, prefix-stripped, one per `_compose`."""
    return [
        line.split("] ", 1)[1]
        for line in stderr.splitlines()
        if "stt: " in line
    ]


def test_boot_names_the_selected_stt_provider(tmp_path, monkeypatch, capsys):
    """One honest note per env shape names the transport the voice path got
    (ticket 22 item 3); a deepgram key selects the real streaming transport,
    a Nebius-only env keeps the stub, and no key names BOTH missing legs."""
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")
    _compose(tmp_path)
    notes = _stt_notes(capsys.readouterr().err)
    assert notes == [
        "stt: provider deepgram-streaming (model nova-3) — "
        "partials stream over the wire; the voice turn acts on the "
        "committed final"
    ]

    monkeypatch.delenv("DEEPGRAM_API_KEY")
    monkeypatch.setenv("NEBIUS_API_KEY", "neb-key")
    _compose(tmp_path)
    notes = _stt_notes(capsys.readouterr().err)
    assert notes == [
        "stt: parakeet-stub — NEBIUS_API_KEY is set but the Parakeet streaming "
        "transport is unconfirmed in-repo (stub); voice turns stop with a "
        "labelled error, the typed path is unaffected"
    ]

    monkeypatch.delenv("NEBIUS_API_KEY")
    _compose(tmp_path)
    notes = _stt_notes(capsys.readouterr().err)
    assert notes == [
        "stt: no streaming STT key — set DEEPGRAM_API_KEY "
        "(https://console.deepgram.com, the shipped transport) or "
        "NEBIUS_API_KEY (Parakeet, design intent); voice turns stop with the "
        "labelled unconfigured reason, the typed path is unaffected"
    ]


def test_unknown_settings_file_means_conservative_defaults_seeded_on_first_save(
    tmp_path,
):
    path = _settings_file(tmp_path, None)
    booted = _compose(tmp_path)
    composed = booted.composition

    assert composed.settings.status is SettingsStatus.OK
    assert composed.settings.path == path
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["vision_toggle"] is False
    assert data["prewarm_cdp"] is False
    assert data["native_x11"] is False


def test_existing_settings_file_values_are_used_by_the_composition(tmp_path):
    booted = _compose(
        tmp_path, settings={"prewarm_cdp": True, "native_x11": True}
    )
    composed = booted.composition
    assert composed.settings.values.prewarm_cdp is True

    # The flags reach the construction: warm service + pooled X11 are built,
    # and both do no I/O until first use (their lazy-open contracts hold).
    assert composed.warm is not None
    assert composed.x11_pool is not None
    # LinuxController stores the optional sink privately (`_x11`); probe it to
    # assert the composition actually wired the pool through.
    assert composed.controller._x11 is composed.x11_pool  # noqa: SLF001


def test_warm_and_x11_default_off_so_the_spawn_fallback_is_kept(tmp_path):
    composed = _compose(tmp_path).composition
    assert composed.warm is None
    assert composed.x11_pool is None
    assert composed.controller._x11 is None  # noqa: SLF001


def test_pc_profile_is_rebuilt_at_boot_not_read_from_the_previous_session(
    tmp_path,
):
    composed = _compose(tmp_path).composition
    # ADR-0002: the planner gets the freshly scanned profile dict, and the
    # scan was persisted for the settings surface.
    assert isinstance(composed.pc_profile, dict)
    assert (tmp_path / "pc_profile.json").exists()


# ---------------------------------------------------------------------------
# The abort token wired to the real kill path (composition-level)
# ---------------------------------------------------------------------------


def test_barge_in_abort_reaches_the_real_controller_kill_path(tmp_path):
    runner = GatedRunner(block_on_call=1)
    booted = _compose(
        tmp_path,
        classifier_replies=[classifier_label_reply("abort")],
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo two"}}]),
        ],
    )
    composed = booted.composition

    result_box: list = []

    def run_goal() -> None:
        result_box.append(composed.app.invoke("do the thing"))

    worker = threading.Thread(target=run_goal, name="invoke", daemon=True)
    worker.start()
    runner.arrived(1).wait()
    composed.app.utterance("stop")
    worker.join()

    result = result_box[0]
    assert result.succeeded is False
    assert result.error == "aborted by user"
    assert runner.kill_calls == 1
    assert composed.barge_in.abort_token.requested is True


def test_steering_reaches_the_replan_through_the_composition(tmp_path):
    runner = GatedRunner(block_on_call=1)
    booted = _compose(
        tmp_path,
        classifier_replies=[classifier_label_reply("steer")],
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply(
                [{"tool": "bash", "args": {"command": "echo replaced"}}]
            ),
        ],
    )
    composed = booted.composition

    result_box: list = []

    def run_goal() -> None:
        result_box.append(composed.app.invoke("do the thing"))

    worker = threading.Thread(target=run_goal, name="invoke", daemon=True)
    worker.start()
    runner.arrived(1).wait()
    composed.app.utterance("actually use the browser instead")
    worker.join()

    result = result_box[0]
    # The steered replan ran the *new* sequence's step.
    assert ["bash", "-c", "echo replaced"] in runner.calls
    assert result.succeeded is True


def test_mid_flight_utterance_enqueues_and_the_turn_drains_it(tmp_path):
    """The composition's cross-thread utterance reaches the deferred queue and
    the turn's drain runs the queued goal: the queue snapshot frames appear
    filled (goal accepted mid-flight) and drained (empty after)."""
    from thera.interrupts.barge_in import Enqueue

    runner = GatedRunner(block_on_call=1)
    booted = _compose(
        tmp_path,
        classifier_replies=[classifier_label_reply("enqueue")],
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply(
                [{"tool": "bash", "args": {"command": "echo queued"}}]
            ),
        ],
    )
    composed = booted.composition

    result_box: list = []

    def run_goal() -> None:
        result_box.append(composed.app.invoke("do the thing"))

    worker = threading.Thread(target=run_goal, name="invoke", daemon=True)
    worker.start()
    runner.arrived(1).wait()
    outcome = composed.app.utterance("when you can, also run echo queued")
    runner.proceed.set()
    worker.join()

    # The mid-flight utterance was classified enqueue and accepted.
    assert isinstance(outcome.decision, Enqueue)
    assert outcome.enqueued is True

    result = result_box[0]
    assert result.succeeded is True
    # Both the original step and the drained queued goal ran.
    assert ["bash", "-c", "echo one"] in runner.calls
    assert ["bash", "-c", "echo queued"] in runner.calls
    assert composed.app.queue_length() == 0

    snapshots = _queue_snapshots(booted)
    assert snapshots, "expected at least one queue snapshot frame"
    filled = [q for q in snapshots if q]
    assert filled, "expected a filled snapshot between enqueue and drain"
    assert any(
        "echo queued" in goal["goal"] for q in filled for goal in q
    )
    assert snapshots[-1] == []


def test_stdin_cancel_goal_drops_one_queued_goal_and_drains_the_other(tmp_path):
    """The HUD cancel path over stdin (ticket-11 wire): one queued goal is
    removed by its backend-assigned id, the drain runs only the survivor, and
    both the cancel snapshot and the final empty snapshot hit stdout."""
    from thera.interrupts.barge_in import Enqueue
    from thera.queue.deferred import Cancelled

    runner = GatedRunner(block_on_call=1)
    booted = _compose(
        tmp_path,
        classifier_replies=[
            classifier_label_reply("enqueue"),
            classifier_label_reply("enqueue"),
        ],
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply(
                [{"tool": "bash", "args": {"command": "echo survivor"}}]
            ),
        ],
    )
    composed = booted.composition

    result_box: list = []

    def run_goal() -> None:
        result_box.append(composed.app.invoke("do the thing"))

    worker = threading.Thread(target=run_goal, name="invoke", daemon=True)
    worker.start()
    runner.arrived(1).wait()
    for text in ("when you can, run echo dropped", "when you are done, run echo survivor"):
        outcome = composed.app.utterance(text)
        assert isinstance(outcome.decision, Enqueue)
        assert outcome.enqueued is True

    cancelled = composed.app.stdin_command('{"type": "cancel_goal", "goal_id": "g1"}')
    assert isinstance(cancelled, Cancelled)
    assert cancelled.item.goal == "when you can, run echo dropped"

    runner.proceed.set()
    worker.join()

    assert ["bash", "-c", "echo survivor"] in runner.calls
    assert not any("echo dropped" in " ".join(call) for call in runner.calls)
    assert result_box[0].succeeded is True
    assert composed.app.queue_length() == 0

    snapshots = _queue_snapshots(booted)
    assert any([goal["id"] for goal in snapshot] == ["g2"] for snapshot in snapshots)
    assert snapshots[-1] == []


def test_a_kill_callback_that_reenters_the_controller_crashes_in_the_composition(
    tmp_path,
):
    """The composition lock invariant is enforced end to end: a re-entrant
    kill surfaces as AssertionError at the utterance caller — not a deadlock,
    not a silent False."""

    holder: list[CompositionApp] = []

    class ReenteringRunner(GatedRunner):
        def kill(self):
            self.kill_calls += 1
            # Unblock the worker first: the re-entry below raises immediately
            # (guard check at observe() entry), so nothing else would release.
            self.proceed.set()
            holder[0].utterance("stop again")
            return True

    runner = ReenteringRunner(block_on_call=1)
    booted = _compose(
        tmp_path,
        classifier_replies=[classifier_label_reply("abort")],
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo two"}}]),
        ],
    )
    composed = booted.composition
    holder.append(composed.app)

    violations: list[str] = []

    def run_goal() -> None:
        composed.app.invoke("do the thing")

    worker = threading.Thread(target=run_goal, name="invoke", daemon=True)
    worker.start()
    runner.arrived(1).wait()
    try:
        composed.app.utterance("stop")
    except AssertionError:
        violations.append("asserted")
    worker.join()

    assert violations == ["asserted"]
    assert runner.kill_calls == 1


# ---------------------------------------------------------------------------
# The no-key degraded classifier path
# ---------------------------------------------------------------------------


def test_no_key_boots_a_degraded_classifier_that_agrees_with_the_floor(tmp_path):
    """No TYPESAFE key → the honest degraded client: every interrupt decision
    is a labelled Ignore, ``is_complete`` defers to the VAD floor, and the
    log note names the missing key — no fabricated confidence anywhere."""
    booted = _compose(tmp_path, no_classifier_key=True)
    composed = booted.composition

    composed.barge_in.execution_started()
    outcome = composed.app.utterance("stop everything")
    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.degraded is True
    assert "TYPESAFE_API_KEY" in (outcome.decision.reason or "")
    composed.barge_in.execution_completed()

    assert composed.classifier.is_complete("open the browser") is False
    # ...and none of this ever touched the network: the fake transport saw
    # no calls because the degraded client refuses to dial without a key.
    assert booted.interrupt_classifier is not None
    assert booted.interrupt_classifier.calls == []


def test_degraded_no_key_typed_path_reports_honest_failure(tmp_path):
    """No NEBIUS key → the typed goal produces transcript + verdict records
    with the real failure detail, never a fabricated plan or success."""
    booted = _compose(tmp_path, no_tier1_key=True)
    composed = booted.composition

    result = composed.app.invoke("open the browser")

    assert result.succeeded is False
    chats = _chat_records(booted)
    assert [record["kind"] for record in chats] == ["transcript", "verdict"]
    assert chats[-1]["succeeded"] is False
    assert "NEBIUS_API_KEY" in (chats[-1]["detail"] or "")


# ---------------------------------------------------------------------------
# Ticket 23: classifier-leg selection (Jev primary, Groq fallback, floor last)
# ---------------------------------------------------------------------------


def _clear_classifier_env(monkeypatch) -> None:
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def test_typesafe_key_still_takes_the_primary_leg(tmp_path, monkeypatch):
    """Selection order, first leg: a resolved TYPESAFE key keeps Jev as the
    classifier even when a Groq key is also present (calibration win)."""
    _clear_classifier_env(monkeypatch)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    composed = boot(
        _settings_file(tmp_path),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        classifier_api_key="test-classifier-key",
        tier1_api_key="test-tier1-key",
        groq_api_key="test-groq-key",
        seams=ProviderSeams(
            classifier_http=FakeHttpClient(),
            controller_runner=GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=(lambda line: None),
        ),
    )
    assert isinstance(composed.classifier, JevClassifierClient)
    assert composed.classifier.api_key == "test-classifier-key"
    # The Jev-live branch is not silent next to the fallback/degraded notes:
    # the same "live key" inventory note the pre-ticket-23 sidecar printed.
    assert "classifier: live TYPESAFE key found" in stderr.getvalue()
    # only once — the note documents the resolved leg, nothing more.
    assert stderr.getvalue().count("classifier: live TYPESAFE key found") == 1
    assert "Groq fallback" not in stderr.getvalue()
    assert "DEGRADED" not in stderr.getvalue()


def test_no_typesafe_key_selects_the_groq_fallback_and_boots_openly(tmp_path, monkeypatch):
    """Second leg: no TYPESAFE key but a GROQ key → the free fallback serves
    the frozen seam, and boot names it openly on stderr."""
    _clear_classifier_env(monkeypatch)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    composed = boot(
        _settings_file(tmp_path),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        classifier_api_key=None,
        tier1_api_key="test-tier1-key",
        groq_api_key="test-groq-key",
        seams=ProviderSeams(
            classifier_http=FakeHttpClient(groq_verdict_reply("steer", False)),
            controller_runner=GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=(lambda line: None),
        ),
    )

    assert isinstance(composed.classifier, GroqClassifierClient)
    # The fallback serves the same frozen seam with real (not invented)
    # verdicts through the same injected transport seam.
    verdict = composed.classifier.classify_interrupt_detailed("use chromium instead")
    assert verdict.label is InterruptLabel.STEER
    assert verdict.degraded is False
    assert len(composed.seams.classifier_http.calls) == 1  # one POST

    note = stderr.getvalue()
    assert "classifier: Groq fallback — no TYPESAFE_API_KEY" in note
    # and the note claims nothing: latency + confidence stay honest.
    assert "uncalibrated" in note
    assert "unverified" in note


def test_env_only_groq_key_selects_the_fallback(tmp_path, monkeypatch):
    """Boot resolves the fallback from the environment when the caller passes
    nothing (the production sidecar path)."""
    _clear_classifier_env(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "env-groq-key")
    composed = boot(
        _settings_file(tmp_path),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        tier1_api_key="test-tier1-key",
        seams=ProviderSeams(
            classifier_http=FakeHttpClient(groq_verdict_reply("enqueue", True)),
            controller_runner=GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=(lambda line: None),
        ),
    )
    assert isinstance(composed.classifier, GroqClassifierClient)
    assert composed.classifier.is_complete("open gmail") is True


def test_neither_key_keeps_the_degraded_floor_identical(tmp_path, monkeypatch):
    """No key anywhere → today's floor-agreeing degraded Jev client,
    byte-identical boot note — the no-key demo safety net never regresses."""
    _clear_classifier_env(monkeypatch)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    composed = boot(
        _settings_file(tmp_path),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        classifier_api_key="",
        tier1_api_key="test-tier1-key",
        groq_api_key="",
        seams=ProviderSeams(
            classifier_http=FakeHttpClient(),
            controller_runner=GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=(lambda line: None),
        ),
    )

    assert isinstance(composed.classifier, JevClassifierClient)
    assert composed.classifier.api_key == ""
    assert (
        "classifier: DEGRADED — no TYPESAFE_API_KEY; interrupt labels "
        "agree with the VAD floor (accelerator-only), no fabricated confidence"
        in stderr.getvalue()
    )


def test_explicit_empty_typesafe_key_pins_the_floor_even_with_a_groq_key(
    tmp_path, monkeypatch
):
    """The documented explicit-empty no-key boot means the floor ONLY: the
    fallback leg is deliberately not consulted, so the safety net stays
    invocable on machines that carry a GROQ_API_KEY in their env."""
    _clear_classifier_env(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "env-groq-key")
    composed = boot(
        _settings_file(tmp_path),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        classifier_api_key="",
        tier1_api_key="test-tier1-key",
        seams=ProviderSeams(
            classifier_http=FakeHttpClient(),
            controller_runner=GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=(lambda line: None),
        ),
    )
    assert isinstance(composed.classifier, JevClassifierClient)
    assert composed.classifier.is_complete("open gmail") is False


def test_frame_writer_dead_transport_degrades_to_stderr_never_raises(capsys):
    """The filed contract on the wire writer: a dead transport is external
    trouble (A3) — the write failure is reported to stderr and never raised
    into the pipeline or the queue."""
    from thera.composition import FrameWriter

    def dead_write(line: str) -> None:
        raise OSError("stdout closed mid-stream")

    wire = FrameWriter(dead_write)
    wire.write_frame({"chat": {"text": "anything"}})  # must not raise

    captured = capsys.readouterr().err
    assert "stdout frame write failed: stdout closed mid-stream" in captured
    # Missing note prefix check: the default error sink labels the backend voice.
    assert captured.startswith("[thera-backend]")


# ---------------------------------------------------------------------------
# Ticket 25: the Memory page's read-only episode query
# ---------------------------------------------------------------------------


def _persist_episode(
    store,
    transcript: str,
    *,
    timestamp: float = 1_700_000_000.0,
    steps: int = 2,
    failed_at: int | None = None,
) -> None:
    seq = ActionSequence(
        steps=[
            Step(tool="bash", args={"command": f"echo {i}"}) for i in range(steps)
        ],
        confidence=0.9,
        rationale="because the user asked",
    )
    results = [
        StepResult(
            step=seq.steps[i],
            exit_code=1 if i == failed_at else 0,
            stdout="",
            stderr="boom" if i == failed_at else "",
            reason="command failed" if i == failed_at else None,
        )
        for i in range(steps)
    ]
    store.append(
        Episode(
            timestamp=timestamp,
            transcript=transcript,
            action_sequence=seq,
            results=results,
        )
    )
    store.flush_live_window()


def _memory_frames(booted: Booted) -> list[dict[str, Any]]:
    return [
        frame["memory"] for frame in map(json.loads, booted.lines) if "memory" in frame
    ]


def test_the_episodes_command_emits_real_rows_and_machine_facts(tmp_path):
    """Ticket 25: the Memory page reads the real append-only store through the
    backend; the frame carries rows, counts, store facts and machine facts."""
    booted = _compose(tmp_path)
    store = booted.composition.episode_store
    _persist_episode(store, "open Firefox", steps=2)
    _persist_episode(store, "email Sara", timestamp=1_700_000_060.0, steps=1, failed_at=0)

    outcome = booted.composition.app.stdin_command('{"type":"episodes","limit":50}')

    assert isinstance(outcome, EpisodesListed)
    assert outcome.count == 2
    assert outcome.readable is True

    memory = _memory_frames(booted)[-1]
    assert memory["total"] == 2
    assert memory["store"]["readable"] is True
    assert memory["store"]["count"] == 2
    assert memory["store"]["path"].endswith("episodes.db")
    assert memory["store"]["bytes"] > 0

    newest, oldest = memory["episodes"]
    assert newest["transcript"] == "email Sara"
    assert newest["steps"] == [{"tool": "bash", "args": {"command": "echo 0"}}]
    assert newest["results"][0]["ok"] is False
    assert newest["results"][0]["reason"] == "command failed"
    assert oldest["transcript"] == "open Firefox"
    assert oldest["results"][1]["ok"] is True

    # Machine facts come from the boot profile, not invented defaults.
    assert memory["machine"]["session"] == "unknown"
    assert memory["machine"]["apps"] == 0
    assert memory["machine"]["path_binaries"] == 0
    assert memory["machine"]["common_dirs"] == []


def test_an_empty_store_lists_zero_rows_and_stays_readable(tmp_path):
    booted = _compose(tmp_path)

    outcome = booted.composition.app.stdin_command('{"type":"episodes"}')

    assert isinstance(outcome, EpisodesListed)
    assert outcome.count == 0
    memory = _memory_frames(booted)[-1]
    assert memory["episodes"] == []
    assert memory["store"]["readable"] is True
    assert memory["store"]["count"] == 0


def test_an_unwired_store_is_labelled_unavailable_not_empty():
    """The pure builder names the missing piece; it never pretends an absent
    store is an empty one."""
    frame, outcome = memory_frame(None, None, 50)

    assert isinstance(outcome, EpisodesUnavailable)
    assert outcome.reason
    memory = frame["memory"]
    assert memory["episodes"] == []
    assert memory["total"] is None, "an absent store's count is unknown, not zero"
    assert memory["skipped"] == 0
    assert memory["store"]["readable"] is False
    assert memory["store"]["reason"] == outcome.reason
    assert memory["machine"] is None


class _MidReadStore:
    """A store whose stats read fine but whose page read dies mid-query."""

    @staticmethod
    def stats():
        return EpisodeStats(
            path="/tmp/episodes.db",
            bytes=12,
            count=1,
            readable=True,
            reason=None,
        )

    @staticmethod
    def recent_page(limit):
        return [], None


def test_a_mid_read_failure_is_a_read_failure_never_an_empty_page():
    """Ticket 25 review: when the page read dies, the store facts flip to
    unreadable with a reason and the count is preserved, not zeroed."""
    frame, outcome = memory_frame(_MidReadStore(), None, 50)  # type: ignore[arg-type]

    assert isinstance(outcome, EpisodesUnavailable)
    memory = frame["memory"]
    assert memory["store"]["readable"] is False
    assert (
        memory["store"]["reason"]
        == "the episode store became unreadable while reading rows"
    )
    assert memory["episodes"] == []
    assert memory["total"] == 1
    assert memory["skipped"] == 0
    assert memory["machine"] is None


def _corrupt_one_sequence_json(store, transcript: str) -> None:
    """Damage one stored row the way a broken writer would.

    The store itself never writes UPDATE; a test-only external writer does.
    """
    conn = store._conn
    conn.execute(
        "UPDATE episodes SET sequence_json = '{not json' WHERE transcript = ?",
        (transcript,),
    )
    conn.commit()


def test_a_readable_store_with_no_decodable_rows_is_labelled_not_empty(tmp_path):
    """Ticket 25 review: stats say the store holds an episode; when no row can
    be decoded the frame must not read as "no episodes yet"."""
    booted = _compose(tmp_path)
    store = booted.composition.episode_store
    _persist_episode(store, "open Firefox", steps=2)
    _corrupt_one_sequence_json(store, "open Firefox")

    outcome = booted.composition.app.stdin_command('{"type":"episodes","limit":50}')

    assert isinstance(outcome, EpisodesUnavailable)
    assert "1" in outcome.reason
    assert "none could be read" in outcome.reason
    memory = _memory_frames(booted)[-1]
    assert memory["total"] == 1
    assert memory["episodes"] == []
    assert memory["skipped"] == 1
    assert memory["store"]["readable"] is True, "the store is readable; the page is not"
    assert memory["store"]["count"] == 1
    assert memory["machine"]["home"] == str(Path.home())


def test_a_page_with_some_unreadable_rows_reports_the_skip_count(tmp_path):
    booted = _compose(tmp_path)
    store = booted.composition.episode_store
    _persist_episode(store, "open Firefox", steps=2, timestamp=1_700_000_000.0)
    _persist_episode(store, "email Sara", steps=1, timestamp=1_700_000_060.0)
    _corrupt_one_sequence_json(store, "open Firefox")

    outcome = booted.composition.app.stdin_command('{"type":"episodes","limit":50}')

    assert isinstance(outcome, EpisodesListed)
    assert outcome.count == 1
    assert outcome.skipped == 1
    memory = _memory_frames(booted)[-1]
    assert memory["total"] == 2
    assert len(memory["episodes"]) == 1
    assert memory["episodes"][0]["transcript"] == "email Sara"
    assert memory["skipped"] == 1


# ---------------------------------------------------------------------------
# Ticket 27: the BYOK keys surface
# ---------------------------------------------------------------------------


def _keys_frames(booted: Booted) -> list[dict[str, Any]]:
    return [
        frame["keys"] for frame in map(json.loads, booted.lines) if "keys" in frame
    ]


def _clear_key_env(monkeypatch) -> None:
    for name in ("DEEPGRAM_API_KEY", "GROQ_API_KEY", "NEBIUS_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def _write_keys_file(path: Path, payload: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(path, 0o600)


def _keys_boot(
    tmp_path: Path,
    *,
    additive_keys: dict[str, str] | None = None,
    classifier_api_key: str | None = "test-classifier-key",
    tier1_api_key: str | None = "test-tier1-key",
    groq_api_key: str | None = None,
    spawn=None,
    key_probe=None,
    tier1_replies: list | None = None,
    classifier_replies: list | None = None,
    stt=None,
) -> Booted:
    keys_path = tmp_path / "keys.json"
    if additive_keys is not None:
        _write_keys_file(keys_path, additive_keys)
    tier1 = FakeHttpClient(*(tier1_replies or []))
    interrupt_classifier = FakeHttpClient(*(classifier_replies or []))
    lines: list[str] = []

    def spawn_recorder(target: Callable[[], None]) -> None:
        # Synchronous: the probe completes before stdin_command returns.
        target()

    composed = boot(
        _settings_file(tmp_path),
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=keys_path,
        classifier_api_key=classifier_api_key,
        tier1_api_key=tier1_api_key,
        groq_api_key=groq_api_key,
        seams=ProviderSeams(
            tier1_http=tier1,
            classifier_http=interrupt_classifier,
            controller_runner=GatedRunner(),
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=lines.append,
            spawn_thread=spawn if spawn is not None else spawn_recorder,
            key_probe=key_probe,
            stt=stt,
        ),
    )
    return Booted(
        composition=composed,
        lines=lines,
        tier1=tier1,
        interrupt_classifier=interrupt_classifier,
    )


def test_keys_status_frame_carries_sources_masks_and_counts(tmp_path, monkeypatch):
    """The wire shape the Settings page consumes: per-leg source, masked key,
    store facts — never full key material."""
    _clear_key_env(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "sample-env-groq-key1")
    booted = _keys_boot(tmp_path, additive_keys={"stt": "sample-stt-key7f2a"})
    app = booted.composition.app

    outcome = app.stdin_command('{"type":"keys_status"}')

    assert isinstance(outcome, KeysListed)
    assert outcome.count == 2
    keys = _keys_frames(booted)[-1]
    assert keys["path"] == str(tmp_path / "keys.json")
    assert keys["store"] == {"status": "ok", "reason": None, "mode": "0600"}
    assert [leg["leg"] for leg in keys["legs"]] == [
        "stt",
        "classifier",
        "planner",
    ]
    stt, classifier, planner = keys["legs"]
    assert stt == {
        "leg": "stt",
        "provider": "Deepgram",
        "env": "DEEPGRAM_API_KEY",
        "present": True,
        "masked": "••••••••7f2a",
        "stored": True,
        "source": "key file",
        "last_probe": None,
    }
    assert classifier == {
        "leg": "classifier",
        "provider": "Groq",
        "env": "GROQ_API_KEY",
        "present": True,
        "masked": "••••••••key1",
        "stored": False,
        "source": "environment",
        "last_probe": None,
    }
    assert planner == {
        "leg": "planner",
        "provider": "Nebius Token Factory",
        "env": "NEBIUS_API_KEY",
        "present": False,
        "masked": None,
        "stored": False,
        "source": "absent",
        "last_probe": None,
    }
    assert keys["count"] == 2
    # The file holds one key (stt); the classifier is env-only, so the Data
    # block's "N stored" must say 1 even though two legs are up.
    assert keys["stored"] == 1
    # No leg's full key travels the wire — the mask is the only rendering.
    all_json = json.dumps(booted.lines)
    assert "sample-stt-key7f2a" not in all_json
    assert "sample-env-groq-key1" not in all_json


def test_keys_set_and_remove_update_the_frame_and_the_file(tmp_path, monkeypatch):
    """`keys_set` writes the real file at 0600 and answers with the frame;
    `keys_remove` drops the leg and the count follows."""
    _clear_key_env(monkeypatch)
    booted = _keys_boot(tmp_path, additive_keys={"classifier": "sample-keep-keybbbb"})
    app = booted.composition.app

    outcome = app.stdin_command(
        '{"type":"keys_set","leg":"planner","key":"sample-new-key9a1b"}'
    )

    assert isinstance(outcome, KeysChanged)
    assert outcome.leg.value == "planner"
    assert outcome.present is True
    assert outcome.reason is None
    keys = _keys_frames(booted)[-1]
    by_leg = {leg["leg"]: leg for leg in keys["legs"]}
    assert by_leg["planner"]["present"] is True
    assert by_leg["planner"]["source"] == "key file"
    assert by_leg["planner"]["masked"] == "••••••••9a1b"
    assert keys["count"] == 2
    import stat

    path = tmp_path / "keys.json"
    assert format(stat.S_IMODE(path.stat().st_mode), "04o") == "0600"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "classifier": "sample-keep-keybbbb",
        "planner": "sample-new-key9a1b",
    }
    assert "sample-new-key9a1b" not in json.dumps(_keys_frames(booted))

    removed = app.stdin_command('{"type":"keys_remove","leg":"planner"}')
    assert isinstance(removed, KeysChanged)
    assert removed.present is False
    keys = _keys_frames(booted)[-1]
    assert {leg["leg"]: leg["present"] for leg in keys["legs"]} == {
        "stt": False,
        "classifier": True,
        "planner": False,
    }
    assert keys["count"] == 1
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "classifier": "sample-keep-keybbbb"
    }


def test_keys_probe_runs_off_the_stdin_loop_and_travels_in_the_frame(
    tmp_path, monkeypatch
):
    """The probe runs on the spawn seam (synchronously in this test), the
    result lands in the frame in-process, and no network is touched."""
    _clear_key_env(monkeypatch)
    probed: list[tuple[str, str]] = []

    def stub_probe(leg, key):
        probed.append((leg.value, key))
        return ProbeResult(status="rejected", at=42.0, detail="HTTP 401: bad token")

    spawn_record: list[Callable[[], None]] = []

    def synchronous_spawn(target: Callable[[], None]) -> None:
        spawn_record.append(target)
        target()

    booted = _keys_boot(
        tmp_path,
        additive_keys={"planner": "sample-nebius-token33"},
        spawn=synchronous_spawn,
        key_probe=stub_probe,
    )
    app = booted.composition.app

    outcome = app.stdin_command('{"type":"keys_probe","leg":"planner"}')

    assert isinstance(outcome, KeysProbeStarted)
    assert outcome.leg.value == "planner"
    assert spawn_record, "the probe ran on the spawn seam, not the stdin loop"
    assert probed == [("planner", "sample-nebius-token33")]

    keys = _keys_frames(booted)[-1]
    planner = keys["legs"][2]
    assert planner["last_probe"] == {
        "status": "rejected",
        "at": 42.0,
        "detail": "HTTP 401: bad token",
    }
    # The un-probed legs carry no timestamp sovereignty: null, never stale.
    assert keys["legs"][0]["last_probe"] is None
    assert keys["legs"][1]["last_probe"] is None
    assert "sample-nebius-token33" not in json.dumps(_keys_frames(booted))


def test_keys_probe_with_an_absent_leg_runs_no_probe(
    tmp_path, monkeypatch
):
    """Nothing is probed with no key on the leg: last_probe stays null, the
    frame still describes the honest absence."""
    _clear_key_env(monkeypatch)
    probed: list[tuple[str, str]] = []

    def never_called(leg, key):
        probed.append((leg.value, key))
        raise AssertionError("no probe should run with no resolved key")

    booted = _keys_boot(tmp_path, key_probe=never_called)

    outcome = booted.composition.app.stdin_command(
        '{"type":"keys_probe","leg":"stt"}'
    )

    assert isinstance(outcome, KeysProbeStarted)
    assert probed == []
    keys = _keys_frames(booted)[-1]
    assert keys["legs"][0]["last_probe"] is None
    assert keys["legs"][0]["source"] == "absent"


def test_keys_commands_without_a_wired_sink_degrade_honestly(tmp_path):
    """Same labelled pattern as the Memory page: with no sink the keys
    commands do nothing and say why."""
    from thera.composition import CompositionApp

    app = CompositionApp(
        pipeline=cast(Pipeline, object()),
        barge_in=cast(BargeInController, object()),
        queue=cast(DeferredQueue, object()),
        spawn_thread=lambda target: None,
        keys_store=KeyStore(tmp_path / "keys.json"),
    )
    for line in (
        '{"type":"keys_status"}',
        '{"type":"keys_set","leg":"planner","key":"sample-new-key9a1b"}',
        '{"type":"keys_remove","leg":"planner"}',
    ):
        outcome = app.stdin_command(line)
        assert isinstance(outcome, KeysUnavailable), line
        assert "no keys frame sink wired" in outcome.reason, line
    # The no-sink set mutates nothing: the file was never created.
    assert not (tmp_path / "keys.json").exists()


def test_stored_keys_reach_all_three_legs_at_boot(tmp_path, monkeypatch):
    """Boot's resolution order is wired at the leg end: a key-file key lands
    in the planner / fallback-classifier / STT transports, with no env.
    (A real network touch belongs to probes, not to boot — none happens.)"""
    _clear_key_env(monkeypatch)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    booted = _keys_boot(
        tmp_path,
        additive_keys={
            "stt": "file-stt-keyffff",
            "classifier": "file-groq-keyffff",
            "planner": "file-planner-keyfff",
        },
        classifier_api_key=None,
        tier1_api_key=None,
    )
    composed = booted.composition

    assert composed.keys.get(KeyLeg.PLANNER) == "file-planner-keyfff"
    assert isinstance(composed.classifier, GroqClassifierClient)
    assert composed.classifier.api_key == "file-groq-keyffff"
    assert composed.pipeline._stt.provider_name == "deepgram-streaming"
    assert composed.pipeline._stt.config.api_key == "file-stt-keyffff"


def test_a_stored_groq_key_cannot_displace_a_live_typesafe_key(
    tmp_path, monkeypatch
):
    """TypeSafe stays first: the key-file Groq fallback only ever serves the
    fallback leg."""
    _clear_key_env(monkeypatch)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    booted = _keys_boot(
        tmp_path,
        additive_keys={"classifier": "file-groq-keyffff"},
        classifier_api_key="test-classifier-key",
    )
    assert isinstance(booted.composition.classifier, JevClassifierClient)
    assert booted.composition.classifier.api_key == "test-classifier-key"
    assert "Groq fallback" not in stderr.getvalue()


# ---------------------------------------------------------------------------
# Ticket 27 follow-up: a stored key reconfigures the live clients (no restart)
# ---------------------------------------------------------------------------


def test_keys_set_for_the_planner_replaces_the_live_planner(tmp_path, monkeypatch):
    """A planner key stored after boot is picked up by the NEXT turn: the
    reconfigured planner puts the new key on the wire through the real
    pipeline path (the fake transport records the Authorization header)."""
    _clear_key_env(monkeypatch)
    booted = _keys_boot(tmp_path, tier1_api_key=None)
    composed = booted.composition
    assert booted.tier1 is not None

    # Boot had no planner key anywhere (env and file cleared): the planner
    # fails honestly before it dials, and no call reaches the transport.
    result = composed.app.invoke("open the browser")
    assert result.succeeded is False
    assert booted.tier1.calls == []

    outcome = composed.app.stdin_command(
        '{"type":"keys_set","leg":"planner","key":"sample-new-key9a1b"}'
    )
    assert isinstance(outcome, KeysChanged)
    assert outcome.reason is None

    # The next turn is live on the new key (the fake transport has no canned
    # reply left, so the delegating planner stops after the POST is on the
    # wire — the header is what this test observes).
    composed.app.invoke("open the browser")
    assert len(booted.tier1.calls) == 1
    assert booted.tier1.calls[0]["headers"]["Authorization"] == (
        "Bearer sample-new-key9a1b"
    )
    assert composed.pipeline._planner is not None
    assert composed.pipeline._planner.api_key == "sample-new-key9a1b"  # noqa: SLF001


def test_keys_set_for_the_classifier_swaps_the_barge_in_classifier(
    tmp_path, monkeypatch
):
    """A classifier key stored after boot swaps the barge-in classifier: the
    degraded floor client becomes the Groq fallback that really answers."""
    _clear_key_env(monkeypatch)
    booted = _keys_boot(
        tmp_path,
        classifier_api_key=None,
        classifier_replies=[groq_verdict_reply("steer", False)],
    )
    composed = booted.composition
    assert isinstance(composed.barge_in._classifier, JevClassifierClient)  # noqa: SLF001

    outcome = composed.app.stdin_command(
        '{"type":"keys_set","leg":"classifier","key":"new-groq-keyabcd"}'
    )
    assert isinstance(outcome, KeysChanged)
    assert outcome.reason is None

    classifier = composed.barge_in._classifier  # noqa: SLF001
    assert isinstance(classifier, GroqClassifierClient)
    assert classifier.api_key == "new-groq-keyabcd"
    # The swap is the real next-turn seam: the reconfigured classifier answers
    # through the same injected transport (one canned Groq verdict).
    verdict = classifier.classify_interrupt_detailed("use chromium instead")
    assert verdict.label is InterruptLabel.STEER


def test_keys_remove_of_a_key_file_key_reverts_the_leg_to_degraded(
    tmp_path, monkeypatch
):
    """Removing the stored Groq key reconfigures the barge-in leg back to the
    honest degraded client: it never dials and agrees with the floor."""
    _clear_key_env(monkeypatch)
    booted = _keys_boot(
        tmp_path,
        additive_keys={"classifier": "file-groq-keyffff"},
        classifier_api_key=None,
    )
    composed = booted.composition
    assert booted.interrupt_classifier is not None
    assert isinstance(composed.barge_in._classifier, GroqClassifierClient)  # noqa: SLF001

    outcome = composed.app.stdin_command('{"type":"keys_remove","leg":"classifier"}')
    assert isinstance(outcome, KeysChanged)
    assert outcome.present is False

    classifier = composed.barge_in._classifier  # noqa: SLF001
    assert isinstance(classifier, JevClassifierClient)
    assert classifier.api_key == ""
    assert classifier.is_complete("open the browser") is False
    assert booted.interrupt_classifier.calls == []


def test_an_injected_stt_seam_is_never_replaced_by_apply_keys(tmp_path, monkeypatch):
    """apply_keys only rebuilds the production STT selection: an injected
    `seams.stt` stays in place after a keys_set on the stt leg."""
    _clear_key_env(monkeypatch)

    class _RecordingSTT:
        def __init__(self) -> None:
            self.calls = 0

        def transcribe(self, audio: bytes) -> str:
            self.calls += 1
            return "unused"

    injected = _RecordingSTT()
    booted = _keys_boot(tmp_path, stt=injected)
    composed = booted.composition
    assert composed.pipeline._stt is injected  # noqa: SLF001

    outcome = composed.app.stdin_command(
        '{"type":"keys_set","leg":"stt","key":"sample-stt-key7f2a"}'
    )
    assert isinstance(outcome, KeysChanged)
    assert outcome.reason is None

    assert composed.pipeline._stt is injected, (  # noqa: SLF001
        "the injected STT seam must never be replaced by apply_keys"
    )
    assert injected.calls == 0


def test_a_failed_write_does_not_swap_anything(tmp_path, monkeypatch):
    """A store write that failed leaves every live client exactly as boot
    built it — the frame still reports the honest stored state."""
    from thera.keys import KeySaveResult

    _clear_key_env(monkeypatch)
    booted = _keys_boot(tmp_path, tier1_api_key=None)
    composed = booted.composition
    planner_before = composed.pipeline._planner  # noqa: SLF001
    stt_before = composed.pipeline._stt  # noqa: SLF001
    classifier_before = composed.barge_in._classifier  # noqa: SLF001

    def refused(leg, key):  # noqa: ANN001 - test double
        return KeySaveResult(saved=False, reason="could not write keys: refused")

    monkeypatch.setattr(composed.keys, "set", refused)

    outcome = composed.app.stdin_command(
        '{"type":"keys_set","leg":"planner","key":"sample-new-key9a1b"}'
    )
    assert isinstance(outcome, KeysChanged)
    assert outcome.changed is False, "a refused write changed nothing"
    assert outcome.reason == "could not write keys: refused"

    assert composed.pipeline._planner is planner_before  # noqa: SLF001
    assert composed.pipeline._stt is stt_before  # noqa: SLF001
    assert composed.barge_in._classifier is classifier_before  # noqa: SLF001
    keys = _keys_frames(booted)[-1]
    by_leg = {leg["leg"]: leg for leg in keys["legs"]}
    assert by_leg["planner"]["present"] is False
    assert by_leg["planner"]["source"] == "absent"


def test_a_no_op_remove_does_not_reconfigure(tmp_path, monkeypatch):
    """The store answers a removal of an already-absent leg with
    saved=True plus a reason: nothing changed, so no client is swapped."""
    _clear_key_env(monkeypatch)
    booted = _keys_boot(tmp_path, tier1_api_key=None)
    composed = booted.composition
    planner_before = composed.pipeline._planner  # noqa: SLF001

    outcome = composed.app.stdin_command('{"type":"keys_remove","leg":"planner"}')
    assert isinstance(outcome, KeysChanged)
    assert outcome.present is False
    assert outcome.changed is False, "a no-op remove changed nothing"
    assert "no stored key" in (outcome.reason or "")

    assert composed.pipeline._planner is planner_before  # noqa: SLF001


def test_boot_time_explicit_pins_still_win_over_a_stored_key_after_apply(
    tmp_path, monkeypatch
):
    """The boot pins survive an applied key set: an explicit empty
    classifier pin keeps the floor (never the Groq fallback), and an
    explicit/planner-empty pin keeps its value — stored keys never
    displace them."""
    _clear_key_env(monkeypatch)

    # Explicit non-empty planner pin + explicit empty classifier pin.
    booted = _keys_boot(tmp_path, classifier_api_key="", tier1_api_key="test-tier1-key")
    composed = booted.composition
    assert booted.tier1 is not None
    for line in (
        '{"type":"keys_set","leg":"classifier","key":"stored-groq-key1"}',
        '{"type":"keys_set","leg":"planner","key":"stored-planner-key1"}',
    ):
        outcome = composed.app.stdin_command(line)
        assert isinstance(outcome, KeysChanged), line
        assert outcome.reason is None, line

    classifier = composed.barge_in._classifier  # noqa: SLF001
    assert isinstance(classifier, JevClassifierClient)
    assert classifier.api_key == "", "the explicit empty pin must survive"
    composed.app.invoke("open the browser")
    assert booted.tier1.calls[0]["headers"]["Authorization"] == "Bearer test-tier1-key"

    # Explicit empty planner pin: the stored key must not un-pin it either.
    booted2 = _keys_boot(tmp_path, classifier_api_key="test-classifier-key",
                         tier1_api_key="")
    composed2 = booted2.composition
    assert booted2.tier1 is not None
    outcome = composed2.app.stdin_command(
        '{"type":"keys_set","leg":"planner","key":"stored-planner-key1"}'
    )
    assert isinstance(outcome, KeysChanged)
    assert composed2.pipeline._planner.api_key == ""  # noqa: SLF001
    result = composed2.app.invoke("open the browser")
    assert result.succeeded is False
    # The pin keeps the no-key planner honestly off: nothing is dialed.
    assert booted2.tier1.calls == []


def test_apply_keys_swaps_the_endpointing_accelerator_too(tmp_path, monkeypatch):
    """Boot hands the same classifier object to endpointing (early-fire) and
    barge-in; a key change must swap both, or the voice path would keep
    accelerating on the old client while the interrupt leg is live."""
    _clear_key_env(monkeypatch)
    booted = _keys_boot(
        tmp_path,
        classifier_api_key=None,
        classifier_replies=[groq_verdict_reply("steer", False)],
    )
    composed = booted.composition
    assert isinstance(
        composed.pipeline._endpointing._classifier,  # noqa: SLF001
        JevClassifierClient,
    )

    outcome = composed.app.stdin_command(
        '{"type":"keys_set","leg":"classifier","key":"new-groq-keyabcd"}'
    )
    assert isinstance(outcome, KeysChanged)
    assert outcome.changed is True

    endpoint_classifier = composed.pipeline._endpointing._classifier  # noqa: SLF001
    assert isinstance(endpoint_classifier, GroqClassifierClient)
    assert endpoint_classifier.api_key == "new-groq-keyabcd"
    assert (
        endpoint_classifier is composed.barge_in._classifier  # noqa: SLF001
    ), "both consumers must be rebuilt onto the same live classifier"


def test_replacing_a_key_clears_the_old_probes_green(tmp_path, monkeypatch):
    """A probe answers for *one* key. Swapping the key must drop its result,
    or the Settings row would show the previous key's green as if the new key
    had been tested — the cached green the design forbids."""
    _clear_key_env(monkeypatch)
    probed: list[tuple[str, str]] = []

    def probe(leg, key):  # noqa: ANN001 - test double
        probed.append((leg.value, key))
        return ProbeResult(status="ok", at=1_700_000_000.0, detail=None)

    booted = _keys_boot(
        tmp_path,
        additive_keys={"planner": "old-planner-key1"},
        tier1_api_key=None,
        key_probe=probe,
    )
    composed = booted.composition

    composed.app.stdin_command('{"type":"keys_probe","leg":"planner"}')
    planner = {leg["leg"]: leg for leg in _keys_frames(booted)[-1]["legs"]}["planner"]
    assert planner["last_probe"]["status"] == "ok"
    assert probed == [("planner", "old-planner-key1")]

    composed.app.stdin_command(
        '{"type":"keys_set","leg":"planner","key":"new-planner-key2"}'
    )
    planner = {leg["leg"]: leg for leg in _keys_frames(booted)[-1]["legs"]}["planner"]
    assert planner["masked"].endswith("key2")
    assert planner["last_probe"] is None, "the old key's green must not survive"

    # The next probe belongs to the new key, and only then does green return.
    composed.app.stdin_command('{"type":"keys_probe","leg":"planner"}')
    planner = {leg["leg"]: leg for leg in _keys_frames(booted)[-1]["legs"]}["planner"]
    assert planner["last_probe"]["status"] == "ok"
    assert probed[-1] == ("planner", "new-planner-key2")


def test_removing_a_key_clears_its_probe(tmp_path, monkeypatch):
    """A removed key's probe says nothing about the environment fallback (or
    the absence) that serves the leg afterwards."""
    _clear_key_env(monkeypatch)

    def probe(leg, key):  # noqa: ANN001 - test double
        return ProbeResult(status="ok", at=1_700_000_000.0, detail=None)

    booted = _keys_boot(
        tmp_path,
        additive_keys={"classifier": "file-groq-keyffff"},
        classifier_api_key=None,
        key_probe=probe,
    )
    composed = booted.composition
    composed.app.stdin_command('{"type":"keys_probe","leg":"classifier"}')
    classifier = {
        leg["leg"]: leg for leg in _keys_frames(booted)[-1]["legs"]
    }["classifier"]
    assert classifier["last_probe"]["status"] == "ok"

    composed.app.stdin_command('{"type":"keys_remove","leg":"classifier"}')
    classifier = {
        leg["leg"]: leg for leg in _keys_frames(booted)[-1]["legs"]
    }["classifier"]
    assert classifier["present"] is False
    assert classifier["last_probe"] is None


def test_a_probe_that_finishes_after_a_key_change_is_discarded(tmp_path, monkeypatch):
    """The request belongs to the key it was handed. If the user replaces the
    key while a probe is in flight, the late answer must not be stored for the
    new key — the guard closes the set/remove-vs-probe-finish ordering (the
    set/remove invalidation closes the other one)."""
    _clear_key_env(monkeypatch)
    holder: dict[str, object] = {}

    def probe(leg, key):  # noqa: ANN001 - test double
        # The user replaces the key while the (possibly 10 s) request runs.
        app = holder["app"]
        assert hasattr(app, "stdin_command")
        app.stdin_command(  # type: ignore[union-attr]
            '{"type":"keys_set","leg":"planner","key":"newer-planner-key2"}'
        )
        return ProbeResult(status="ok", at=1_700_000_000.0, detail=None)

    booted = _keys_boot(
        tmp_path,
        additive_keys={"planner": "old-planner-key1"},
        tier1_api_key=None,
        key_probe=probe,
    )
    holder["app"] = booted.composition.app

    booted.composition.app.stdin_command('{"type":"keys_probe","leg":"planner"}')

    planner = {leg["leg"]: leg for leg in _keys_frames(booted)[-1]["legs"]}["planner"]
    assert planner["masked"].endswith("key2")
    assert planner["last_probe"] is None, "the old key's ok must not attach to the new key"


# ---------------------------------------------------------------------------
# Ticket 26: the typed settings surface
# ---------------------------------------------------------------------------


def _settings_frames(booted: Booted) -> list[dict[str, Any]]:
    return [
        frame["settings"]
        for frame in map(json.loads, booted.lines)
        if "settings" in frame
    ]


def test_settings_status_frame_carries_values_snapshot_paths_and_store(tmp_path):
    booted = _compose(tmp_path, settings={"voice_capture": False, "input_modes": "wake-word"})
    app = booted.composition.app

    outcome = app.stdin_command('{"type":"settings_status"}')

    assert isinstance(outcome, SettingsListed)
    settings = _settings_frames(booted)[-1]
    assert settings["path"] == str(tmp_path / "settings.json")
    assert settings["values"]["input_modes"] == "wake-word"
    assert settings["values"]["voice_capture"] is False
    # The boot snapshot is exactly what this process is running with.
    assert settings["boot_values"] == settings["values"]
    assert settings["store"] == {"status": "ok", "reason": None, "warnings": []}
    assert settings["last_save"] is None
    assert settings["paths"] == {
        "keys": str(tmp_path / "keys.json"),
        "settings": str(tmp_path / "settings.json"),
        "profile": str(tmp_path / "pc_profile.json"),
        "episodes": str(tmp_path / "memory" / "episodes.db"),
    }
    assert settings["home"] == str(Path.home())


def test_settings_set_writes_the_file_and_keeps_the_boot_snapshot(tmp_path):
    booted = _compose(tmp_path)
    app = booted.composition.app
    booted.lines.clear()

    outcome = app.stdin_command(
        '{"type":"settings_set","field":"voice_capture","value":true}'
    )

    assert isinstance(outcome, SettingsChanged)
    assert outcome.field == "voice_capture"
    assert outcome.saved is True
    assert outcome.reason is None
    settings = _settings_frames(booted)[-1]
    assert settings["values"]["voice_capture"] is True
    # Boot started with the default false; the page needs this difference to
    # say "applies next launch" honestly.
    assert settings["boot_values"]["voice_capture"] is False
    assert settings["last_save"]["field"] == "voice_capture"
    assert settings["last_save"]["saved"] is True
    assert isinstance(settings["last_save"]["at"], float)
    assert settings["last_save"]["reason"] is None
    on_disk = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["voice_capture"] is True
    assert on_disk["input_modes"] == "hold-to-talk"


def test_a_refused_settings_write_keeps_the_reason_and_the_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"voice_capture": "yes"}', encoding="utf-8")
    booted = _compose(tmp_path)
    app = booted.composition.app

    listed = app.stdin_command('{"type":"settings_status"}')
    assert isinstance(listed, SettingsListed)
    before = _settings_frames(booted)[-1]
    assert before["store"]["status"] == "corrupt"
    assert "voice_capture" in before["store"]["reason"]

    outcome = app.stdin_command(
        '{"type":"settings_set","field":"voice_capture","value":true}'
    )

    assert isinstance(outcome, SettingsChanged)
    assert outcome.saved is False
    assert outcome.reason is not None
    settings = _settings_frames(booted)[-1]
    assert settings["store"]["status"] == "corrupt"
    assert settings["last_save"] == {
        "field": "voice_capture",
        "saved": False,
        "at": None,
        "reason": outcome.reason,
    }
    # A corrupt file is never silently overwritten.
    assert path.read_text(encoding="utf-8") == '{"voice_capture": "yes"}'


def test_an_invalid_settings_value_changes_nothing_and_names_the_field(tmp_path):
    booted = _compose(tmp_path)
    app = booted.composition.app

    outcome = app.stdin_command(
        '{"type":"settings_set","field":"input_modes","value":"telepathy"}'
    )

    assert isinstance(outcome, SettingsChanged)
    assert outcome.saved is False
    assert outcome.reason is not None
    assert "input_modes" in outcome.reason
    settings = _settings_frames(booted)[-1]
    assert settings["values"]["input_modes"] == "hold-to-talk"
    assert settings["last_save"]["saved"] is False
    assert settings["last_save"]["reason"] == outcome.reason


def test_unknown_settings_keys_are_reported_as_a_warning(tmp_path):
    booted = _compose(tmp_path, settings={"future_flag": True})
    app = booted.composition.app

    app.stdin_command('{"type":"settings_status"}')

    settings = _settings_frames(booted)[-1]
    assert settings["store"]["warnings"] == ["unknown setting key(s) kept: future_flag"]
    assert settings["values"]["voice_capture"] is False


def test_settings_commands_without_a_wired_sink_degrade_honestly(tmp_path):
    app = CompositionApp(
        pipeline=cast(Pipeline, object()),
        barge_in=cast(BargeInController, object()),
        queue=DeferredQueue(),
        settings_store=SettingsStore(path=tmp_path / "settings.json"),
    )
    assert app.stdin_command('{"type":"settings_status"}') == SettingsUnavailable(
        "no settings frame sink wired"
    )
    assert app.stdin_command(
        '{"type":"settings_set","field":"voice_capture","value":true}'
    ) == SettingsUnavailable("no settings frame sink wired")
