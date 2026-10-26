"""Abort latch shared by the Executor and the barge-in kill path.

The Executor is single-threaded and synchronous: a barge-in arrives on the
audio/STT side while the pipeline thread is inside ``OSController.execute``.
The latch is the thread-safe hand-off between those two sides:

* the barge-in side calls :meth:`AbortToken.request`, which sets the latch and
  runs the injected process-kill callback (the only way to stop a step that is
  already blocked in a subprocess);
* the Executor checks :attr:`AbortToken.requested` before and after every step
  and stops the sequence without escalating.

The kill callback is injected so tests never spawn or signal a real process. A
caller starts a new sequence by calling :meth:`reset`; the token deliberately
does not reset itself on a getter, because an abort that lands between
"execution started" and the first step must survive.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

logger = logging.getLogger(__name__)


class AbortToken:
    """One-shot, thread-safe abort latch with an injectable kill callback.

    ``request`` is idempotent: only the first call runs the kill callback and
    it returns whether a live step was actually killed (``False`` when the
    sequence was between steps, or when no kill path was injected). The latch
    stays set until :meth:`reset`.
    """

    def __init__(self, kill: Callable[[], bool] | None = None) -> None:
        if kill is not None and not callable(kill):
            raise ValueError(f"kill must be callable, got {type(kill).__name__}")
        self._kill = kill
        self._lock = threading.Lock()
        self._requested = False

    @property
    def requested(self) -> bool:
        """True once an abort has been requested for the current sequence."""
        return self._requested

    def request(self) -> bool:
        """Set the latch; return True only if this call killed a live step."""
        with self._lock:
            if self._requested:
                return False
            self._requested = True

        if self._kill is None:
            return False
        try:
            return bool(self._kill())
        except AssertionError:
            # B5: an AssertionError escaping the kill callback is a broken
            # internal invariant (e.g. the barge-in re-entry guard), not bad
            # data — it must crash the caller, never degrade to False.
            raise
        except Exception as exc:
            # A kill failure is an OS/transport failure (A3): the latch stays
            # set, so the Executor still stops at the next step boundary. Never
            # let it escape into the audio or pipeline path.
            logger.warning("abort: kill path failed: %s", exc)
            return False

    def reset(self) -> None:
        """Start a new sequence: clear the latch."""
        with self._lock:
            self._requested = False
