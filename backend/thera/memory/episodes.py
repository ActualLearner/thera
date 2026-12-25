"""Episodes — the Long-Term Store plus the in-memory Live Window (ADR-0002/0006).

``episodes.db`` is the Long-Term Store: an **append-only** log of every turn,
``{timestamp, transcript, actions, results}``, in SQLite at
``~/.thera/memory/episodes.db``. The store never writes ``UPDATE`` or
``DELETE`` — the past is never rewritten, which is what makes the log
trustworthy for deictic resolution and time-based recall.

The **Live Window** (ADR-0006 layer 4) holds the last few turns in memory and is
the only conversational history consumers send to Tier 1/2. It is deliberately
not persisted: a reboot drops unflushed turns.

**Flush** is data-driven, not time-driven (ADR-0002): when the Live Window's
token count strictly exceeds 50% of the context window, the whole window is
appended to Episodes and cleared. Boot does not flush. The token count is
injected; the default is a plain words heuristic (``tokens ≈ words / 0.75``) —
a documented approximation, no tokenizer dependency.

After a flush the **Compact Summary** refresh is dispatched asynchronously to
an injectable Nano summarizer (``Callable[[str], str]``), so the fast path is
never blocked: flush itself is synchronous (append + clear, the O(1) seam of
the sawtooth). When no summarizer is supplied the flush still happens and the
summary is simply not refreshed — staleness is bounded, never a crash.

Each refresh re-reads the current prior summary and computes its rolling
digest at *run* time, serialized by ``_summary_lock``: even when a second
flush lands before an earlier refresh finishes, the later refresh rolls from
the latest summary on disk, so the chain never silently drops a window, the
writes are serialized, and summary latency never gates flush.

Nothing here stores or logs API keys or talks to the network: the summarizer
callable encapsulates any Nano client entirely outside this module.

As in the rest of ``thera.memory``, the real system path lives only in
:func:`default_episodes_path`; tests inject ``path`` so nothing touches the
real home directory, and every persistence failure degrades honestly instead
of raising.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from thera.contracts import ActionSequence, Episode, Step, StepResult

#: Default filename relative to ``$HOME``.
DEFAULT_DB_RELATIVE = Path(".thera") / "memory" / "episodes.db"

#: ADR-0002 scale: a ~3k-token Live Window flushes at 50% of this.
DEFAULT_CONTEXT_WINDOW_TOKENS = 6000

_CREATE_EPISODES_SQL = """
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY,
    timestamp REAL NOT NULL,
    transcript TEXT NOT NULL,
    sequence_json TEXT NOT NULL,
    results_json TEXT NOT NULL
)
"""

_INSERT_EPISODE_SQL = (
    "INSERT INTO episodes (timestamp, transcript, sequence_json, results_json)"
    " VALUES (?, ?, ?, ?)"
)


def default_episodes_path() -> Path:
    """Where the store lives by default: ``~/.thera/memory/episodes.db``."""
    return Path.home() / DEFAULT_DB_RELATIVE


def approx_token_count(episodes: list[Episode]) -> int:
    """Default token heuristic: ``tokens ≈ words / 0.75``, rounded up.

    Observes the whole Live Window (transcripts *and* the serialized actions
    and results — that is what a prompt would carry). A deliberately rough,
    dependency-free approximation (about 0.75 words per token). Tests inject
    an exact ``token_count`` instead of relying on it; the flush rule only
    needs monotonicity and magnitude.
    """
    words = len("\n".join(_episode_text(ep) for ep in episodes).split())
    return math.ceil(words / 0.75) if words else 0


def _episode_text(episode: Episode) -> str:
    """Everything one episode contributes to the prompt, as text.

    Transcripts plus the serialized sequence and result payload — the Live
    Window sent to a model is all of it, so token counting would under-count
    if it watched transcripts alone.
    """
    payload = json.dumps(_sequence_to_dict(episode.action_sequence), default=str)
    extra = "\n".join(
        "\n".join(filter(None, (r.stdout, r.stderr, r.reason or "")))
        for r in episode.results
    )
    return episode.transcript + "\n" + payload + "\n" + extra


def _sequence_to_dict(sequence: ActionSequence) -> dict:
    return {
        "steps": [{"tool": s.tool, "args": s.args} for s in sequence.steps],
        "confidence": sequence.confidence,
        "rationale": sequence.rationale,
    }


def _sequence_from_dict(data: dict) -> ActionSequence:
    return ActionSequence(
        steps=[Step(tool=s["tool"], args=s["args"]) for s in data["steps"]],
        confidence=data.get("confidence", 1.0),
        rationale=data.get("rationale", ""),
    )


def _result_to_dict(result: StepResult) -> dict:
    return {
        "step": {"tool": result.step.tool, "args": result.step.args},
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "reason": result.reason,
    }


def _result_from_dict(data: dict) -> StepResult:
    return StepResult(
        step=Step(tool=data["step"]["tool"], args=data["step"]["args"]),
        exit_code=data["exit_code"],
        stdout=data.get("stdout", ""),
        stderr=data.get("stderr", ""),
        reason=data.get("reason"),
    )


@dataclass(frozen=True)
class EpisodeStats:
    """Real store facts for the Memory page (ticket 25).

    ``readable`` is True only when the SQLite handle is usable. A corrupt or
    unopenable store reports ``count=None`` plus a reason — never a fabricated
    zero that would read as "no episodes yet". A typed value crosses the
    memory→composition seam so the frame's shape is not re-derived from a raw
    dict.
    """

    path: str
    bytes: int | None
    count: int | None
    readable: bool
    reason: str | None

    def as_frame(self) -> dict[str, object]:
        """The JSON frame shape; the one place the dict is built."""
        return {
            "path": self.path,
            "bytes": self.bytes,
            "count": self.count,
            "readable": self.readable,
            "reason": self.reason,
        }


class EpisodeStore:
    """The ``MemoryStore`` implementation: append-only Episodes + Live Window.

    Parameters
    ----------
    path:
        SQLite file. Injected so tests never touch ``~/.thera``.
    context_window:
        Model context size in tokens; the flush trigger is 50% of this.
        A non-positive value is a programming error and raises ``ValueError``
        rather than silently disabling persistence.
    token_count:
        ``Callable[[list[Episode]], int]`` over the whole Live Window, so a
        counter can charge for actions and results, not transcripts alone.
    summarizer:
        Optional ``Callable[[str], str]`` (the Nano seam). Absent means the
        Compact Summary is simply never refreshed; flush still works.
    schedule_async:
        ``Callable[[Callable[[], None]], None]`` hook. Default: a daemon
        thread. Tests pass a synchronous runner for determinism.
    clock:
        Zero-argument callable returning epoch seconds.
    """

    def __init__(
        self,
        *,
        path: Path,
        context_window: int = DEFAULT_CONTEXT_WINDOW_TOKENS,
        token_count: Callable[[list[Episode]], int] = approx_token_count,
        summarizer: Callable[[str], str] | None = None,
        schedule_async: Callable[[Callable[[], None]], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(context_window, int) or context_window <= 0:
            # A non-positive window would silently disable persistence with
            # an unbounded in-memory window. A constructor misuse is a
            # programming error: fail loud instead of degrading silently.
            raise ValueError(
                f"context_window must be a positive int, got {context_window!r}"
            )
        self.path = path
        self.summary_path = path.with_name(path.stem + ".compact_summary.txt")
        self.context_window = context_window
        self._token_count = token_count
        self._summarizer = summarizer
        self._schedule_async = schedule_async or self._default_schedule_async
        self._clock = clock
        self._lock = threading.Lock()
        # Serializes Compact Summary refreshes so each roll computes its
        # digest from the prior summary *after* acquiring the lock.
        self._summary_lock = threading.Lock()
        self._window: list[Episode] = []
        self._conn: sqlite3.Connection | None = None
        self._fts: bool | None = None
        self.last_flush_at: float | None = None
        # Attempting the open once up front keeps the first search/append on
        # the normal path; a corrupt file is discovered immediately and the
        # store degrades to in-memory-only for the whole session.
        self._ensure_db()

    # -- protocol: append / live_window -------------------------------------

    def append(self, episode: Episode) -> None:
        """Record one turn in the Live Window, flushing when 50% is crossed.

        The ADR-0002 rule, data-driven: count the window, and if it strictly
        exceeds half the context window, flush inside this append. Boot never
        flushes; nothing happens here on an idle store.
        """
        with self._lock:
            self._window.append(episode)
            if self._token_count(self._window) > 0.5 * self.context_window:
                self._flush_locked()

    def live_window(self) -> list[Episode]:
        """The in-memory Live Window, oldest turn first."""
        with self._lock:
            return list(self._window)

    # -- protocol: flush ---------------------------------------------------

    def flush_live_window(self) -> None:
        """Append every windowed turn to Episodes and clear the window."""
        with self._lock:
            self._flush_locked()

    def _flush_locked(self) -> None:
        if not self._window:
            return
        window = list(self._window)
        inserted_ids: set[int] = set()
        for episode in window:
            if self._insert(episode):
                inserted_ids.add(id(episode))
        if not inserted_ids:
            # The store could not persist a single episode: never clear the
            # window, or the flush would silently forget every turn. Data is
            # retained for a later flush instead.
            return
        self._window = [ep for ep in self._window if id(ep) not in inserted_ids]
        self.last_flush_at = self._clock()
        self._schedule_summary(window=[ep for ep in window if id(ep) in inserted_ids])

    # -- Compact Summary ----------------------------------------------------

    def compact_summary(self) -> str | None:
        """The current Compact Summary text, or ``None`` when never refreshed."""
        try:
            text = self.summary_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return text or None

    def _schedule_summary(self, *, window: list[Episode]) -> None:
        if self._summarizer is None or not window:
            return
        # No digest is computed here on purpose: at flush time the prior
        # summary could still be the one an earlier refresh is about to
        # replace, which would silently drop windows from the chain. The
        # hook re-rolls from disk at run time instead.
        self._schedule_async(self._summary_refresh(window))

    def _summary_digest(self, prior: str | None, window: list[Episode]) -> str:
        """What Nano is asked to roll: the old summary plus the new turns."""
        parts = []
        if prior:
            parts.append(prior)
        parts.extend(ep.transcript for ep in window)
        return "\n".join(parts)

    def _summary_refresh(self, window: list[Episode]) -> Callable[[], None]:
        """Build the background hook for one flush's window.

        The hook re-reads the prior summary and computes the rolling digest
        when it *runs*, serialized by ``_summary_lock`` — so a second flush
        landing before an earlier refresh finishes can never make this hook
        roll from a stale prior.
        """

        summarizer = self._summarizer
        # _schedule_summary only schedules this hook when a summarizer exists;
        # the closure captures the narrowed callable instead of re-reading the
        # Optional attribute (B5: caller invariant, asserted here).
        assert summarizer is not None

        def refresh() -> None:
            with self._summary_lock:
                try:
                    digest = self._summary_digest(self.compact_summary(), window)
                    text = summarizer(digest)
                    if isinstance(text, str) and text.strip():
                        self._write_summary(text)
                except Exception:
                    # A background summary may not crash the process. The
                    # old summary stays; the next refresh rolls from it.
                    pass

        return refresh

    def _write_summary(self, text: str) -> None:
        tmp = self.summary_path.with_name(
            f"{self.summary_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        )
        try:
            tmp.write_text(text.strip(), encoding="utf-8")
            os.replace(tmp, self.summary_path)
        except OSError:
            # Best effort: a failed write leaves no ``.tmp`` litter behind.
            tmp.unlink(missing_ok=True)
            raise

    @staticmethod
    def _default_schedule_async(run: Callable[[], None]) -> None:
        thread = threading.Thread(target=run, daemon=True)
        thread.start()

    # -- protocol: search --------------------------------------------------

    def search(self, query: str, limit: int = 5) -> list[Episode]:
        """Honest keyword search over Episodes, newest first.

        FTS5 when the runtime SQLite provides it, ``LIKE`` otherwise. Every
        term must match somewhere in the transcript. ``[]`` for an empty
        mismatched query, never an error.
        """
        if limit <= 0 or not query or not query.strip():
            return []
        with self._lock:
            rows = self._search_rows(query.strip(), limit)
        return [ep for ep in (self._episode_from_row(r) for r in rows) if ep is not None]

    def search_between(
        self,
        query: str,
        start: float,
        end: float,
        limit: int = 5,
    ) -> list[Episode]:
        """Keyword search restricted to ``start <= timestamp < end``.

        This is the date-scoped recall path ("the assignment from Thursday"):
        a time reference becomes a half-open interval, so an episode that does
        not carry the word "Thursday" is still found by its timestamp. An
        empty query with a valid interval is a pure date scan, not a miss.
        ``[]`` for a reversed/empty interval, never an error.
        """
        if limit <= 0 or start >= end:
            return []
        with self._lock:
            rows = self._search_rows(
                (query or "").strip(), limit, start=start, end=end
            )
        return [ep for ep in (self._episode_from_row(r) for r in rows) if ep is not None]

    def stats(self) -> EpisodeStats:
        """Real store facts for the Memory page (ticket 25).

        ``readable`` is True only when the SQLite handle is usable. A corrupt
        or unopenable store reports ``count=None`` plus a reason — never a
        fabricated zero that would read as "no episodes yet".
        """
        with self._lock:
            conn = self._conn
            if conn is None:
                self._ensure_db()
                conn = self._conn
            if conn is None:
                return EpisodeStats(
                    path=str(self.path),
                    bytes=None,
                    count=None,
                    readable=False,
                    reason=f"episode store unreadable at {self.path}",
                )
            try:
                row = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()
                count = int(row[0]) if row is not None else 0
            except sqlite3.Error:
                self._conn = None
                return EpisodeStats(
                    path=str(self.path),
                    bytes=None,
                    count=None,
                    readable=False,
                    reason=f"episode store unreadable at {self.path}",
                )
        try:
            size: int | None = self.path.stat().st_size
        except OSError:
            size = None
        return EpisodeStats(
            path=str(self.path),
            bytes=size,
            count=count,
            readable=True,
            reason=None,
        )

    def recent(self, limit: int = 20) -> list[Episode]:
        """The newest persisted episodes, newest first (deictic resolution).

        The Live Window is *not* included: callers hold that in memory and
        pass it alongside, so an unflushed turn is never missed and a flushed
        one is never duplicated here.
        """
        return self.recent_page(limit)[0]

    def recent_page(self, limit: int = 20) -> tuple[list[Episode], int | None]:
        """The newest persisted episodes plus the page's unreadable-row count.

        The Live Window is *not* included: callers hold that in memory and
        pass it alongside, so an unflushed turn is never missed and a flushed
        one is never duplicated here.

        ``skipped`` counts only rows the store wrote but could not
        reconstruct. ``None`` is a read failure — the store could not be
        opened, or the query died mid-read — and is never zero: zero means a
        real page in which every row decoded. A caller that drops this
        distinction would render a damaged log as "no episodes yet", which is
        exactly the fabrication the Memory page must not make.
        """
        if limit <= 0:
            return [], 0
        with self._lock:
            conn = self._conn
            if conn is None:
                self._ensure_db()
                conn = self._conn
            if conn is None:
                return [], None
            try:
                rows = list(
                    conn.execute(
                        "SELECT timestamp, transcript, sequence_json, results_json "
                        "FROM episodes ORDER BY timestamp DESC, id DESC LIMIT ?",
                        (limit,),
                    )
                )
            except sqlite3.Error:
                self._conn = None
                return [], None
        episodes: list[Episode] = []
        skipped = 0
        for row in rows:
            episode = self._episode_from_row(row)
            if episode is None:
                skipped += 1
            else:
                episodes.append(episode)
        return episodes, skipped

    # -- SQLite plumbing -----------------------------------------------------

    def _ensure_db(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), check_same_thread=False)
            conn.execute(_CREATE_EPISODES_SQL)
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS episode_fts USING fts5(transcript)"
                )
                self._fts = True
            except sqlite3.Error:
                # Older/no-FTS5 builds: honest LIKE degradation, checked once.
                self._fts = False
            conn.commit()
            self._conn = conn
        except (OSError, sqlite3.Error):
            self._conn = None

    def _insert(self, episode: Episode) -> bool:
        """Append one episode. Returns False when the DB is unreachable."""
        conn = self._conn
        if conn is None:
            self._ensure_db()
            conn = self._conn
        if conn is None:
            return False
        try:
            cur = conn.execute(
                _INSERT_EPISODE_SQL,
                (
                    episode.timestamp,
                    episode.transcript,
                    json.dumps(_sequence_to_dict(episode.action_sequence), default=str),
                    json.dumps([_result_to_dict(r) for r in episode.results], default=str),
                ),
            )
            if self._fts:
                conn.execute(
                    "INSERT INTO episode_fts(rowid, transcript) VALUES (?, ?)",
                    (cur.lastrowid, episode.transcript),
                )
            conn.commit()
            return True
        except sqlite3.Error:
            self._conn = None  # drop the handle; the next op reconnects
            return False

    def _search_rows(
        self,
        query: str,
        limit: int,
        *,
        start: float | None = None,
        end: float | None = None,
    ) -> list[tuple]:
        conn = self._conn
        if conn is None:
            self._ensure_db()
            conn = self._conn
        if conn is None:
            return []
        qualified = (
            "SELECT e.timestamp, e.transcript, e.sequence_json, e.results_json "
            "FROM episodes AS e "
        )
        range_sql, range_params = self._range_clause(start, end)
        terms = query.split()
        try:
            if self._fts and terms:
                rows = list(
                    conn.execute(
                        qualified
                        + "JOIN episode_fts ON episode_fts.rowid = e.id"
                        + " WHERE episode_fts MATCH ?"
                        + range_sql
                        + " ORDER BY e.timestamp DESC, e.id DESC LIMIT ?",
                        (self._fts_query(query), *range_params, limit),
                    )
                )
                if rows:
                    return rows
                # FTS matched nothing: fall through to LIKE so a query the
                # tokenizer would drop (punctuation, quoted text) still uses
                # the plain comparison.
            predicates = ["lower(transcript) LIKE ? ESCAPE '\\'"] * len(terms)
            params: list = self._like_params(query)
            if range_sql:
                predicates.append(range_sql.removeprefix(" AND "))
                params.extend(range_params)
            where = ("WHERE " + " AND ".join(predicates)) if predicates else ""
            return list(
                conn.execute(
                    qualified
                    + where
                    + " ORDER BY e.timestamp DESC, e.id DESC LIMIT ?",
                    (*params, limit),
                )
            )
        except sqlite3.Error:
            self._conn = None
            return []

    @staticmethod
    def _range_clause(
        start: float | None, end: float | None
    ) -> tuple[str, list[float]]:
        clauses: list[str] = []
        params: list[float] = []
        if start is not None:
            clauses.append("e.timestamp >= ?")
            params.append(start)
        if end is not None:
            clauses.append("e.timestamp < ?")
            params.append(end)
        if not clauses:
            return "", params
        return " AND " + " AND ".join(clauses), params

    @staticmethod
    def _fts_query(query: str) -> str:
        return " ".join('"%s"' % t.replace('"', '""') for t in query.split())

    @staticmethod
    def _like_params(query: str) -> list[str]:
        terms = []
        for term in query.split():
            escaped = (
                term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
            )
            terms.append(f"%{escaped.lower()}%")
        return terms

    def _episode_from_row(self, row: tuple) -> Episode | None:
        timestamp, transcript, sequence_json, results_json = row
        try:
            sequence = _sequence_from_dict(json.loads(sequence_json))
            raw_results = json.loads(results_json)
            results = [_result_from_dict(raw) for raw in raw_results]
            return Episode(
                timestamp=float(timestamp),
                transcript=transcript,
                action_sequence=sequence,
                results=results,
            )
        except (json.JSONDecodeError, TypeError, ValueError, KeyError):
            # A row we cannot reconstruct claims nothing, like the .desktop
            # scanner: skip instead of crashing a recall.
            return None
