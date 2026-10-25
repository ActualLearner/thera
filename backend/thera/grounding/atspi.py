"""AT-SPI2 rung of the grounding resolver (ADR-0005 rung 3).

AT-SPI2 is the accessibility bus for native GTK/Qt/Electron/Java apps, whose
controls have no DOM and no Chrome AX tree. This module reads that tree and
turns a natural-language target into a screen point, in the same
``(x, y, method)`` shape the DOM and AX rungs produce.

Everything external is an injectable seam:

* :class:`AtspiAccess` reads the tree (``PyatspiAccess`` is the real adapter),
* ``probe`` answers whether this machine can serve the rung at all,
* the resolver's ``timeout_ms`` bounds one tree read.

The decision data is two tagged unions (house B3): :class:`AtspiLookupResult`
(``hit`` | ``miss`` | ``error``) and :class:`AtspiCapabilityResult`
(``available`` | ``unavailable`` | ``probe_error``). All failures at the access
boundary become labelled ``error``/``unavailable`` values, never exceptions into
``Resolver.resolve`` (A3); an unhandled variant hits ``assert_never`` (B5).

Coordinate space: AT-SPI2 ``DESKTOP_COORDS`` is already screen pixels, the same
space ``xdotool`` and the EWMH rung use. No dpr conversion happens here.

Latency: this ticket gives the rung a **design target of ~100–500 ms, not
measured** on this repo's headless test box. ``DEFAULT_TIMEOUT_MS`` is the upper
bound of that target used as a hard read budget, not a measurement.

Live verification of ``PyatspiAccess`` against a real accessibility bus is
pending a desktop session (the test box has no session and no ``pyatspi``
bindings). Its traversal logic is tested against an in-process fake
``pyatspi`` module; the D-Bus/pyatspi binding calls themselves are not.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable, ClassVar, Protocol, assert_never

from thera.grounding.ewmh import is_plausible_point, is_plausible_window_geometry

#: Read budget for one AT-SPI2 tree snapshot. Ticket-13 design target (~100–500
#: ms, not measured); the upper bound is used so a slow-but-alive bus degrades
#: to a miss instead of stalling the action path.
DEFAULT_TIMEOUT_MS = 500

#: Real-tree walk guards. An accessible tree can be huge and cyclic-looking to a
#: naive client; bounds keep one read bounded and predictable.
DEFAULT_MAX_DEPTH = 60
DEFAULT_MAX_NODES = 10_000

#: States that mean an element can actually be clicked. An empty state set is
#: "unknown" (the adapter could not read states) and is accepted; a non-empty
#: set without either flag is treated as hidden.
_VISIBLE_STATES = frozenset({"showing", "visible"})

#: Accessible roles that can host a window. Frames are the normal top-level
#: container; dialogs are their own top-level and commonly hold buttons.
_WINDOW_ROLES = frozenset({"frame", "dialog", "window"})


# --------------------------------------------------------------------------
# Tagged unions (B3)
# --------------------------------------------------------------------------


class AtspiLookupTag(str, Enum):
    HIT = "hit"
    MISS = "miss"
    ERROR = "error"


@dataclass(frozen=True)
class AtspiLookup:
    """Base of the lookup tagged union; concrete variants carry the tag."""

    tag: ClassVar[AtspiLookupTag]


@dataclass(frozen=True)
class AtspiHit(AtspiLookup):
    """The target was found; ``(x, y)`` are screen pixels."""

    x: int
    y: int
    tag: ClassVar[AtspiLookupTag] = AtspiLookupTag.HIT


@dataclass(frozen=True)
class AtspiMiss(AtspiLookup):
    """The tree was read and contains no match."""

    tag: ClassVar[AtspiLookupTag] = AtspiLookupTag.MISS


@dataclass(frozen=True)
class AtspiError(AtspiLookup):
    """The rung could not answer (timeout, dead bus, corrupt reply)."""

    reason: str
    tag: ClassVar[AtspiLookupTag] = AtspiLookupTag.ERROR


AtspiLookupResult = AtspiHit | AtspiMiss | AtspiError


class AtspiCapabilityTag(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    PROBE_ERROR = "probe_error"


@dataclass(frozen=True)
class AtspiCapability:
    """Base of the capability tagged union; concrete variants carry the tag."""

    tag: ClassVar[AtspiCapabilityTag]


@dataclass(frozen=True)
class AtspiAvailable(AtspiCapability):
    """The machine can serve AT-SPI2 reads."""

    tag: ClassVar[AtspiCapabilityTag] = AtspiCapabilityTag.AVAILABLE


@dataclass(frozen=True)
class AtspiUnavailable(AtspiCapability):
    """A definitive "not on this machine/process" answer; the rung is skipped."""

    reason: str
    tag: ClassVar[AtspiCapabilityTag] = AtspiCapabilityTag.UNAVAILABLE


@dataclass(frozen=True)
class AtspiProbeError(AtspiCapability):
    """The probe itself failed; a labelled skip, never an exception."""

    reason: str
    tag: ClassVar[AtspiCapabilityTag] = AtspiCapabilityTag.PROBE_ERROR


AtspiCapabilityResult = AtspiAvailable | AtspiUnavailable | AtspiProbeError


def describe_lookup(lookup: AtspiLookupResult) -> str:
    """One-line, variant-exhaustive description used in resolver logging."""
    match lookup:
        case AtspiHit(x=x, y=y):
            return f"hit at ({x}, {y})"
        case AtspiMiss():
            return "miss"
        case AtspiError(reason=reason):
            return f"error: {reason}"
        case _:
            assert_never(lookup)


def describe_capability(capability: AtspiCapabilityResult) -> str:
    """One-line, variant-exhaustive description used in resolver logging."""
    match capability:
        case AtspiAvailable():
            return "available"
        case AtspiUnavailable(reason=reason):
            return f"unavailable: {reason}"
        case AtspiProbeError(reason=reason):
            return f"probe failed: {reason}"
        case _:
            assert_never(capability)


# --------------------------------------------------------------------------
# Access seam
# --------------------------------------------------------------------------


class AtspiAccessError(RuntimeError):
    """Any failure reading the AT-SPI2 tree."""


class AtspiUnavailableError(AtspiAccessError):
    """The bindings or the accessibility bus are not present."""


class AtspiTimeoutError(AtspiAccessError):
    """The read exceeded its timeout budget."""


class AtspiAccess(Protocol):
    """Minimal read-only AT-SPI2 seam: one window's tree, or ``None``.

    ``None`` means "no accessible window matched the hint" — a miss, not an
    error. Implementations raise :class:`AtspiUnavailableError`,
    :class:`AtspiTimeoutError`, or another ``AtspiAccessError`` for machine
    failures, which the client turns into a labelled ``error``.
    """

    def read_tree(self, window_hint: str | None, *, timeout_ms: int) -> AtspiNode | None: ...


@dataclass(frozen=True)
class AtspiNode:
    """One accessible node, normalised for matching.

    ``x``/``y``/``width``/``height`` are screen pixels from AT-SPI2's
    ``DESKTOP_COORDS``. ``None`` means the node exposes no geometry and is
    therefore not clickable. ``states`` holds only the flags this rung consults
    (``showing``/``visible``/``enabled``); an empty set means unknown.
    """

    role: str = ""
    name: str = ""
    x: int | None = None
    y: int | None = None
    width: int | None = None
    height: int | None = None
    states: frozenset[str] = frozenset()
    children: tuple["AtspiNode", ...] = ()


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------

#: GTK/Qt accelerator marker: `_Save` / `&Close`. Removed only when it sits at a
#: word start and precedes a word character, so `file_name` keeps its data.
_MNEMONIC_PATTERN = re.compile(r"(?<!\w)[&_](?=\w)")


def normalise_label(text: str) -> str:
    """Normalise a visible/accessible label for matching.

    Casefolds, drops GTK/Qt accelerator markers (``_Save`` → ``save``,
    ``&Close`` → ``close``), collapses whitespace, and trims surrounding
    punctuation/ellipsis. Inner underscores in words are preserved.
    """
    cleaned = _MNEMONIC_PATTERN.sub("", text.casefold())
    cleaned = " ".join(cleaned.split())
    return cleaned.strip(" .,:;!?()[]{}\"'…")


def _centre(node: AtspiNode) -> tuple[int, int] | None:
    """Centre of a node's extents, or ``None`` when the geometry is unusable."""
    if node.x is None or node.y is None or node.width is None or node.height is None:
        return None
    if not is_plausible_window_geometry(node.x, node.y, node.width, node.height):
        return None
    x = node.x + node.width // 2
    y = node.y + node.height // 2
    if not is_plausible_point(x, y):
        return None
    return x, y


def _is_visible(node: AtspiNode) -> bool:
    """Whether the node's state allows a click. Unknown states are accepted."""
    return not node.states or bool(node.states & _VISIBLE_STATES)


def find_in_tree(tree: AtspiNode, target: str) -> AtspiLookupResult:
    """Find the best normalised name match in ``tree``.

    Scoring mirrors the CDP text walk: an exact normalised match beats a
    substring match, and the smallest area breaks a tie (the most specific
    element). Nodes with unusable geometry or known-hidden states are not
    candidates. A blank target is a miss, never a match-everything substring.
    """
    wanted = normalise_label(target)
    if not wanted:
        return AtspiMiss()

    best: tuple[int, int, int, int] | None = None  # score, -area, x, y
    stack = [tree]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.children))
        if not _is_visible(node):
            continue
        name = normalise_label(node.name)
        if not name:
            continue
        if name == wanted:
            score = 2
        elif wanted in name:
            score = 1
        else:
            continue
        centre = _centre(node)
        if centre is None:
            continue
        area = (
            node.width * node.height
            if node.width is not None and node.height is not None
            else 0
        )
        candidate = (score, -area, centre[0], centre[1])
        if best is None or candidate > best:
            best = candidate

    if best is None:
        return AtspiMiss()
    return AtspiHit(x=best[2], y=best[3])


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

AtspiProbe = Callable[[], AtspiCapabilityResult]


class AtspiClient:
    """Locate targets over the AT-SPI2 seam and report capability.

    Args:
        access: the tree reader. In tests this is an in-process fake; in
            production :class:`PyatspiAccess`.
        probe: zero-argument capability check. It is required so nobody can
            accidentally assume AT-SPI2 exists on the machine.
        timeout_ms: per-read budget. A non-positive budget is call-site misuse.
    """

    def __init__(
        self,
        access: AtspiAccess,
        *,
        probe: AtspiProbe,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        if not callable(probe):
            raise ValueError(
                "probe must be a callable returning AtspiCapabilityResult, "
                f"got {type(probe).__name__}"
            )
        if timeout_ms <= 0:
            raise ValueError(f"timeout_ms must be positive, got {timeout_ms}")
        self._access = access
        self._probe = probe
        self._timeout_ms = timeout_ms

    def capability(self) -> AtspiCapabilityResult:
        """Ask the probe whether the rung can run; any failure claims nothing.

        A probe that raises or returns a non-variant value (e.g. a raw dict
        from a misconfigured production wiring) becomes ``AtspiProbeError`` so
        the resolver skips the rung with a labelled reason instead of crashing
        the action path.
        """
        try:
            result = self._probe()
        except Exception as exc:  # noqa: BLE001 - external probe failure degrades
            return AtspiProbeError(reason=f"probe raised {type(exc).__name__}: {exc}")
        if isinstance(result, AtspiCapability):
            return result
        return AtspiProbeError(
            reason=f"probe returned {type(result).__name__}, not an AtspiCapability"
        )

    def find_element(
        self,
        target: str,
        window_hint: str | None = None,
        *,
        timeout_ms: int | None = None,
    ) -> AtspiLookupResult:
        """Read the window tree once and match ``target`` against it.

        Machine failures are mapped to :class:`AtspiError` with the timeout or
        failure named; a wrong-shaped access return is corrupt data and also
        claims nothing. Matching itself runs outside the ``try`` so an internal
        bug crashes loudly instead of being mislabelled as an external failure.
        """
        budget = self._timeout_ms if timeout_ms is None else timeout_ms
        try:
            tree = self._access.read_tree(window_hint, timeout_ms=budget)
        except AtspiTimeoutError:
            return AtspiError(reason=f"AT-SPI2 tree read timed out after {budget} ms")
        except AtspiUnavailableError as exc:
            return AtspiError(reason=f"AT-SPI2 unavailable: {exc}")
        except Exception as exc:  # noqa: BLE001 - access is an external boundary
            return AtspiError(
                reason=f"AT-SPI2 tree read failed ({type(exc).__name__}): {exc}"
            )
        if tree is None:
            return AtspiMiss()
        if not isinstance(tree, AtspiNode):
            return AtspiError(
                reason=f"AT-SPI2 access returned {type(tree).__name__}, not an AtspiNode tree"
            )
        return find_in_tree(tree, target)


# --------------------------------------------------------------------------
# Capability probe (real machine)
# --------------------------------------------------------------------------


def probe_pyatspi() -> AtspiCapabilityResult:
    """Conservative, read-only availability check for the real seam.

    Bindings must import and the process must have an accessibility bus
    address. This cannot prove an app exposes a tree (that is the per-app
    capability profile's job) and deliberately does not touch the desktop:
    the lookup itself is where a dead bus is discovered and labelled.
    """
    try:
        import pyatspi  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - missing bindings are expected here
        return AtspiUnavailable(reason=f"pyatspi bindings not importable: {exc}")
    if not (os.environ.get("AT_SPI_BUS") or os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        return AtspiUnavailable(
            reason="no accessibility bus address (AT_SPI_BUS/DBUS_SESSION_BUS_ADDRESS unset)"
        )
    return AtspiAvailable()


# --------------------------------------------------------------------------
# Real adapter (unverified live — pending a desktop session)
# --------------------------------------------------------------------------


# The pyatspi surface is duck-typed on purpose: the real bindings and the
# in-process fake (A2) both drive this adapter, and a Protocol would
# over-specify a third-party module this repo does not own. These aliases are
# the documented, reviewed `Any` exceptions (B1 / ADR-0008 §1).
_AtspiModule = Any
_AtspiAccessible = Any


class PyatspiAccess:
    """Read-only tree reader over ``pyatspi``.

    The module is injected for tests (a fake exposing ``Registry`` and the
    ``STATE_*``/``DESKTOP_COORDS`` constants); when omitted, ``read_tree``
    imports ``pyatspi`` lazily so importing this module never needs the
    bindings.

    Live verification is **pending a desktop session**: this repo's test box has
    no session and no ``pyatspi``, so only the traversal/parsing logic below is
    tested, against an in-process fake module.
    """

    def __init__(
        self,
        *,
        module: _AtspiModule | None = None,
        clock: Callable[[], float] = time.monotonic,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
    ) -> None:
        self._module = module
        self._clock = clock
        self._max_depth = max_depth
        self._max_nodes = max_nodes

    def read_tree(self, window_hint: str | None, *, timeout_ms: int) -> AtspiNode | None:
        """Snapshot the matching window's subtree, or ``None`` if there is none.

        Raises:
            AtspiUnavailableError: ``pyatspi`` is not installed.
            AtspiTimeoutError: the walk exceeded ``timeout_ms``.
            AtspiAccessError: the accessibility bus query itself failed.
        """
        pyatspi = self._module if self._module is not None else self._import_pyatspi()
        deadline = self._clock() + timeout_ms / 1000.0
        try:
            frame = self._find_frame(pyatspi, window_hint, deadline=deadline)
        except AtspiAccessError:
            raise
        except Exception as exc:  # noqa: BLE001 - the a11y bus is external
            raise AtspiAccessError(f"AT-SPI2 query failed: {exc}") from exc
        if frame is None:
            return None
        budget = [self._max_nodes]
        return self._walk(pyatspi, frame, depth=0, deadline=deadline, budget=budget)

    @staticmethod
    def _import_pyatspi() -> _AtspiModule:
        try:
            import pyatspi
        except Exception as exc:  # noqa: BLE001 - ImportError and friends
            raise AtspiUnavailableError(f"pyatspi bindings not importable: {exc}") from exc
        return pyatspi

    def _find_frame(
        self, pyatspi: _AtspiModule, window_hint: str | None, *, deadline: float
    ) -> _AtspiAccessible | None:
        desktop = pyatspi.Registry.getDesktop(0)
        needle = window_hint.casefold() if window_hint else None
        # One shared enumeration budget for the whole window lookup; each
        # getChildAtIndex call below is charged to it (M-B).
        budget = [self._max_nodes]
        for app in self._children(desktop, deadline=deadline, budget=budget):
            if self._clock() > deadline:
                raise AtspiTimeoutError("AT-SPI2 window lookup exceeded its timeout budget")
            for frame in self._children(app, deadline=deadline, budget=budget):
                if self._clock() > deadline:
                    raise AtspiTimeoutError(
                        "AT-SPI2 window lookup exceeded its timeout budget"
                    )
                if self._role(frame) not in _WINDOW_ROLES:
                    continue
                name = self._name(frame)
                if not name:
                    continue
                if needle is None or needle in name.casefold():
                    return frame
        return None

    def _walk(
        self,
        pyatspi: _AtspiModule,
        accessible: _AtspiAccessible,
        *,
        depth: int,
        deadline: float,
        budget: list[int],
    ) -> AtspiNode:
        if self._clock() > deadline:
            raise AtspiTimeoutError("AT-SPI2 tree walk exceeded its timeout budget")
        budget[0] -= 1
        node = self._node(pyatspi, accessible)
        if depth >= self._max_depth or budget[0] <= 0:
            return node
        children: list[AtspiNode] = []
        for child in self._children(accessible, deadline=deadline, budget=budget):
            if budget[0] <= 0:
                break
            children.append(
                self._walk(
                    pyatspi,
                    child,
                    depth=depth + 1,
                    deadline=deadline,
                    budget=budget,
                )
            )
        return replace(node, children=tuple(children))

    def _node(self, pyatspi: _AtspiModule, accessible: _AtspiAccessible) -> AtspiNode:
        states: set[str] = set()
        state = self._call(accessible, "getState")
        if state is not None:
            for flag, label in (
                ("STATE_SHOWING", "showing"),
                ("STATE_VISIBLE", "visible"),
                ("STATE_ENABLED", "enabled"),
            ):
                constant = getattr(pyatspi, flag, None)
                if constant is None:
                    continue
                try:
                    if state.contains(constant):
                        states.add(label)
                except Exception:  # noqa: BLE001 - corrupt state data claims nothing
                    continue
        x, y, width, height = self._extents(pyatspi, accessible)
        return AtspiNode(
            role=self._role(accessible),
            name=self._name(accessible),
            x=x,
            y=y,
            width=width,
            height=height,
            states=frozenset(states),
        )

    def _children(
        self,
        accessible: _AtspiAccessible,
        *,
        deadline: float,
        budget: list[int],
    ) -> list[_AtspiAccessible]:
        """Readable children of ``accessible``; a corrupt child is skipped.

        ``childCount`` is a claim the bus can corrupt, so it is capped by the
        shared node budget. Both the deadline and that budget are re-checked
        *between* child reads: a slow-but-alive bus behind a huge count
        converts into a bounded :class:`AtspiTimeoutError` or a truncated
        list instead of spinning the walk (M-B). Each ``getChildAtIndex``
        call is charged to the budget, like every other bus read.
        """
        children: list[_AtspiAccessible] = []
        try:
            count = int(accessible.childCount)
        except Exception:  # noqa: BLE001 - corrupt/absent data claims nothing
            return children
        for index in range(min(max(count, 0), self._max_nodes)):
            if self._clock() > deadline:
                raise AtspiTimeoutError(
                    "AT-SPI2 child enumeration exceeded its timeout budget"
                )
            if budget[0] <= 0:
                break
            budget[0] -= 1
            try:
                children.append(accessible.getChildAtIndex(index))
            except Exception:  # noqa: BLE001 - skip a dead/corrupt node
                continue
        return children

    @staticmethod
    def _name(accessible: _AtspiAccessible) -> str:
        try:
            name = accessible.name
        except Exception:  # noqa: BLE001
            return ""
        return name if isinstance(name, str) else ""

    @staticmethod
    def _role(accessible: _AtspiAccessible) -> str:
        role = PyatspiAccess._call(accessible, "getRoleName")
        return role if isinstance(role, str) else ""

    @staticmethod
    def _call(
        accessible: _AtspiAccessible, method: str
    ) -> _AtspiAccessible | None:
        try:
            return getattr(accessible, method)()
        except Exception:  # noqa: BLE001 - missing interface is normal
            return None

    @staticmethod
    def _extents(
        pyatspi: _AtspiModule, accessible: _AtspiAccessible
    ) -> tuple[int | None, int | None, int | None, int | None]:
        component = PyatspiAccess._call(accessible, "queryComponent")
        if component is None:
            return None, None, None, None
        try:
            extents = component.getExtents(pyatspi.DESKTOP_COORDS)
        except Exception:  # noqa: BLE001
            return None, None, None, None
        try:
            if hasattr(extents, "x"):
                values = (extents.x, extents.y, extents.width, extents.height)
            else:
                values = tuple(extents)
            if len(values) != 4:
                return None, None, None, None
            return int(values[0]), int(values[1]), int(values[2]), int(values[3])
        except (TypeError, ValueError):
            return None, None, None, None


__all__ = [
    "AtspiAccess",
    "AtspiAccessError",
    "AtspiAvailable",
    "AtspiCapability",
    "AtspiCapabilityResult",
    "AtspiClient",
    "AtspiError",
    "AtspiHit",
    "AtspiLookup",
    "AtspiLookupResult",
    "AtspiMiss",
    "AtspiNode",
    "AtspiProbe",
    "AtspiProbeError",
    "AtspiTimeoutError",
    "AtspiUnavailable",
    "AtspiUnavailableError",
    "DEFAULT_TIMEOUT_MS",
    "PyatspiAccess",
    "describe_capability",
    "describe_lookup",
    "find_in_tree",
    "normalise_label",
    "probe_pyatspi",
]
