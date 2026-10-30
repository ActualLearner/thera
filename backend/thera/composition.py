"""Composition root (ticket 18): one function builds the real Thera backend.

``boot()`` is the production constructor every milestone-1 seam listed as
pending: typed settings (seeded on first save), the PC profile rebuilt at
boot (ADR-0002), the ``episodes.db`` Long-Term Store, ``memory_search``
handed to the Tier-1 planner, the real provider clients — the classifier
leg selected keyless-first (TypeSafe key → Jev; else ``GROQ_API_KEY`` → the
free Groq fallback, ticket 23/ADR-0007 addendum; else the honest degraded
Jev client that agrees with the VAD floor) —, the Pipeline composed
with the chat relay, the transcript-level barge-in controller, the deferred
queue, and the ``AbortToken`` wired to the real
``LinuxController.kill_current_step`` kill path. Ticket-16 warm/X11 are built
only behind their settings flags so a wrong machine never loses the spawn
fallback.

Nothing here is optional machinery: the returned :class:`Composition` holds
every composed seam so a caller (and the tests) can inspect the wiring, and
:class:`CompositionApp` is the interactive entry surface — typed goal
(``invoke``), transcript-level utterance (``utterance``), one sidecar stdin
line (``stdin_command``): HUD cancels, runtime typed goals (``invoke``), and
transcript-level barge-in lines (``utterance``; ticket 19). The mic capture
front-end is composed only behind the ``voice_capture`` settings flag (default
off): :class:`~thera.audio.capture.MicCaptureService` started on its own
thread; the voice entry calls the audio side's
:class:`~thera.audio.endpointing.EndpointingController`-decided turns
(ticket 19), serialized with typed turns by one lock.

All machine-external seams stay injectable through :class:`ProviderSeams`:
tests boot the real composition with fake provider HTTP, a gated controller
runner and a canned profile builder — zero network, zero processes, zero
sleeps (A2). Production callers pass nothing and get the real defaults.

Not composed here (honest pending): the grounding resolver — its real
constructor performs on-demand desktop/Chrome probes, which belong to a
dispatched ``gui_click``, not to boot, so ``LinuxController`` keeps its honest
``no_grounding`` fallback (a resolver can be injected per-seam) — and the
Vision Gate / Tier-2 escalation loop (milestone-2).
"""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Protocol,
    assert_never,
    cast,
)

from thera.audio.capture import (
    CaptureCause,
    CaptureStart,
    FrameReader,
    MicAudioSource,
    MicCaptureDegraded,
    MicCaptureService,
    MicCaptureStarted,
    SpeechFlags,
    start_mic_capture,
)
from thera.audio.endpointing import EndpointingController
from thera.audio.stt import DEEPGRAM_CONSOLE_URL, DeepgramConfig, ParakeetConfig, StreamingSTT
from thera.chatlog import AnyChatRecord, ChatLog, ChatRecord, chat_frame
from thera.classifier.groq_client import (
    ENV_API_KEY as GROQ_API_KEY_ENV,
    GroqClassifierClient,
)
from thera.classifier.jev_client import (
    ENV_API_KEY as TYPESAFE_API_KEY_ENV,
    JevClassifierClient,
)
from thera.contracts import GroundingResolver, HudEvent
from thera.execution.abort import AbortToken
from thera.execution.executor import Executor
from thera.execution.linux import LinuxController, Runner
from thera.execution.pipeline import Pipeline, PipelineResult
from thera.grounding.warm import CdpWarmup, WarmService, WarmSession
from thera.interrupts.barge_in import BargeInController, InterruptOutcome
from thera.memory.episodes import EpisodeStore, default_episodes_path
from thera.memory.pc_profile import (
    PcProfile,
    boot_pc_profile,
    default_profile_path,
)
from thera.memory.search import MemorySearchService
from thera.memory.state import PcStateSnapshot, pc_state_snapshot
from thera.planning.tier1 import Tier1Planner
from thera.queue.deferred import (
    CancelGoalCommand,
    DeferredQueue,
    Dropped,
    EpisodesCommand,
    InterruptCommand,
    InvalidSidecarCommand,
    InvokeGoalCommand,
    InvokeNow,
    QueueOutcome,
    Queued,
    UtteranceCommand,
    VoiceIgnored,
    parse_sidecar_command,
)
from thera.settings import SettingsStatus, SettingsStore, default_settings_path

if TYPE_CHECKING:  # pragma: no cover - typing only
    from thera.execution.x11 import X11CommandSink


# ---------------------------------------------------------------------------
# The sidecar stdout wire
# ---------------------------------------------------------------------------


class FrameWriter:
    """Thread-safe JSON-line writer for the backend → shell stdout stream.

    All three frame families (frozen ``HudEvent`` dicts, queue snapshots,
    chat records) go through one lock so a frame is never interleaved
    mid-line when the pipeline thread and the audio thread write together —
    the same guarantee ``fake_backend.py`` gave the shell.

    A dead transport (closed stdout, dead shell) is external trouble (A3):
    write failures are reported to stderr and never raised into the pipeline
    or the queue.
    """

    def __init__(
        self,
        write: Callable[[str], None],
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._write = write
        self._lock = threading.Lock()
        self._on_error = on_error or _default_wire_error

    def write_frame(self, frame: dict[str, Any]) -> None:
        line = json.dumps(frame, ensure_ascii=False) + "\n"
        try:
            with self._lock:
                self._write(line)
        except Exception as exc:
            # The shell can die at any moment; the turn must not die with it.
            self._on_error(f"stdout frame write failed: {exc}")


def _default_wire_error(message: str) -> None:
    try:
        sys.stderr.write(f"[thera-backend] {message}\n")
        sys.stderr.flush()
    except Exception:  # pragma: no cover - even stderr is gone: nothing to report
        pass


def event_frame(event: HudEvent) -> dict[str, Any]:
    """The stdout dict for one frozen ``HudEvent``.

    Mirrors the Rust ``HudEvent`` serde shape (``None`` fields omitted, same
    as ``skip_serializing_if``). The schema authority is the frozen contract
    plus the Rust mirror in ``src-tauri/src/ipc.rs``; this stays a plain dict
    because the Python side only ever *produces* frames, and ``HudEvent``
    itself (contracts.py) is frozen against type-driven rewrites.
    """
    frame: dict[str, Any] = {"state": event.state.value}
    for field in ("transcript", "step_index", "step_total", "detail"):
        value = getattr(event, field)
        if value is not None:
            frame[field] = value
    return frame


def record_frame(record: ChatRecord) -> dict[str, Any]:
    """ChatLog's sink seam: one chat/audit record → its stdout wire frame.

    ``chat_frame`` declares the closed five-variant union; ``ChatLog``
    addresses records by their shared base (every variant *is* one), so this
    cast is the declared bridge — the union is exhaustive over the same
    variants, and a new record kind fails in ``chat_frame``'s encoder, not
    silently here.
    """
    return chat_frame(cast(AnyChatRecord, record))


# ---------------------------------------------------------------------------
# Injectable machine seams
# ---------------------------------------------------------------------------


class HttpPost(Protocol):
    """The one HTTP seam both provider clients take.

    Typed wider than :mod:`thera.planning.tier1`'s and
    :mod:`thera.classifier.jev_client`'s protocols only so a single injected
    fake type-satisfies both; production never injects it.
    """

    def post(self, url: str, **kwargs: Any) -> Any: ...


class Transcriber(Protocol):
    """The pipeline STT seam (ticket-01 shape: one blob → one transcript).

    Real delegate (``None`` in :class:`ProviderSeams`): ``StreamingSTT
    .from_env()`` selects the Deepgram streaming transport whenever
    ``DEEPGRAM_API_KEY`` is set (ticket 22) — the committed final transcript
    of the turn, not a partial; without that key, the honest
    ``StubParakeetTransport`` stays selected (Nebius Parakeet is still
    design intent until its wire protocol is confirmed). A test injects a
    canned transcriber so the voice path can be driven end to end
    hermetically.
    """

    def transcribe(self, audio: bytes) -> str: ...


@dataclass(frozen=True)
class ProviderSeams:
    """The machine-external seams boot can replace (tests inject fakes).

    Per field, ``None`` selects the production default unless the note says
    otherwise:

    - ``tier1_http`` / ``classifier_http``: the real clients build
      ``httpx.Client`` for their own endpoints (transport + timeout); neither
      is constructed with network I/O at boot.
    - ``controller_runner``: the real default is
      :class:`~thera.execution.linux.PopenRunner` (spawn + live kill seam).
    - ``profile_builder``: the real default is the full machine scan.
    - ``memory_snapshot``: the real default is a real ``wmctrl -lp`` snapshot
      (deictic liveness; planning itself does not consult it in this build).
    - ``warm_open_session``: the real default discovers Chrome over CDP —
      only when a warm is actually scheduled.
    - ``frame_write``: the real default is the sidecar's own stdout.
    - ``resolver``: the not-a-default default. ``None`` keeps
      ``LinuxController`` without a grounding resolver (honest
      ``no_grounding`` on ``gui_click``); a caller may inject one without
      boot gaining its real builder.
    - ``stt``: the voice-path STT seam. ``None`` keeps the production
      ``StreamingSTT.from_env()`` selection: ``DEEPGRAM_API_KEY`` → the real
      Deepgram streaming transport (ticket 22); otherwise the honest
      Parakeet stub, unchanged from before ticket 22.
    - ``frame_reader`` / ``speech_flags``: the ticket-19 capture seams.
      ``None`` keeps the real device defaults (``sounddevice`` capture,
      ``webrtcvad`` flags; only when the ``voice_capture`` settings flag is
      on and the ``audio`` extra is importable).
    - ``spawn_thread``: where the voice-capture loop and the typed-goal
      workers are started. ``None`` → real daemon threads; tests inject a
      recorder so no thread is ever started and no turn runs unexpectedly
      (A2).
    """

    tier1_http: HttpPost | None = None
    classifier_http: HttpPost | None = None
    controller_runner: Runner | None = None
    profile_builder: Callable[[], PcProfile] | None = None
    memory_snapshot: Callable[[], PcStateSnapshot | None] | None = None
    warm_open_session: Callable[[object], WarmSession] | None = None
    frame_write: Callable[[str], None] | None = None
    resolver: GroundingResolver | None = None
    stt: Transcriber | None = None
    frame_reader: FrameReader | None = None
    speech_flags: SpeechFlags | None = None
    spawn_thread: Callable[[Callable[[], None]], None] | None = None


@dataclass(frozen=True)
class Composition:
    """Everything ``boot`` built, addressable for wiring checks and tests."""

    settings: SettingsStore
    #: The classifier leg boot selected (ticket 23): the Jev client when a
    #: TypeSafe key resolves, the Groq fallback when only `GROQ_API_KEY`
    #: exists, or the degraded floor-agreeing Jev client with no key.
    classifier: JevClassifierClient | GroqClassifierClient
    endpointing: EndpointingController
    memory: MemorySearchService
    episode_store: EpisodeStore
    pc_profile: dict[str, Any] | None
    controller: LinuxController
    executor: Executor
    barge_in: BargeInController
    queue: DeferredQueue
    chat: ChatLog
    planner: Tier1Planner
    pipeline: Pipeline
    app: "CompositionApp"
    seams: ProviderSeams
    warm: WarmService | None = None
    x11_pool: "X11CommandSink | None" = None
    #: Ticket 19: the mic capture front-end started at boot, or the labelled
    #: degradation saying why it could not be (extra missing, device trouble).
    #: ``None`` when the ``voice_capture`` settings flag is off.
    voice: CaptureStart | None = None


# ---------------------------------------------------------------------------
# The interactive entry surface
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TypedGoalStarted:
    """The typed goal runs now, on its own worker thread (protocol loop free)."""

    goal: str


@dataclass(frozen=True)
class TypedGoalQueued:
    """A turn is in flight; the goal joined the deferred FIFO (auto-drains)."""

    goal: str
    reason: str


@dataclass(frozen=True)
class TypedGoalDropped:
    """The goal was refused (blank or full FIFO) with the queue's reason."""

    goal: str
    reason: str


TypedGoalOutcome = TypedGoalStarted | TypedGoalQueued | TypedGoalDropped


@dataclass(frozen=True)
class InterruptRequested:
    """The user explicitly interrupted the running turn (Stop / Alt+M).

    ``killed_step`` is the AbortToken's honest answer: True only when a live
    step was actually killed; False when the sequence was between steps (the
    Executor still stops at the next boundary) or no latch was wired.
    """

    killed_step: bool
    reason: str | None = None


@dataclass(frozen=True)
class EpisodesListed:
    """The Memory page's read succeeded.

    ``count`` rows were emitted; ``skipped`` is how many rows in the fetched
    page the store wrote but could not reconstruct (0 when every row decoded).
    """

    count: int
    readable: bool
    skipped: int = 0


@dataclass(frozen=True)
class EpisodesUnavailable:
    """The Memory page's read could not happen; ``reason`` names the gap."""

    reason: str


EpisodesOutcome = EpisodesListed | EpisodesUnavailable


def _machine_summary(profile: dict[str, Any] | None) -> dict[str, Any] | None:
    """Counts from the boot PC profile, or None when no profile was built.

    Counts only — never a fabricated app or binary name. The Memory page
    shows these as machine facts, not as anything Thera inferred.
    """
    if profile is None:
        return None
    desktop = profile.get("desktop_apps") or []
    flatpak = profile.get("flatpak_apps") or []
    path_binaries = profile.get("path_binaries") or []
    common_dirs = profile.get("common_dirs") or []
    return {
        "session": profile.get("session_type") or "unknown",
        "apps": len(desktop),
        "flatpak": len(flatpak),
        "path_binaries": len(path_binaries),
        "common_dirs": list(common_dirs),
        "generated_at": profile.get("generated_at"),
        # The real home, so the HUD can shorten project paths without
        # inventing a `~` for a directory it only guessed at.
        "home": str(Path.home()),
    }


def _episode_frame(episode: Any) -> dict[str, Any]:
    """One stored episode as the HUD sees it.

    Only fields the store actually wrote are carried. ``ok`` is derived from
    the recorded exit code and reason; the verdict itself is not stored, so
    the HUD must not claim one.
    """
    sequence = episode.action_sequence
    return {
        "timestamp": episode.timestamp,
        "transcript": episode.transcript,
        "confidence": sequence.confidence,
        "rationale": sequence.rationale,
        "steps": [
            {"tool": step.tool, "args": step.args} for step in sequence.steps
        ],
        "results": [
            {
                "tool": result.step.tool,
                "args": result.step.args,
                "exit_code": result.exit_code,
                "reason": result.reason,
                "ok": result.exit_code == 0 and result.reason is None,
            }
            for result in episode.results
        ],
    }


def memory_frame(
    store: EpisodeStore | None,
    profile: dict[str, Any] | None,
    limit: int,
) -> tuple[dict[str, Any], EpisodesOutcome]:
    """Build the Memory page frame and its honest outcome (ticket 25).

    An absent or unreadable store is ``EpisodesUnavailable`` with a reason;
    an empty-but-readable store is ``EpisodesListed(count=0)``; and a readable
    store none of whose fetched rows can be decoded is also
    ``EpisodesUnavailable`` — ``total`` still says the store holds episodes,
    so the page must never read as "no episodes yet". ``skipped`` carries the
    per-page decode-failure count; an absent or unreadable store reports 0,
    because no page was read at all.
    """
    machine = _machine_summary(profile)
    if store is None:
        reason = "episode store is not wired"
        return (
            {
                "memory": {
                    "store": {
                        "path": None,
                        "bytes": None,
                        "count": None,
                        "readable": False,
                        "reason": reason,
                    },
                    "episodes": [],
                    "total": None,
                    "skipped": 0,
                    "machine": machine,
                }
            },
            EpisodesUnavailable(reason),
        )

    stats = store.stats()
    readable = bool(stats.get("readable"))
    if not readable:
        return (
            {
                "memory": {
                    "store": stats,
                    "episodes": [],
                    "total": None,
                    "skipped": 0,
                    "machine": machine,
                }
            },
            EpisodesUnavailable(
                str(stats.get("reason") or "episode store unreadable")
            ),
        )

    episodes, skipped = store.recent_page(limit)
    raw_count = stats.get("count")
    total: int | None = raw_count if isinstance(raw_count, int) else None
    if skipped is None:
        # The page read itself failed. The store facts flip to unreadable with
        # a reason; the row count is preserved, never zeroed.
        facts = dict(stats)
        facts["readable"] = False
        facts["reason"] = "the episode store became unreadable while reading rows"
        return (
            {
                "memory": {
                    "store": facts,
                    "episodes": [],
                    "total": total,
                    "skipped": 0,
                    "machine": machine,
                }
            },
            EpisodesUnavailable(str(facts["reason"])),
        )

    frame: dict[str, Any] = {
        "memory": {
            "store": stats,
            "episodes": [_episode_frame(episode) for episode in episodes],
            "total": total,
            "skipped": skipped,
            "machine": machine,
        }
    }
    if total is not None and total > 0 and not episodes:
        # The store is readable and says it holds episodes, yet no fetched row
        # could be reconstructed: the page is not, and says so by name.
        reason = f"the episode store reports {total} episode(s), but none could be read"
        return frame, EpisodesUnavailable(reason)
    return frame, EpisodesListed(count=len(episodes), readable=True, skipped=skipped)


def _spawn_daemon_thread(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name="thera-typed-goal", daemon=True).start()


class CompositionApp:
    """The runtime entries the sidecar protocol (and the audio side) call.

    Thread model: ``invoke`` runs whole turns on its caller's thread (the
    voice path arrives on the audio side, and the queue drain runs inside
    that same turn). ``utterance`` and ``stdin_command`` are the
    cross-thread entries — the barge-in controller and the deferred queue
    serialize their own state.

    Ticket 19: at most one turn runs at a time, serialized by an internal
    turn lock the composition owns. A runtime typed goal from stdin runs on
    its own worker thread (spawn seam) so the protocol loop is never blocked
    by a turn; a goal arriving while a turn is in flight joins the deferred
    FIFO and drains automatically with that turn — the same words the
    barge-in path would slot it into.
    """

    def __init__(
        self,
        *,
        pipeline: Pipeline,
        barge_in: BargeInController,
        queue: DeferredQueue,
        spawn_thread: Callable[[Callable[[], None]], None] | None = None,
        abort_token: AbortToken | None = None,
        episode_store: EpisodeStore | None = None,
        pc_profile: dict[str, Any] | None = None,
        memory_emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._pipeline = pipeline
        self._barge_in = barge_in
        self._queue = queue
        self._abort_token = abort_token
        self._episode_store = episode_store
        self._pc_profile = pc_profile
        self._memory_emit = memory_emit
        self._spawn_thread = (
            spawn_thread if spawn_thread is not None else _spawn_daemon_thread
        )
        self._turn_lock = threading.Lock()

    @property
    def pipeline(self) -> Pipeline:
        return self._pipeline

    def invoke(self, transcript: str) -> PipelineResult:
        """One typed goal: plan → execute → chat records → drained queue."""
        return self._pipeline.handle_transcript(transcript)

    def utterance(self, transcript: str) -> QueueOutcome | InterruptOutcome:
        """One transcript-level utterance during (or around) a turn.

        The narrow cancel-everything voice grammar is checked BEFORE the
        interrupt classifier (ticket 11's rule: the frozen label set has no
        cancel label, and acting on more than was asked is worse than
        missing the grammar); everything else is barge-in territory.
        """
        decision = self._queue.voice_cancel(transcript)
        if isinstance(decision, VoiceIgnored):
            return self._barge_in.observe(transcript)
        return decision

    def interrupt(self) -> InterruptRequested:
        """Stop the running turn through the shared AbortToken.

        No classifier and no transcript: Stop / Alt+M is explicit user
        intent, so it goes straight to the same latch the barge-in kill path
        uses. A missing latch is reported honestly (``killed_step=False`` plus
        the reason) rather than pretending the turn stopped. The Executor
        ends the sequence ``stopped`` and the turn's queue drain then runs the
        first deferred goal.
        """
        if self._abort_token is None:
            return InterruptRequested(
                killed_step=False, reason="no abort latch wired"
            )
        return InterruptRequested(killed_step=self._abort_token.request())

    def episodes(self, limit: int) -> EpisodesOutcome:
        """Read the real append-only store for the Memory page (ticket 25).

        The backend owns ``episodes.db``; the HUD never opens SQLite. The
        frame carries only rows the store actually wrote plus store/machine
        facts. An absent store or an unwired sink is ``EpisodesUnavailable``
        with a reason — never an empty list that would read as "no episodes".
        """
        if self._memory_emit is None:
            return EpisodesUnavailable("no memory frame sink wired")
        frame, outcome = memory_frame(self._episode_store, self._pc_profile, limit)
        self._memory_emit(frame)
        return outcome

    def voice_turn(self, source: MicAudioSource) -> PipelineResult:
        """One endpointed voice turn, serialized with typed turns.

        Blocks while an earlier turn finishes (the endpoint decision is
        already builtin to the source — wait here is FIFO queueing, not a
        lost turn), then runs the unchanged plan/execute slice on the
        captured audio. Never two pipelines at once.
        """
        with self._turn_lock:
            return self._pipeline.handle_audio_source(source)

    def stdin_command(
        self, line: str
    ) -> (
        QueueOutcome
        | InvalidSidecarCommand
        | TypedGoalOutcome
        | InterruptOutcome
        | InterruptRequested
        | EpisodesOutcome
    ):
        """One sidecar stdin line; malformed lines degrade with a reason,
        never raise.

        ``cancel_goal`` (HUD click), ``interrupt`` (console Stop / Alt+M),
        and ``utterance`` (transcript-level barge-in, the shipped ticket-10
        seam) route to the queue/barge-in entries; ``invoke`` (ticket 19's
        runtime typed-goal entry) runs the goal now when Thera is idle and
        joins the deferred FIFO while a turn is in flight.
        """
        command = parse_sidecar_command(line)
        match command:
            case CancelGoalCommand(goal_id=goal_id):
                return self._queue.cancel(goal_id)
            case InvokeGoalCommand(goal=goal):
                return self._typed_goal(goal)
            case UtteranceCommand(transcript=transcript):
                return self.utterance(transcript)
            case InterruptCommand():
                return self.interrupt()
            case EpisodesCommand(limit=limit):
                return self.episodes(limit)
            case InvalidSidecarCommand():
                return command
            case _ as unreachable:
                assert_never(unreachable)

    def queue_length(self) -> int:
        """Deferred goals currently queued (the drain runs them FIFO)."""
        return len(self._queue)

    # -- typed-goal entry (ticket 19) ---------------------------------------

    def _typed_goal(self, goal: str) -> TypedGoalOutcome:
        """Run ``goal`` now, or park it FIFO when a turn is in flight.

        The placement decision is the queue FSM's, made once: idle →
        ``InvokeNow`` (caller duty: run it now on a worker thread, off the
        protocol thread), in-flight → ``Queued`` (the in-flight turn's own
        drain runs it FIFO), refused → ``Dropped`` (blank/overflowed) with
        the queue's reason. The worker waits on the turn lock, so two
        idle-window invokes serialize instead of racing the pipeline.
        """
        outcome = self._queue.request(goal)
        match outcome:
            case InvokeNow():
                self._spawn_thread(lambda: self._run_turn(goal))
                return TypedGoalStarted(goal=goal)
            case Queued():
                return TypedGoalQueued(
                    goal=goal,
                    reason="a turn is in flight; goal joined the deferred FIFO (auto-drains after it)",
                )
            case Dropped():
                return TypedGoalDropped(goal=goal, reason=outcome.reason)
            case _ as unreachable:
                assert_never(unreachable)

    def _run_turn(self, goal: str) -> None:
        """The typed goal worker: one serialized turn (starts + drains)."""
        with self._turn_lock:
            self._pipeline.handle_transcript(goal)


# ---------------------------------------------------------------------------
# Boot
# ---------------------------------------------------------------------------


def boot(
    settings_path: Path | None = None,
    *,
    episodes_path: Path | None = None,
    profile_path: Path | None = None,
    classifier_api_key: str | None = None,
    groq_api_key: str | None = None,
    tier1_api_key: str | None = None,
    seams: ProviderSeams | None = None,
) -> Composition:
    """Build the full real composition from settings (ticket 18).

    Args:
        settings_path: typed settings file; ``None`` →
            ``THERA_SETTINGS_PATH`` or ``~/.thera/settings.json``. A missing
            file is conservative defaults **seeded on first save**
            (ticket-08 semantics): boot writes them once.
        episodes_path: ``episodes.db`` location; ``None`` →
            ``~/.thera/memory/episodes.db``.
        profile_path: PC-profile persistence path; ``None`` →
            ``~/.thera/pc_profile.json``. Used by both the boot rebuild and
            the settings ``rescan_pc`` action.
        classifier_api_key: TypeSafe key; ``None`` → ``TYPESAFE_API_KEY``.
            An explicitly empty string is the documented no-key boot: the
            degraded floor-agreeing client only — no fallback leg is
            consulted (safety net, ticket 23).
        groq_api_key: Groq fallback key (ticket 23); ``None`` →
            ``GROQ_API_KEY``. Consulted only when no TypeSafe key resolves.
        tier1_api_key: Nebius key; ``None`` → ``NEBIUS_API_KEY``. An empty
            key is not a boot failure — planning fails honestly per turn
            (STOPPED + verdict record), never crashing the app.
        seams: machine-external replacements; ``None`` → all real defaults
            (:class:`ProviderSeams`).

    Boot does no network or display I/O: every external touch is lazy and
    belongs to first use (provider calls, profile write, X11 open, CDP warm,
    mic stream open on the capture thread's first read).
    """
    seams = seams if seams is not None else ProviderSeams()
    profile_builder = seams.profile_builder or _default_profile_builder
    profile_path = profile_path if profile_path is not None else default_profile_path()

    # 1. Typed settings (rescan target shared with the boot profile rebuild).
    settings = SettingsStore(
        path=settings_path if settings_path is not None else default_settings_path(),
        profile_path=profile_path,
        profile_builder=profile_builder,
    )
    if settings.status is SettingsStatus.MISSING:
        # First run: seed the conservative default settings so the file is
        # real for the user (and ticket 19's runbook), not merely implied.
        settings.save()

    # 2. PC Memory rebuilt at boot, never trusted from the last session
    # (ADR-0002); the planner consumes the dict form.
    pc_profile = boot_pc_profile(profile_path, profile_builder).to_dict()

    # 3. Long-Term Store + memory_search (implicit trigger, keyword recall).
    episode_store = EpisodeStore(
        path=episodes_path if episodes_path is not None else default_episodes_path()
    )
    memory = MemorySearchService(
        episode_store,
        live_window=episode_store.live_window,
        compact_summary=episode_store.compact_summary,
        snapshot=(
            seams.memory_snapshot
            if seams.memory_snapshot is not None
            else pc_state_snapshot
        ),
    )

    # 4. The classifier leg (ticket 23, ADR-0007 addendum 2026-10-26).
    # Selection order, keyless-first honesty preserved:
    #   * a TypeSafe key → Jev (unchanged; the calibration win stays),
    #   * else a GROQ_API_KEY → the free Groq fallback
    #     (`openai/gpt-oss-20b`, one strict-schema POST for both verdicts),
    #   * else today's floor-agreeing degraded Jev client, byte-identical
    #     behaviour and boot note (the no-key demo safety net).
    # An explicitly empty ``classifier_api_key`` pins the floor and skips the
    # fallback leg on purpose, so the safety net stays invocable regardless
    # of what the machine environment carries.
    typesafe_key = (
        classifier_api_key
        if classifier_api_key is not None
        else os.environ.get(TYPESAFE_API_KEY_ENV, "")
    )
    if classifier_api_key == "":
        groq_key = ""  # explicit no-key boot: the floor only, no fallback leg
    elif groq_api_key is not None:
        groq_key = groq_api_key
    else:
        groq_key = os.environ.get(GROQ_API_KEY_ENV, "")
    classifier: JevClassifierClient | GroqClassifierClient
    if typesafe_key:
        classifier = JevClassifierClient(
            api_key=classifier_api_key,
            http_client=seams.classifier_http,
        )
        # Reinstated from the pre-ticket-23 sidecar boot script so the Jev
        # branch is not silent next to the fallback/degraded notes.
        _wire_error("classifier: live TYPESAFE key found")
    elif groq_key:
        classifier = GroqClassifierClient(
            api_key=groq_api_key,
            http_client=seams.classifier_http,
        )
        _wire_error(
            "classifier: Groq fallback — no TYPESAFE_API_KEY; the free Groq "
            f"leg is active ({classifier.model}); interrupt labels agree "
            "with the VAD floor on degradation (accelerator-only); "
            "confidence is uncalibrated and latency unverified until probed"
        )
    else:
        # No hosted leg: the honest degraded client (labelled safe defaults;
        # accelerator only, VAD floor still governs), never a crash and never
        # a fabricated answer.
        classifier = JevClassifierClient(
            api_key=classifier_api_key,
            http_client=seams.classifier_http,
        )
        _wire_error(
            "classifier: DEGRADED — no TYPESAFE_API_KEY; interrupt labels "
            "agree with the VAD floor (accelerator-only), no fabricated "
            "confidence"
        )
    endpointing = EndpointingController(classifier)

    # 5. Ticket-16 services, strictly behind their flags (default off).
    warm: WarmService | None = None
    x11_pool: "X11CommandSink | None" = None
    if settings.values.prewarm_cdp:
        warm = WarmService(
            CdpWarmup(open_session=seams.warm_open_session), log=_wire_error
        )
    if settings.values.native_x11:
        from thera.execution.x11_xlib import build_default_x11_pool

        x11_pool = build_default_x11_pool(log=_wire_error)

    # 6. The sidecar wire: one locked writer for all three frame families.
    wire = FrameWriter(
        seams.frame_write if seams.frame_write is not None else _stdout_write,
        on_error=_wire_error,
    )
    chat = ChatLog(sink=lambda record: wire.write_frame(record_frame(record)))
    queue = DeferredQueue(emit=lambda snapshot: wire.write_frame(snapshot.frame()))

    # 7. The executor and the real kill path: the AbortToken's kill IS
    # controller.kill_current_step — the composition-root wiring every
    # milestone-1 ticket listed as pending. OSS: the controller keeps its
    # no-resolver fallback unless a caller injected one.
    controller = LinuxController(
        runner=seams.controller_runner, x11=x11_pool, resolver=seams.resolver
    )
    abort_token = AbortToken(kill=controller.kill_current_step)
    executor = Executor(controller, abort_token=abort_token)
    barge_in = BargeInController(
        classifier,
        abort_token=abort_token,
        enqueue=queue.enqueue,
    )

    # 8. Tier-1 (planner + memory seam) and the whole Pipeline.
    planner = Tier1Planner(
        api_key=tier1_api_key,
        http_client=seams.tier1_http,
        memory=memory,
    )
    pipeline = Pipeline(
        stt=seams.stt if seams.stt is not None else StreamingSTT.from_env(),
        planner=planner,
        executor=executor,
        emit=lambda event: wire.write_frame(event_frame(event)),
        pc_profile=pc_profile,
        endpointing=endpointing,
        barge_in=barge_in,
        warm=warm,
        chat=chat,
        deferred_queue=queue,
    )

    # 8b. Ticket 22 item 3: one honest note naming the transport the voice
    # path actually got (the `_stderr`-note facade; never a fabricated
    # health claim). An injected `stt` seam intentionally emits nothing
    # here — the injected shape's "which transport" fact lives in the
    # wiring check on `Composition` and the tests that inject it; only the
    # production selection (`seams.stt is None`) needs the note.
    if seams.stt is None:
        deepgram = DeepgramConfig.from_env()
        parakeet = ParakeetConfig.from_env()
        _wire_error(
            stt_boot_note(
                deepgram_key=deepgram.api_key,
                nebius_key=parakeet.api_key,
                deepgram_model=deepgram.model,
            )
        )

    app = CompositionApp(
        pipeline=pipeline,
        barge_in=barge_in,
        queue=queue,
        spawn_thread=seams.spawn_thread,
        abort_token=abort_token,
        episode_store=episode_store,
        pc_profile=pc_profile,
        memory_emit=wire.write_frame,
    )

    # 9. Voice capture (ticket 19): strictly behind the settings flag (default
    # off, the same conservative pattern as ticket 18's machine-risk flags)
    # AND the ``audio`` extra's imports. When either is missing the
    # degradation is labelled and logged once here — the stdin/typed path is
    # unaffected either way. The loop itself is started on its own thread
    # (off the protocol thread's critical path) and opens no device at boot.
    voice: CaptureStart | None = None
    if settings.values.voice_capture:
        voice = start_mic_capture(
            on_turn=app.voice_turn,
            frames=seams.frame_reader,
            flags=seams.speech_flags,
            thread_starter=seams.spawn_thread,
            log=_wire_error,
        )
        match voice:
            case MicCaptureDegraded(cause=cause, reason=reason):
                _wire_error(
                    f"voice capture: DEGRADED — {reason}; "
                    "the typed path is fully functional"
                )
                assert isinstance(cause, CaptureCause)
            case MicCaptureStarted():
                _wire_error(
                    "voice capture: enabled; mic capture loop started on its "
                    "own thread (endpointing decides turn ends)"
                )
            case _ as unreachable:
                assert_never(unreachable)

    return Composition(
        settings=settings,
        classifier=classifier,
        endpointing=endpointing,
        memory=memory,
        episode_store=episode_store,
        pc_profile=pc_profile,
        controller=controller,
        executor=executor,
        barge_in=barge_in,
        queue=queue,
        chat=chat,
        planner=planner,
        pipeline=pipeline,
        app=app,
        seams=seams,
        warm=warm,
        x11_pool=x11_pool,
        voice=voice,
    )


# ---------------------------------------------------------------------------
# Real (non-test) defaults
# ---------------------------------------------------------------------------


def _stdout_write(text: str) -> None:
    sys.stdout.write(text)


def _default_profile_builder() -> PcProfile:
    from thera.memory.pc_profile import build_default_pc_profile

    return build_default_pc_profile()


def stt_boot_note(
    *,
    deepgram_key: str,
    nebius_key: str,
    deepgram_model: str,
) -> str:
    """One honest note line naming the selected streaming STT transport
    (ticket 22 item 3). Pure function of the keys — tested with each env
    shape; the boot emits it verbatim via the `_wire_error` facade.

    The deepgram line states the honest shape: partials travel the wire
    transport, but nothing in the machine consumes a partial — the voice
    turn acts on the committed final transcript.

    With no key at all, the line names BOTH missing legs — the same "both
    legs" fact the voice turn's own labelled stop carries (the stub /
    precheck message in `thera.audio.stt`), so the runbook's degradation row
    is code-verified, not aspirational.
    """
    if deepgram_key:
        return (
            "stt: provider deepgram-streaming (model "
            f"{deepgram_model}) — partials stream over the wire; the voice "
            "turn acts on the committed final"
        )
    if nebius_key:
        return (
            "stt: parakeet-stub — NEBIUS_API_KEY is set but the Parakeet "
            "streaming transport is unconfirmed in-repo (stub); voice turns "
            "stop with a labelled error, the typed path is unaffected"
        )
    return (
        "stt: no streaming STT key — set DEEPGRAM_API_KEY "
        f"({DEEPGRAM_CONSOLE_URL}, the shipped transport) or NEBIUS_API_KEY "
        "(Parakeet, design intent); voice turns stop with the labelled "
        "unconfigured reason, the typed path is unaffected"
    )


def _wire_error(message: str) -> None:
    _default_wire_error(message)
