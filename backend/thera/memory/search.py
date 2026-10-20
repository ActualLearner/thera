"""memory_search — implicit trigger, keyword recall, and deictic resolution.

The Long-Term Store already exists (``episodes.db``, ticket 05). This module is
the *planning-time* adapter that decides when Tier 1 needs it and what it gets
back. Two honest constraints shape it:

* **No embedding model is installed.** Retrieval is SQLite FTS5/``LIKE``
  keyword search plus in-house term-frequency ranking and a SQL timestamp
  range. Anything the ADRs call "vector" is not implemented here; the result
  carries ``method="keyword…"`` so no caller can mistake it for semantics.
* **The trigger is deterministic.** "Nano chooses memory_search" is modelled
  as a pure reference classifier: a time phrase, an episodic phrase ("what did
  I do…"), or a deictic phrase ("undo that"), plus a check that the supplied
  Live Window / Compact Summary cannot answer it. That decision is testable
  without a model, and the retrieved hits are injected into the Tier-1 user
  message. A model-emitted ``memory_search`` step is still allow-listed by the
  frozen contracts, but execution is not this ticket's path.

Data failures degrade: a broken store becomes ``SearchMiss(reason="memory
store unavailable…")``, never an exception into the app. Internal shape
errors (an outcome variant no ``match`` handles) crash loudly per B5.

Deictic resolution (ADR-0006) picks the most recent matching antecedent from
the Live Window first, then persisted Episodes, and checks liveness with
``pc_state_snapshot()``. When liveness fails it returns one honest sentence
and offers the obvious next step; it never fabricates a live window.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol, assert_never

from thera.contracts import Episode, Step
from thera.memory.state import PcStateSnapshot, pc_state_snapshot

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------


class ReferenceKind(str, Enum):
    """Why a turn needs the Long-Term Store."""

    TIME = "time"
    EPISODIC = "episodic"
    DEICTIC = "deictic"


@dataclass(frozen=True)
class TimeRange:
    """Half-open local-time interval ``[start, end)`` in epoch seconds."""

    start: float
    end: float
    label: str


@dataclass(frozen=True)
class SearchTriggered:
    query: str
    reference: ReferenceKind
    time_range: TimeRange | None
    reason: str


@dataclass(frozen=True)
class SearchSkipped:
    reason: str
    reference: ReferenceKind | None = None


SearchDecision = SearchTriggered | SearchSkipped


@dataclass(frozen=True)
class EpisodeHit:
    episode: Episode
    score: float
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class SearchHits:
    query: str
    hits: tuple[EpisodeHit, ...]
    method: str
    reference: ReferenceKind
    time_range: TimeRange | None


@dataclass(frozen=True)
class SearchMiss:
    query: str
    reason: str
    reference: ReferenceKind | None
    time_range: TimeRange | None


@dataclass(frozen=True)
class RecallSkipped:
    reason: str
    reference: ReferenceKind | None


RecallOutcome = SearchHits | SearchMiss | RecallSkipped


class AntecedentKind(str, Enum):
    WINDOW = "window"
    PATH = "path"
    CLICK = "click"


@dataclass(frozen=True)
class Antecedent:
    """The step a deictic reference resolves to, plus the live target."""

    episode: Episode
    step_index: int
    kind: AntecedentKind
    target: str
    window_hint: str | None = None


class LivenessStatus(str, Enum):
    VERIFIED = "verified"
    NOT_APPLICABLE = "not_applicable"


class LivenessFailureReason(str, Enum):
    WINDOW_GONE = "window_gone"
    PATH_GONE = "path_gone"
    SNAPSHOT_UNAVAILABLE = "snapshot_unavailable"


@dataclass(frozen=True)
class DeicticResolved:
    antecedent: Antecedent
    liveness: LivenessStatus


@dataclass(frozen=True)
class DeicticLivenessFailed:
    antecedent: Antecedent
    reason: LivenessFailureReason
    sentence: str


@dataclass(frozen=True)
class DeicticNoAntecedent:
    reason: str


DeicticOutcome = DeicticResolved | DeicticLivenessFailed | DeicticNoAntecedent


class EpisodeSearch(Protocol):
    """The store seam this module needs; ``EpisodeStore`` satisfies it."""

    def search(self, query: str, limit: int = 5) -> list[Episode]: ...

    def search_between(
        self, query: str, start: float, end: float, limit: int = 5
    ) -> list[Episode]: ...

    def recent(self, limit: int = 20) -> list[Episode]: ...


# ---------------------------------------------------------------------------
# Deterministic reference classification
# ---------------------------------------------------------------------------

_WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

_MONTHS: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY_ALT = "|".join(_WEEKDAYS)
_MONTH_DAY = re.compile(
    rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", re.IGNORECASE
)
_DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_ALT})\b", re.IGNORECASE
)
_WEEKDAY = re.compile(rf"\b({_WEEKDAY_ALT})\b", re.IGNORECASE)
_DAYS_AGO = re.compile(r"\b(\d{1,2})\s+days?\s+ago\b", re.IGNORECASE)
_LAST_WEEK = re.compile(r"\blast week\b", re.IGNORECASE)
_THIS_WEEK = re.compile(r"\bthis week\b", re.IGNORECASE)

_DEICTIC = re.compile(
    r"\b(?:that|this|it|the one(?:\s+you\s+just)?|the last thing|undo)\b",
    re.IGNORECASE,
)
_EPISODIC = re.compile(
    r"\b(?:remember|recall|earlier|previously|before|last time|"
    r"the other day|what did i|when did i|ago|history)\b",
    re.IGNORECASE,
)

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "from",
        "on",
        "at",
        "in",
        "of",
        "for",
        "to",
        "with",
        "about",
        "up",
        "bring",
        "show",
        "find",
        "get",
        "me",
        "my",
        "i",
        "what",
        "did",
        "do",
        "does",
        "you",
        "please",
        "can",
        "could",
        "remember",
        "recall",
        "earlier",
        "previously",
        "before",
        "ago",
        "last",
        "time",
        "thing",
        "one",
        "just",
        "that",
        "this",
        "it",
        "undo",
        "previous",
        "other",
        "day",
        "week",
        "open",
        "opened",
        "close",
        "closed",
        "click",
        "clicked",
        "type",
        "typed",
        "activate",
        "activated",
        "switch",
        "switched",
        "move",
        "moved",
        "resize",
        "resized",
        "minimize",
        "minimized",
        "maximize",
        "maximized",
        "go",
        "went",
        "back",
        "today",
        "yesterday",
        "memory",
        "search",
    }
    | set(_WEEKDAYS)
    | set(_MONTHS)
)

_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

#: One retrieved transcript in the Tier-1 prompt is capped: retrieval is
#: bounded by count *and* size so a long turn cannot blow the 0–2 episode budget.
_MAX_PROMPT_EPISODE_CHARS = 500


def _day_range(year: int, month: int, day: int, label: str) -> TimeRange | None:
    try:
        start = datetime(year, month, day)
    except ValueError:
        return None
    return TimeRange(
        start=start.timestamp(),
        end=(start + timedelta(days=1)).timestamp(),
        label=label,
    )


def parse_time_range(transcript: str, now: float) -> TimeRange | None:
    """Resolve a spoken time reference to one local calendar day (or week).

    Supported, deliberately small grammar: explicit ``Month Day`` / ``Day
    Month``, weekday names (most recent occurrence, today included), ``today``,
    ``yesterday``, ``last week`` / ``this week`` (Monday-based), and ``N days
    ago``. No timezone maths beyond the local calendar, and no claim about
    times of day. Unrecognised text is ``None``.
    """
    text = transcript.casefold()
    now_dt = datetime.fromtimestamp(now)
    today = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)

    explicit = _MONTH_DAY.search(text)
    if explicit is not None:
        label = explicit.group(0).title()
        month = _MONTHS[explicit.group(1).casefold()]
        day = int(explicit.group(2))
        year = now_dt.year
        candidate = _day_range(year, month, day, label)
        if candidate is not None and candidate.start > now + 86400:
            candidate = _day_range(year - 1, month, day, label)
        if candidate is not None:
            return candidate

    explicit = _DAY_MONTH.search(text)
    if explicit is not None:
        label = explicit.group(0).title()
        day = int(explicit.group(1))
        month = _MONTHS[explicit.group(2).casefold()]
        year = now_dt.year
        candidate = _day_range(year, month, day, label)
        if candidate is not None and candidate.start > now + 86400:
            candidate = _day_range(year - 1, month, day, label)
        if candidate is not None:
            return candidate

    weekday = _WEEKDAY.search(text)
    if weekday is not None:
        target = _WEEKDAYS[weekday.group(1).casefold()]
        days_back = (today.weekday() - target) % 7
        start = today - timedelta(days=days_back)
        return TimeRange(
            start=start.timestamp(),
            end=(start + timedelta(days=1)).timestamp(),
            label=weekday.group(1).title(),
        )

    if re.search(r"\btoday\b", text):
        return TimeRange(
            start=today.timestamp(),
            end=(today + timedelta(days=1)).timestamp(),
            label="today",
        )
    if re.search(r"\byesterday\b", text):
        start = today - timedelta(days=1)
        return TimeRange(
            start=start.timestamp(),
            end=today.timestamp(),
            label="yesterday",
        )

    if _LAST_WEEK.search(text) or _THIS_WEEK.search(text):
        week_start = today - timedelta(days=today.weekday())
        if _LAST_WEEK.search(text):
            start = week_start - timedelta(days=7)
            end = week_start
            label = "last week"
        else:
            start = week_start
            end = week_start + timedelta(days=7)
            label = "this week"
        return TimeRange(start=start.timestamp(), end=end.timestamp(), label=label)

    days_ago = _DAYS_AGO.search(text)
    if days_ago is not None:
        start = today - timedelta(days=int(days_ago.group(1)))
        return TimeRange(
            start=start.timestamp(),
            end=(start + timedelta(days=1)).timestamp(),
            label=days_ago.group(0),
        )
    return None


def is_deictic_reference(transcript: str) -> bool:
    """Whether the turn points at an antecedent rather than naming it."""
    return _DEICTIC.search(transcript) is not None


def _content_terms(text: str) -> tuple[str, ...]:
    """Content words used for keyword ranking; order-preserving, deduplicated."""
    seen: set[str] = set()
    terms: list[str] = []
    for raw in re.findall(r"[a-z0-9][a-z0-9'_-]*", text.casefold()):
        term = raw.strip("'_-")
        if len(term) < 2 or term in _STOPWORDS or term in seen:
            continue
        seen.add(term)
        terms.append(term)
    return tuple(terms)


def _episode_haystack(episode: Episode) -> str:
    parts = [episode.transcript]
    for result in episode.results:
        parts.extend(filter(None, (result.stdout, result.stderr)))
    for step in episode.action_sequence.steps:
        parts.append(step.tool)
        parts.extend(step.args.keys())
        parts.append(" ".join(str(value) for value in step.args.values()))
    return "\n".join(parts).casefold()


def _score(episode: Episode, terms: tuple[str, ...]) -> tuple[float, tuple[str, ...]]:
    """Term-frequency overlap. Honest keyword ranking, never semantics."""
    if not terms:
        return 1.0, ()
    haystack = _episode_haystack(episode)
    matched = tuple(term for term in terms if term in haystack)
    score = sum(haystack.count(term) for term in matched) / len(terms)
    return float(score), matched


def _clip(text: str, limit: int = _MAX_PROMPT_EPISODE_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# MemorySearchService
# ---------------------------------------------------------------------------


class MemorySearchService:
    """Deterministic trigger + keyword recall over ``episodes.db``.

    ``live_window`` / ``compact_summary`` are read callables so the service
    sees the same in-memory window the planner sees. They are optional: a
    caller that already holds the window can pass it to :meth:`decide` /
    :meth:`recall` directly.
    """

    def __init__(
        self,
        store: EpisodeSearch,
        *,
        now: Callable[[], float] = time.time,
        max_hits: int = 2,
        live_window: Callable[[], list[Episode]] | None = None,
        compact_summary: Callable[[], str | None] | None = None,
        snapshot: Callable[[], PcStateSnapshot | None] = pc_state_snapshot,
        path_exists: Callable[[str], bool] | None = None,
    ) -> None:
        if max_hits < 1:
            raise ValueError(f"max_hits must be >= 1, got {max_hits!r}")
        self._store = store
        self._now = now
        self.max_hits = max_hits
        self._live_window = live_window
        self._compact_summary = compact_summary
        self._snapshot = snapshot
        self._path_exists = path_exists

    # -- trigger -----------------------------------------------------------

    def decide(
        self,
        transcript: str,
        live_window: list[Episode],
        compact_summary: str | None,
    ) -> SearchDecision:
        """Whether the window/summary can answer the reference, and if not why."""
        time_range = parse_time_range(transcript, self._now())
        reference: ReferenceKind | None
        if time_range is not None:
            reference = ReferenceKind.TIME
        elif is_deictic_reference(transcript):
            reference = ReferenceKind.DEICTIC
        elif _EPISODIC.search(transcript):
            reference = ReferenceKind.EPISODIC
        else:
            return SearchSkipped("no memory reference")

        terms = _content_terms(transcript)

        if reference is ReferenceKind.TIME:
            if time_range is not None and any(
                time_range.start <= ep.timestamp < time_range.end
                for ep in live_window
            ):
                return SearchSkipped(
                    "the Live Window already covers that time", reference
                )
        elif reference is ReferenceKind.DEICTIC:
            if any(extract_antecedent(ep) is not None for ep in live_window):
                return SearchSkipped(
                    "the Live Window already has an antecedent", reference
                )
        else:  # EPISODIC
            if terms:
                haystack = "\n".join(
                    [ep.transcript for ep in live_window]
                    + ([compact_summary] if compact_summary else [])
                ).casefold()
                if all(term in haystack for term in terms):
                    return SearchSkipped(
                        "the Live Window / Compact Summary already covers it",
                        reference,
                    )

        return SearchTriggered(
            query=" ".join(terms),
            reference=reference,
            time_range=time_range,
            reason="the reference is outside the Live Window / Compact Summary",
        )

    # -- recall ------------------------------------------------------------

    def recall(
        self,
        transcript: str,
        live_window: list[Episode] | None = None,
        compact_summary: str | None = None,
    ) -> RecallOutcome:
        decision = self.decide(
            transcript,
            live_window if live_window is not None else self._window(),
            compact_summary
            if compact_summary is not None
            else self._summary(),
        )
        if isinstance(decision, SearchSkipped):
            return RecallSkipped(decision.reason, decision.reference)

        terms = tuple(decision.query.split())
        try:
            episodes = self._candidates(decision)
        except Exception as exc:  # store/external failure: labelled miss (A3)
            return SearchMiss(
                query=decision.query,
                reason=f"memory store unavailable: {type(exc).__name__}",
                reference=decision.reference,
                time_range=decision.time_range,
            )

        ranked: list[EpisodeHit] = []
        for episode in episodes:
            score, matched = _score(episode, terms)
            if terms and not matched:
                continue
            ranked.append(
                EpisodeHit(episode=episode, score=score, matched_terms=matched)
            )
        ranked.sort(key=lambda hit: (-hit.score, -hit.episode.timestamp))

        if not ranked:
            return SearchMiss(
                query=decision.query,
                reason="no episode matched the reference",
                reference=decision.reference,
                time_range=decision.time_range,
            )
        return SearchHits(
            query=decision.query,
            hits=tuple(ranked[: self.max_hits]),
            method=self._method(decision.reference),
            reference=decision.reference,
            time_range=decision.time_range,
        )

    def planning_context(self, transcript: str) -> str | None:
        """The bounded text injected into the Tier-1 user message, or None."""
        return self.format_for_prompt(self.recall(transcript))

    def resolve_deictic(
        self,
        transcript: str,
        *,
        live_window: list[Episode] | None = None,
    ) -> DeicticOutcome:
        return resolve_deictic(
            transcript,
            self._store,
            self._snapshot,
            live_window=live_window if live_window is not None else self._window(),
            path_exists=self._path_exists,
        )

    # -- internals ---------------------------------------------------------

    def _window(self) -> list[Episode]:
        if self._live_window is None:
            return []
        try:
            return list(self._live_window())
        except Exception:  # data read failure: no window evidence
            return []

    def _summary(self) -> str | None:
        if self._compact_summary is None:
            return None
        try:
            return self._compact_summary()
        except Exception:
            return None

    def _candidates(self, decision: SearchTriggered) -> list[Episode]:
        fetch = max(self.max_hits * 10, 20)
        if decision.reference is ReferenceKind.TIME and decision.time_range is not None:
            return self._store.search_between(
                decision.query,
                decision.time_range.start,
                decision.time_range.end,
                limit=fetch,
            )
        if decision.reference is ReferenceKind.DEICTIC or not decision.query:
            return self._store.recent(limit=fetch)
        return self._store.search(decision.query, limit=fetch)

    @staticmethod
    def _method(reference: ReferenceKind) -> str:
        match reference:
            case ReferenceKind.TIME:
                return "keyword+date-range"
            case ReferenceKind.EPISODIC:
                return "keyword"
            case ReferenceKind.DEICTIC:
                return "recent+keyword"
            case _:  # pragma: no cover - exhaustiveness proof
                assert_never(reference)

    @staticmethod
    def format_for_prompt(outcome: RecallOutcome) -> str | None:
        """Render hits / a miss for the planner; skipped turns add nothing."""
        match outcome:
            case SearchHits():
                lines = [
                    f"memory_search ({outcome.method}) retrieved "
                    f"{len(outcome.hits)} episode(s) for {outcome.query!r}:"
                ]
                for hit in outcome.hits:
                    when = datetime.fromtimestamp(hit.episode.timestamp).isoformat(
                        sep=" ", timespec="seconds"
                    )
                    tools = ", ".join(
                        step.tool for step in hit.episode.action_sequence.steps
                    )
                    lines.append(f"- [{when}] {_clip(hit.episode.transcript)} (tools: {tools})")
                lines.append(
                    "Use these episodes as evidence; do not invent turns that are "
                    "not listed."
                )
                return "\n".join(lines)
            case SearchMiss():
                return (
                    f"memory_search found no matching episode for {outcome.query!r} "
                    f"({outcome.reason}); do not invent a remembered turn."
                )
            case RecallSkipped():
                return None
            case _:  # pragma: no cover - exhaustiveness proof
                assert_never(outcome)


# ---------------------------------------------------------------------------
# Antecedent extraction and liveness
# ---------------------------------------------------------------------------


def extract_antecedent(episode: Episode) -> Antecedent | None:
    """The newest actionable step in one episode, as a deictic antecedent."""
    for index in range(len(episode.action_sequence.steps) - 1, -1, -1):
        step: Step = episode.action_sequence.steps[index]
        window = _string_arg(step, "window")
        if step.tool == "wmctrl" and window:
            return Antecedent(episode, index, AntecedentKind.WINDOW, window)
        if step.tool == "xdotool" and step.args.get("action") == "windowactivate" and window:
            return Antecedent(episode, index, AntecedentKind.WINDOW, window)
        if step.tool == "gui_click":
            target = _string_arg(step, "target")
            if target:
                return Antecedent(
                    episode,
                    index,
                    AntecedentKind.CLICK,
                    target,
                    window_hint=_string_arg(step, "window_hint"),
                )
        if step.tool == "xdg-open":
            target = _string_arg(step, "target")
            if target:
                return Antecedent(episode, index, AntecedentKind.PATH, target)
    return None


def _string_arg(step: Step, key: str) -> str | None:
    value = step.args.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _window_ids_equal(left: str, right: str) -> bool:
    try:
        return int(left, 0) == int(right, 0)
    except (TypeError, ValueError):
        return left.casefold() == right.casefold()


def _window_alive(snapshot: PcStateSnapshot, antecedent: Antecedent) -> bool:
    if antecedent.kind is AntecedentKind.CLICK:
        hint = antecedent.window_hint
        if not hint:
            return True  # no window named: nothing to check against
        needle = hint.casefold()
        return any(needle in window.title.casefold() for window in snapshot.windows)
    needle = antecedent.target.casefold()
    return any(
        _window_ids_equal(window.window_id, antecedent.target)
        or needle in window.title.casefold()
        for window in snapshot.windows
    )


def _is_url(target: str) -> bool:
    return _URL.match(target) is not None


def _is_path_like(target: str) -> bool:
    return target.startswith(("/", "~", "."))


def _safe_snapshot(
    provider: Callable[[], PcStateSnapshot | None],
) -> PcStateSnapshot | None:
    try:
        snapshot = provider()
    except Exception:  # data/external failure: cannot verify, never raise
        return None
    return snapshot if isinstance(snapshot, PcStateSnapshot) else None


def _safe_path_exists(check: Callable[[str], bool], target: str) -> bool | None:
    try:
        return bool(check(target))
    except Exception:
        return None


def _antecedent_kind_words(antecedent: Antecedent) -> str:
    """Kind synonyms so "the file/window I opened" matches its antecedent."""
    match antecedent.kind:
        case AntecedentKind.WINDOW:
            return "window app application"
        case AntecedentKind.PATH:
            return "file path document folder"
        case AntecedentKind.CLICK:
            return "click button control"
        case _:  # pragma: no cover - exhaustiveness proof
            assert_never(antecedent.kind)


def _liveness_sentence(antecedent: Antecedent, reason: LivenessFailureReason) -> str:
    match reason:
        case LivenessFailureReason.WINDOW_GONE:
            return (
                f'The window "{antecedent.target}" I last acted on is no longer '
                'open, so I can\'t undo that — say "undo the one before" to try '
                "the previous step."
            )
        case LivenessFailureReason.PATH_GONE:
            return (
                f'The file "{antecedent.target}" I last opened is no longer '
                'there, so I can\'t undo that — say "undo the one before" to try '
                "the previous step."
            )
        case LivenessFailureReason.SNAPSHOT_UNAVAILABLE:
            return (
                "I can't check whether that is still there right now, so I "
                "won't undo anything — try again when the desktop is responsive."
            )
        case _:  # pragma: no cover - exhaustiveness proof
            assert_never(reason)


def _check_window_liveness(
    antecedent: Antecedent,
    snapshot: Callable[[], PcStateSnapshot | None],
) -> DeicticResolved | DeicticLivenessFailed:
    live = _safe_snapshot(snapshot)
    if live is None or live.degraded_reason is not None:
        return DeicticLivenessFailed(
            antecedent,
            LivenessFailureReason.SNAPSHOT_UNAVAILABLE,
            _liveness_sentence(antecedent, LivenessFailureReason.SNAPSHOT_UNAVAILABLE),
        )
    if not _window_alive(live, antecedent):
        return DeicticLivenessFailed(
            antecedent,
            LivenessFailureReason.WINDOW_GONE,
            _liveness_sentence(antecedent, LivenessFailureReason.WINDOW_GONE),
        )
    return DeicticResolved(antecedent, LivenessStatus.VERIFIED)


def resolve_deictic(
    reference: str,
    store: EpisodeSearch,
    snapshot: Callable[[], PcStateSnapshot | None] = pc_state_snapshot,
    *,
    live_window: list[Episode] | None = None,
    path_exists: Callable[[str], bool] | None = None,
) -> DeicticOutcome:
    """Resolve "undo that" to the most recent matching antecedent + liveness.

    Candidates are the Live Window newest-first, then persisted Episodes
    newest-first. Content words in the reference (``"undo the browser
    window"``) narrow the match; a bare ``"undo that"`` takes the newest
    actionable step. A missing snapshot or a gone window/file is a labelled
    one-sentence explanation, never an exception and never a fabricated
    "still open".
    """
    if not is_deictic_reference(reference):
        return DeicticNoAntecedent("not a deictic reference")

    terms = _content_terms(reference)
    candidates = list(reversed(live_window or []))
    try:
        candidates.extend(store.recent(limit=20))
    except Exception:
        if not candidates:
            return DeicticNoAntecedent("memory store unavailable and no Live Window")

    antecedent: Antecedent | None = None
    for episode in candidates:
        candidate = extract_antecedent(episode)
        if candidate is None:
            continue
        if terms:
            haystack = (
                _episode_haystack(episode)
                + "\n"
                + candidate.target.casefold()
                + "\n"
                + _antecedent_kind_words(candidate)
            )
            if not all(term in haystack for term in terms):
                continue
        antecedent = candidate
        break

    if antecedent is None:
        return DeicticNoAntecedent("no matching antecedent in the Live Window or Episodes")

    if antecedent.kind is AntecedentKind.WINDOW:
        return _check_window_liveness(antecedent, snapshot)

    if antecedent.kind is AntecedentKind.CLICK:
        if not antecedent.window_hint:
            return DeicticResolved(antecedent, LivenessStatus.NOT_APPLICABLE)
        return _check_window_liveness(antecedent, snapshot)

    if antecedent.kind is AntecedentKind.PATH:
        target = antecedent.target
        if _is_url(target) or not _is_path_like(target):
            # A URL/app target has no local liveness fact to check.
            return DeicticResolved(antecedent, LivenessStatus.NOT_APPLICABLE)
        exists = _safe_path_exists(
            path_exists or (lambda value: Path(value).expanduser().exists()),
            target,
        )
        if exists is None:
            return DeicticLivenessFailed(
                antecedent,
                LivenessFailureReason.SNAPSHOT_UNAVAILABLE,
                _liveness_sentence(
                    antecedent, LivenessFailureReason.SNAPSHOT_UNAVAILABLE
                ),
            )
        if not exists:
            return DeicticLivenessFailed(
                antecedent,
                LivenessFailureReason.PATH_GONE,
                _liveness_sentence(antecedent, LivenessFailureReason.PATH_GONE),
            )
        return DeicticResolved(antecedent, LivenessStatus.VERIFIED)

    assert_never(antecedent.kind)


__all__ = [
    "Antecedent",
    "AntecedentKind",
    "DeicticLivenessFailed",
    "DeicticNoAntecedent",
    "DeicticOutcome",
    "DeicticResolved",
    "EpisodeHit",
    "LivenessFailureReason",
    "LivenessStatus",
    "MemorySearchService",
    "RecallOutcome",
    "RecallSkipped",
    "ReferenceKind",
    "SearchDecision",
    "SearchHits",
    "SearchMiss",
    "SearchSkipped",
    "SearchTriggered",
    "TimeRange",
    "extract_antecedent",
    "is_deictic_reference",
    "parse_time_range",
    "resolve_deictic",
]
