"""Frozen contracts for Thera.

Every module in the backend depends on these types. Nothing here imports from
the rest of the codebase — this file is the root of the dependency graph and
must stay importable with zero side effects.

Changing a type in here invalidates every ticket that consumes it. Amend
docs/adr/0006-layered-profiles-and-vision-gate.md first if the change is
structural.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Protocol


# --------------------------------------------------------------------------
# Tier 1 / Tier 2 output
# --------------------------------------------------------------------------

Tool = Literal[
    "xdg-open",
    "xdotool",
    "wmctrl",
    "bash",
    "memory_search",
    "gui_click",
    "screenshot",
]

#: Tools Tier 1 may emit. `screenshot` is deliberately absent — it is
#: Tier-2-only and gated by the Vision Gate (ADR-0006).
TIER1_TOOLS: frozenset[str] = frozenset(
    {"xdg-open", "xdotool", "wmctrl", "bash", "memory_search", "gui_click"}
)

#: Tools only Tier 2 may emit.
TIER2_ONLY_TOOLS: frozenset[str] = frozenset({"screenshot"})


@dataclass(frozen=True)
class Step:
    """One deterministic action in an ActionSequence."""

    tool: Tool
    args: dict[str, Any]


@dataclass(frozen=True)
class ActionSequence:
    """Tier 1/2 output: an ordered list of steps.

    `confidence` is what the Executor consults before deciding whether to
    hand off to Tier 2; it is not used to gate individual steps.
    """

    steps: list[Step]
    confidence: float = 1.0
    rationale: str = ""


# --------------------------------------------------------------------------
# Execution
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StepResult:
    """Outcome of one executed step."""

    step: Step
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    #: Set when the grounding resolver could not locate a target. The Executor
    #: treats this as a distinct failure class from a non-zero exit code,
    #: because it routes to the Vision Gate rather than to Tier 2 repair.
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and self.reason is None


class OSController(Protocol):
    """Abstraction over OS primitives.

    LinuxController is the only implementation for the hackathon. Test doubles
    implement this protocol; nothing depends on the concrete class.
    """

    def execute(self, step: Step) -> StepResult: ...


# --------------------------------------------------------------------------
# Grounding
# --------------------------------------------------------------------------


class GroundingMethod(str, Enum):
    DOM = "dom"
    AX_TREE = "ax_tree"
    AT_SPI2 = "at_spi2"
    EWMH = "ewmh"
    VISION = "vision"


@dataclass(frozen=True)
class GroundingResult:
    """Where a GUI target was found, and by which rung."""

    found: bool
    x: int | None = None
    y: int | None = None
    method: GroundingMethod | None = None


class GroundingResolver(Protocol):
    def resolve(self, target: str, window_hint: str | None = None) -> GroundingResult: ...


# --------------------------------------------------------------------------
# Interrupts
# --------------------------------------------------------------------------


class InterruptLabel(str, Enum):
    """The four labels the hosted classifier returns. `amend` is subsumed
    into STEER (ADR-0003) and must not appear."""

    ABORT = "abort"
    STEER = "steer"
    ENQUEUE = "enqueue"
    IGNORE = "ignore"


class ClassifierClient(Protocol):
    """Shared hosted classifier. Serves both interrupt labelling and
    endpointing completeness checks — same vendor, one client."""

    def classify_interrupt(self, transcript: str) -> InterruptLabel: ...

    def is_complete(self, partial_transcript: str) -> bool: ...


# --------------------------------------------------------------------------
# Memory
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Episode:
    """One turn, as stored in episodes.db. Append-only."""

    timestamp: float
    transcript: str
    action_sequence: ActionSequence
    results: list[StepResult] = field(default_factory=list)


@dataclass(frozen=True)
class CapabilityProfile:
    """Per-app grounding capabilities (ADR-0006). Keyed by version hash for
    native apps, session-scoped for webview apps."""

    app: str
    has_cli: bool | None
    has_dom: bool
    has_a11y: bool
    is_canvas: bool
    keyed_by: Literal["version", "session"]


class MemoryStore(Protocol):
    def append(self, episode: Episode) -> None: ...

    def search(self, query: str, limit: int = 5) -> list[Episode]: ...

    def live_window(self) -> list[Episode]: ...

    def flush_live_window(self) -> None: ...


# --------------------------------------------------------------------------
# HUD <-> backend IPC
# --------------------------------------------------------------------------


class HudState(str, Enum):
    LISTENING = "listening"
    EXECUTING = "executing"
    TRYING_AGAIN = "trying_again"
    STOPPED = "stopped"
    DONE = "done"


@dataclass(frozen=True)
class HudEvent:
    """One message on the backend -> HUD channel."""

    state: HudState
    transcript: str | None = None
    step_index: int | None = None
    step_total: int | None = None
    detail: str | None = None
