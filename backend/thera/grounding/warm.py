"""CDP/AX pre-warming, off the action path (ticket 16).

The first CDP action in a session pays for discovering Chrome's page target,
opening a websocket, and having Chrome build its accessibility tree. This
module warms that path **when an app is sighted**, so the first real grounding
call does not pay the setup cost.

"App sighting" is a planned step that names an app/window (`gui_click`'s
`window_hint`, `wmctrl`'s `window`, or `xdotool windowactivate`'s `window`).
`Pipeline` hands the planned sequence to :meth:`WarmService.observe_sequence`
before dispatch. The call only *schedules* the warm; the actual CDP work runs
on an injected spawn seam (a daemon thread by default). Warming therefore never
blocks the action path, and a slow or failed warm cannot delay or fail a step.

Failures degrade (A3): a dead Chrome, a malformed reply, or a warmer that
raises are recorded as :class:`WarmFailed` and logged; nothing escapes into the
pipeline. Repeated sightings do not reconnect an app that is already warm or
currently warming.

Warming is a browser-page operation; a hint that is plainly an X window id is
not an app sighting and is skipped rather than used as a fake app name.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, ClassVar, Protocol, assert_never

from thera.contracts import ActionSequence

logger = logging.getLogger(__name__)

#: Cap on `WarmService._outcomes` (L-5): results are keyed by app name and a
#: long-lived process can sight arbitrarily many windows; eviction keeps the
#: most recent entries.
_OUTCOME_CACHE_LIMIT = 64


class WarmTag(str, Enum):
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class WarmResult:
    """Base of the warm-result union; concrete variants carry the tag."""

    tag: ClassVar[WarmTag]


@dataclass(frozen=True)
class WarmReady(WarmResult):
    """The CDP connection opened and the AX tree was read."""

    at: float
    tag: ClassVar[WarmTag] = WarmTag.READY


@dataclass(frozen=True)
class WarmFailed(WarmResult):
    """Warming could not complete; the action path is unaffected."""

    reason: str
    tag: ClassVar[WarmTag] = WarmTag.FAILED


WarmOutcome = WarmReady | WarmFailed


@dataclass(frozen=True)
class AppSighting:
    """An app/window the planner is about to act on."""

    app: str
    window_hint: str | None = None


class Warmer(Protocol):
    """The thing that actually talks to Chrome. May raise on failure."""

    def warm(self, sighting: AppSighting) -> None: ...


class WarmSink(Protocol):
    """What `Pipeline` needs from a pre-warm service."""

    def observe_sequence(self, sequence: ActionSequence) -> int: ...


class WarmSession(Protocol):
    """The one-session CDP surface `CdpWarmup` needs."""

    def call(self, method: str, params: dict[str, Any]) -> str: ...

    def close(self) -> None: ...


SessionFactory = Callable[[AppSighting], WarmSession]


class CdpWarmup:
    """Open a CDP session and read the AX tree once.

    The session factory is injected so tests never open a socket. The default
    factory discovers Chrome through the ticket-06 `discover_page_websocket_url`
    seam and opens a `WebSocketTransport`; both imports are lazy.

    The sighting's `window_hint` is available to a future multi-page transport.
    Today's discovery picks the first page target and does not scope by hint;
    the warm still moves the expensive first AX-tree read off the action path.
    """

    def __init__(
        self,
        open_session: SessionFactory | None = None,
        *,
        log: Callable[[str], None] | None = None,
    ) -> None:
        if open_session is not None and not callable(open_session):
            raise ValueError(
                "open_session must be callable or None, got "
                f"{type(open_session).__name__}"
            )
        if log is not None and not callable(log):
            raise ValueError(f"log must be callable or None, got {type(log).__name__}")
        self._open_session = open_session or _default_open_session
        self._log = log

    def warm(self, sighting: AppSighting) -> None:
        """Open a CDP session and read `Accessibility.getFullAXTree`.

        Raises whatever the transport raises; `WarmService` turns that into a
        labelled `WarmFailed` (the warm is intentionally best-effort).
        """
        session = self._open_session(sighting)
        try:
            session.call("Accessibility.getFullAXTree", {})
        finally:
            try:
                session.close()
            except Exception as exc:  # close failure must not mask a warm result
                self._note(f"CDP warm session close failed: {exc}")

    def _note(self, message: str) -> None:
        if self._log is not None:
            self._log(message)
        else:
            logger.info(message)


def _default_open_session(_sighting: AppSighting) -> WarmSession:
    from thera.grounding.cdp import WebSocketTransport, discover_page_websocket_url

    return WebSocketTransport(discover_page_websocket_url())


class WarmService:
    """Schedule CDP/AX warming per sighted app, off the caller's thread.

    Args:
        warmer: the thing that talks to Chrome.
        spawn: schedules a callable and returns immediately. Defaults to a
            daemon thread; tests inject a manual queue so the ordering is
            deterministic and hermetic.
        clock: timestamp source for `WarmReady.at`.
        log: optional sink for degradation reasons.
    """

    def __init__(
        self,
        warmer: Warmer,
        *,
        spawn: Callable[[Callable[[], None]], None] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        log: Callable[[str], None] | None = None,
    ) -> None:
        if not callable(getattr(warmer, "warm", None)):
            raise ValueError(
                "warmer must provide warm(sighting), "
                f"got {type(warmer).__name__}"
            )
        if spawn is not None and not callable(spawn):
            raise ValueError(f"spawn must be callable or None, got {type(spawn).__name__}")
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")
        if log is not None and not callable(log):
            raise ValueError(f"log must be callable or None, got {type(log).__name__}")
        self._warmer = warmer
        self._spawn = spawn or _spawn_thread
        self._clock = clock
        self._log = log
        self._lock = threading.Lock()
        self._in_flight: set[str] = set()
        self._outcomes: dict[str, WarmOutcome] = {}

    def outcome_for(self, app: str) -> WarmOutcome | None:
        """The latest warm outcome for `app`, or None if never sighted."""
        key = _key(app)
        if key is None:
            return None
        with self._lock:
            return self._outcomes.get(key)

    def is_warm(self, app: str) -> bool:
        """Whether `app` finished a successful warm."""
        return isinstance(self.outcome_for(app), WarmReady)

    def observe(self, sighting: AppSighting) -> bool:
        """Schedule a warm for `sighting`; return whether one was scheduled.

        Invalid and duplicate sightings (already warm or in flight) are not
        scheduled and return False; nothing is recorded for them, so the
        last outcome for the app stays whatever it was. A spawner failure
        degrades to `WarmFailed`, never a raise.
        """
        key = _key(sighting.app)
        if key is None:
            self._note("ignoring a sighting with no usable app name")
            return False

        with self._lock:
            if key in self._in_flight:
                return False
            if isinstance(self._outcomes.get(key), WarmReady):
                return False
            self._in_flight.add(key)

        try:
            self._spawn(lambda: self._run(key, sighting))
        except Exception as exc:
            with self._lock:
                self._in_flight.discard(key)
                self._record_outcome(key, WarmFailed(f"could not schedule warm: {exc}"))
            self._note(f"could not schedule warm for {key!r}: {exc}")
            return False
        return True

    def observe_sequence(self, sequence: ActionSequence) -> int:
        """Schedule warms for every app sighted in a planned sequence.

        Returns the number of warms actually scheduled. Never raises: a
        malformed step/args value is ignored, and warming is best-effort.
        """
        scheduled = 0
        for sighting in sightings_from_sequence(sequence):
            if self.observe(sighting):
                scheduled += 1
        return scheduled

    def _run(self, key: str, sighting: AppSighting) -> None:
        try:
            self._warmer.warm(sighting)
            outcome: WarmOutcome = WarmReady(at=self._clock())
        except Exception as exc:  # A3: a failed warm claims nothing, never raises
            outcome = WarmFailed(reason=str(exc))
            self._note(f"CDP/AX warm failed for {key!r}: {exc}")
        with self._lock:
            self._in_flight.discard(key)
            self._record_outcome(key, outcome)

    def _record_outcome(self, key: str, outcome: WarmOutcome) -> None:
        """Store a warm result, keeping the bookkeeping bounded (L-5).

        `_outcomes` is keyed by app name, which a long-lived process can
        sight across many windows; keep only the most recent
        `_OUTCOME_CACHE_LIMIT` entries so old windows cannot accumulate
        state forever. Callers hold `self._lock`.
        """
        self._outcomes.pop(key, None)  # re-inserted → refreshed recency
        self._outcomes[key] = outcome
        while len(self._outcomes) > _OUTCOME_CACHE_LIMIT:
            self._outcomes.pop(next(iter(self._outcomes)))

    def _note(self, message: str) -> None:
        if self._log is not None:
            self._log(message)
        else:
            logger.info(message)


def sightings_from_sequence(sequence: ActionSequence) -> list[AppSighting]:
    """Extract app sightings from a planned sequence's window-bearing steps.

    Only steps that name a window are useful for warming a browser page. X
    window ids are skipped: they identify a window, not an app, and using them
    as a cache key would fabricate a sighting.
    """
    sightings: list[AppSighting] = []
    for step in getattr(sequence, "steps", []):
        args = getattr(step, "args", None)
        if not isinstance(args, dict):
            continue
        hint: Any = None
        if step.tool == "gui_click":
            hint = args.get("window_hint")
        elif step.tool == "wmctrl":
            hint = args.get("window")
        elif step.tool == "xdotool" and args.get("action") == "windowactivate":
            hint = args.get("window")
        if not isinstance(hint, str):
            continue
        hint = hint.strip()
        if not hint or _looks_like_window_id(hint):
            continue
        sightings.append(AppSighting(app=hint, window_hint=hint))
    return sightings


def _looks_like_window_id(value: str) -> bool:
    try:
        return int(value, 0) > 0
    except (TypeError, ValueError):
        return False


def _key(app: str) -> str | None:
    if not isinstance(app, str):
        return None
    key = app.strip().lower()
    return key or None


def _spawn_thread(task: Callable[[], None]) -> None:
    threading.Thread(target=task, name="thera-warm", daemon=True).start()


def describe_outcome(outcome: WarmOutcome) -> str:
    """One-line, variant-exhaustive description used in logging/tests."""
    match outcome:
        case WarmReady(at=at):
            return f"warm at {at:.3f}"
        case WarmFailed(reason=reason):
            return f"warm failed: {reason}"
        case _ as unreachable:
            assert_never(unreachable)


__all__ = [
    "AppSighting",
    "CdpWarmup",
    "WarmFailed",
    "WarmOutcome",
    "WarmReady",
    "WarmResult",
    "WarmService",
    "WarmSession",
    "WarmSink",
    "WarmTag",
    "Warmer",
    "describe_outcome",
    "sightings_from_sequence",
]
