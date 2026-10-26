"""Composition root (ticket 18): one function builds the real Thera backend.

``boot()`` is the production constructor every milestone-1 seam listed as
pending: typed settings (seeded on first save), the PC profile rebuilt at
boot (ADR-0002), the ``episodes.db`` Long-Term Store, ``memory_search``
handed to the Tier-1 planner, the real provider clients (no key → the honest
degraded Jev client that agrees with the VAD floor), the Pipeline composed
with the chat relay, the transcript-level barge-in controller, the deferred
queue, and the ``AbortToken`` wired to the real
``LinuxController.kill_current_step`` kill path. Ticket-16 warm/X11 are built
only behind their settings flags so a wrong machine never loses the spawn
fallback.

Nothing here is optional machinery: the returned :class:`Composition` holds
every composed seam so a caller (and the tests) can inspect the wiring, and
:class:`CompositionApp` is the interactive entry surface — typed goal
(``invoke``), transcript-level utterance (``utterance``), one sidecar stdin
line (``stdin_command``).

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
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Protocol, cast

from thera.audio.endpointing import EndpointingController
from thera.audio.stt import StreamingSTT
from thera.chatlog import AnyChatRecord, ChatLog, ChatRecord, chat_frame
from thera.classifier.jev_client import JevClassifierClient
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
    DeferredQueue,
    InvalidSidecarCommand,
    QueueOutcome,
    VoiceIgnored,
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
    """

    tier1_http: HttpPost | None = None
    classifier_http: HttpPost | None = None
    controller_runner: Runner | None = None
    profile_builder: Callable[[], PcProfile] | None = None
    memory_snapshot: Callable[[], PcStateSnapshot | None] | None = None
    warm_open_session: Callable[[object], WarmSession] | None = None
    frame_write: Callable[[str], None] | None = None
    resolver: GroundingResolver | None = None


@dataclass(frozen=True)
class Composition:
    """Everything ``boot`` built, addressable for wiring checks and tests."""

    settings: SettingsStore
    classifier: JevClassifierClient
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


# ---------------------------------------------------------------------------
# The interactive entry surface
# ---------------------------------------------------------------------------


class CompositionApp:
    """The runtime entries the sidecar protocol (and the audio side) call.

    Thread model: ``invoke`` runs whole turns on its caller's thread (the
    voice path arrives on the audio side, and the queue drain runs inside
    that same turn). ``utterance`` and ``stdin_command`` are the
    cross-thread entries — the barge-in controller and the deferred queue
    serialize their own state.
    """

    def __init__(
        self,
        *,
        pipeline: Pipeline,
        barge_in: BargeInController,
        queue: DeferredQueue,
    ) -> None:
        self._pipeline = pipeline
        self._barge_in = barge_in
        self._queue = queue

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

    def stdin_command(self, line: str) -> QueueOutcome | InvalidSidecarCommand:
        """One sidecar stdin line (HUD cancel clicks, and anything the shell
        adds later); malformed lines degrade with a reason, never raise."""
        return self._queue.handle_command(line)

    def queue_length(self) -> int:
        """Deferred goals currently queued (the drain runs them FIFO)."""
        return len(self._queue)


# ---------------------------------------------------------------------------
# Boot
# ---------------------------------------------------------------------------


def boot(
    settings_path: Path | None = None,
    *,
    episodes_path: Path | None = None,
    profile_path: Path | None = None,
    classifier_api_key: str | None = None,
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
            An explicitly empty string is the documented no-key boot: every
            classifier call degrades to the labelled safe default and agrees
            with the VAD floor.
        tier1_api_key: Nebius key; ``None`` → ``NEBIUS_API_KEY``. An empty
            key is not a boot failure — planning fails honestly per turn
            (STOPPED + verdict record), never crashing the app.
        seams: machine-external replacements; ``None`` → all real defaults
            (:class:`ProviderSeams`).

    Boot does no network or display I/O: every external touch is lazy and
    belongs to first use (provider calls, profile write, X11 open, CDP warm).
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

    # 4. The classifier client. No key → the existing honest degraded client
    # (labelled safe defaults; accelerator only, VAD floor still governs),
    # never a crash and never a fabricated answer.
    classifier = JevClassifierClient(
        api_key=classifier_api_key,
        http_client=seams.classifier_http,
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
        stt=StreamingSTT.from_env(),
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

    app = CompositionApp(pipeline=pipeline, barge_in=barge_in, queue=queue)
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
    )


# ---------------------------------------------------------------------------
# Real (non-test) defaults
# ---------------------------------------------------------------------------


def _stdout_write(text: str) -> None:
    sys.stdout.write(text)


def _default_profile_builder() -> PcProfile:
    from thera.memory.pc_profile import build_default_pc_profile

    return build_default_pc_profile()


def _wire_error(message: str) -> None:
    _default_wire_error(message)
