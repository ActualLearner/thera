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
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from thera.classifier.groq_client import GroqClassifierClient
from thera.classifier.jev_client import JevClassifierClient
from thera.composition import (
    Composition,
    CompositionApp,
    EpisodesListed,
    EpisodesUnavailable,
    ProviderSeams,
    boot,
    memory_frame,
)
from thera.contracts import ActionSequence, Episode, InterruptLabel, Step, StepResult
from thera.execution.executor import Executor
from thera.execution.linux import LinuxController
from thera.interrupts.barge_in import BargeInController, Ignore
from thera.memory.episodes import EpisodeStore
from thera.memory.search import MemorySearchService
from thera.planning.tier1 import Tier1Planner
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
        return {
            "path": "/tmp/episodes.db",
            "bytes": 12,
            "count": 1,
            "readable": True,
            "reason": None,
        }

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
