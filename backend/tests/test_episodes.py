"""Episodes store tests (ADR-0002, ADR-0006 layer 4).

Covers the append-only ``episodes.db`` store, the in-memory Live Window, and
the 50%-of-context data-driven flush. Every path is injected (``tmp_path``);
no test touches the real ``~/.thera``.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Callable

import pytest

from thera.contracts import (
    ActionSequence,
    Episode,
    Step,
    StepResult,
)
from thera.memory.episodes import (
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    EpisodeStore,
    approx_token_count,
)

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

_TIMESTAMP = (i * 1.0 for i in range(100_000))


def _episode(
    transcript: str = "open the file",
    *,
    steps: int = 1,
    results: int | None = 1,
) -> Episode:
    seq = ActionSequence(
        steps=[
            Step(tool="bash", args={"command": f"echo {i}"}) for i in range(steps)
        ],
        confidence=0.9,
        rationale="hit",
    )
    if results is None:
        step_results: list[StepResult] = []
    else:
        step_results = [
            StepResult(
                step=seq.steps[0],
                exit_code=i,
                stdout=f"out {i}",
                stderr=f"err {i}",
                reason=None if i == 0 else "window gone",
            )
            for i in range(results)
        ]
    return Episode(
        timestamp=next(_TIMESTAMP),
        transcript=transcript,
        action_sequence=seq,
        results=step_results,
    )


class FakeClock:
    now = 1_700_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _store(
    tmp_path,
    *,
    token_count: Callable[[list], int] | None = None,
    summarizer=None,
    schedule_async=None,
    clock=None,
    context_window: int | None = None,
) -> EpisodeStore:
    return EpisodeStore(
        path=tmp_path / "memory" / "episodes.db",
        context_window=context_window or DEFAULT_CONTEXT_WINDOW_TOKENS,
        token_count=token_count or approx_token_count,
        summarizer=summarizer,
        schedule_async=schedule_async,
        clock=clock or FakeClock(),
    )


#: Exact counter: tokens == space-separated transcript words. The trigger tests
#: need a crossing constructible to the exact episode; the store's default
#: heuristic also counts serialized actions/results, which would drift.
_exactly_transcript_words = lambda eps: sum(
    len(ep.transcript.split()) for ep in eps
)  # noqa: E731


# ---------------------------------------------------------------------------
# Seam 1 — append feeds the Live Window; it is in-memory, not persisted
# ---------------------------------------------------------------------------


class TestLiveWindow:
    def test_empty_window_degrades_gracefully(self, tmp_path):
        store = _store(tmp_path)
        assert store.live_window() == []
        # Boot from zero: a store with nothing appended flushes nothing.
        store.flush_live_window()
        assert store.live_window() == []

    def test_append_round_trips_the_episode_in_memory(self, tmp_path):
        store = _store(tmp_path)
        ep = _episode(
            spots := "open then click then save the file",
            steps=2,
            results=1,
        )
        store.append(ep)
        window = store.live_window()
        assert window == [ep]
        assert window[0] is ep  # no copy churn for the caller's own episode
        assert window[0].transcript == spots

    def test_window_order_is_append_order_oldest_first(self, tmp_path):
        store = _store(tmp_path)
        eps = [_episode(f"turn {i}") for i in range(4)]
        for ep in eps:
            store.append(ep)
        assert store.live_window() == eps

    def test_returned_window_is_a_fresh_list(self, tmp_path):
        store = _store(tmp_path)
        store.append(_episode("first"))
        window = store.live_window()
        window.append(_episode("sneaky"))
        assert len(store.live_window()) == 1
        assert store.live_window()[0].transcript == "first"

    def test_unflushed_window_is_not_persisted_honest_in_memory_semantics(
        self, tmp_path
    ):
        store = _store(tmp_path)
        store.append(_episode("never flushed"))
        # A reboot drops unflushed turns: the Live Window is in memory, and the
        # durable layer is only written by a flush (pinned by design).
        reopened = _store(tmp_path)
        assert reopened.live_window() == []
        assert reopened.search("never") == []


# ---------------------------------------------------------------------------
# Seam 2 — flush appends everything to Episodes and clears the window
# ---------------------------------------------------------------------------


class TestFlush:
    def test_flush_appends_whole_window_and_clears_it(self, tmp_path):
        store = _store(tmp_path)
        eps = [_episode(f"assignment from turn {i}", steps=2, results=2) for i in range(3)]
        for ep in eps:
            store.append(ep)

        store.flush_live_window()

        assert store.live_window() == []
        found = store.search("turn", limit=10)
        assert [e.transcript for e in found] == [e.transcript for e in reversed(eps)]

    def test_results_round_trip_as_frozen_step_results(self, tmp_path):
        store = _store(tmp_path)
        ep = _episode("the failing turn", steps=1, results=2)
        store.append(ep)
        store.flush_live_window()

        found = store.search("failing")
        assert len(found) == 1
        got = found[0]
        assert got is not ep  # reconstructed, not the same object
        assert got == ep
        assert isinstance(got.results[1], StepResult)
        assert got.results[1].ok is False
        assert got.results[1].reason == "window gone"
        assert got.results[0].ok is True
        assert got.action_sequence.steps[0].args == {"command": "echo 0"}

    def test_flush_on_empty_window_is_a_no_op(self, tmp_path):
        store = _store(tmp_path)
        store.flush_live_window()
        assert store.search("anything") == []

    def test_persistence_across_store_instances_after_flush(self, tmp_path):
        store = _store(tmp_path)
        eps = [_episode(f"thursday turn {i}") for i in range(2)]
        for ep in eps:
            store.append(ep)
        store.flush_live_window()

        reopened = _store(tmp_path)
        assert reopened.live_window() == []  # fresh session, empty window
        found = reopened.search("thursday")
        assert len(found) == 2
        assert found == list(reversed(eps))


# ---------------------------------------------------------------------------
# Seam 3 — data-driven flush: exactly once, at the 50% crossing
# ---------------------------------------------------------------------------


class TestFlushTrigger:
    # 10 transcript tokens per episode; 100-token context window -> the
    # crossing is at 51 tokens, i.e. exactly the 6th append (60 > 50; 5
    # episodes == 50 never strictly exceed half).
    TOKENS_PER_EPISODE = 10
    CONTEXT = 100

    def _ten_token_transcript(self, marker: str) -> str:
        return " ".join(f"{marker}{i}" for i in range(self.TOKENS_PER_EPISODE))

    def _store_at_trigger_scale(self, tmp_path) -> EpisodeStore:
        return _store(
            tmp_path,
            context_window=self.CONTEXT,
            token_count=_exactly_transcript_words,
        )

    def test_no_flush_strictly_before_the_crossing(self, tmp_path):
        store = self._store_at_trigger_scale(tmp_path)
        for i in range(5):
            store.append(_episode(self._ten_token_transcript(f"pre{i}_")))
        assert len(store.live_window()) == 5
        assert store.search("anything", limit=10) == []

    def test_flush_exactly_once_at_the_crossing(self, tmp_path):
        store = self._store_at_trigger_scale(tmp_path)
        for i in range(5):
            store.append(_episode(self._ten_token_transcript(f"pre{i}_")))
        assert len(store.live_window()) == 5  # 50 tokens == 50%: no flush yet

        # The 6th append crosses strict-greater-than 50%: exactly one flush.
        store.append(_episode(self._ten_token_transcript("post0_")))
        assert store.live_window() == []
        hits = store.search("pre4", limit=100)
        assert len(hits) == 1

    def test_flush_is_never_before_or_twice_at_one_crossing(self, tmp_path):
        store = self._store_at_trigger_scale(tmp_path)
        eps = [_episode(self._ten_token_transcript(f"w{i}_")) for i in range(12)]
        for ep in eps:
            store.append(ep)
        # Crossings after episodes 6 and 12: two flushes, 12 distinct rows.
        assert len(store.live_window()) == 0
        found = store.search("w", limit=100)
        assert len(found) == 12
        assert len({e.timestamp for e in found}) == 12  # no duplicated episodes

    def test_second_crossing_after_empty_window_finds_nothing_to_flush(
        self, tmp_path
    ):
        store = self._store_at_trigger_scale(tmp_path)
        for i in range(6):
            store.append(_episode(self._ten_token_transcript(f"first{i}_")))
        assert store.live_window() == []  # first crossing flushed

        for i in range(5):
            store.append(_episode(self._ten_token_transcript(f"second{i}_")))
        assert len(store.live_window()) == 5

        # No double-flush: episodes from the first window exist exactly once.
        assert len(store.search("first", limit=100)) == 6
        assert len(store.search("second", limit=100)) == 0

    def test_default_context_window_matches_the_adr_scale(self):
        # ~3k-token live window flushing at 50% of a ~6k context; documents
        # the ADR-0002 default, not a random magic number.
        assert DEFAULT_CONTEXT_WINDOW_TOKENS == 6000

    @pytest.mark.parametrize("bad", [0, -1], ids=["zero", "negative"])
    def test_context_window_must_be_positive(self, tmp_path, bad):
        # A non-positive window would silently disable persistence with an
        # unbounded in-memory window — a constructor misuse fails loud.
        with pytest.raises(ValueError):
            EpisodeStore(path=tmp_path / "memory" / "episodes.db", context_window=bad)

    def test_positive_context_window_constructs(self, tmp_path):
        store = EpisodeStore(path=tmp_path / "memory" / "episodes.db", context_window=1)
        assert store.context_window == 1


# ---------------------------------------------------------------------------
# Seam 4 — Compact Summary: refresh, rolling digest, honest degradation
# ---------------------------------------------------------------------------


def _recording_summarizer(digests: list[str], texts: list[str]):
    def summarizer(digest: str) -> str:
        digests.append(digest)  # record exactly what Nano received
        text = f"summary of window #{len(digests)}"
        texts.append(text)
        return text

    return summarizer


def _seed_summary(tmp_path, text: str) -> None:
    db = tmp_path / "memory" / "episodes.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    summary = db.parent / "episodes.compact_summary.txt"
    summary.write_text(text, encoding="utf-8")


def _boom(_digest: str) -> str:
    raise RuntimeError("nano is down")


class TestCompactSummary:
    def test_flush_refreshes_summary_and_round_trips_to_disk(self, tmp_path):
        digests: list[str] = []
        texts: list[str] = []
        runs: list = []

        def schedule_async(run):  # synchronous: capture and execute inline
            runs.append(run)
            run()

        store = _store(
            tmp_path,
            summarizer=_recording_summarizer(digests, texts),
            schedule_async=schedule_async,
        )
        eps = [_episode("alpha turn one"), _episode("bravo turn two")]
        for ep in eps:
            store.append(ep)
        store.flush_live_window()

        # One refresh, with the rolling digest: no prior summary yet, so the
        # digest is just the flushed transcripts in flush order.
        assert len(digests) == 1
        assert digests[0] == "alpha turn one\nbravo turn two"
        assert store.compact_summary() == texts[0]

        # A fresh store on the same path reads the same summary from disk.
        reopened = _store(tmp_path)
        assert reopened.compact_summary() == texts[0]

    def test_rolling_digest_starts_from_the_first_summary(self, tmp_path):
        digests: list[str] = []
        texts: list[str] = []
        store = _store(
            tmp_path,
            summarizer=_recording_summarizer(digests, texts),
            schedule_async=lambda run: run(),
        )
        for i in range(2):
            store.append(_episode(f"first window turn {i}"))
        store.flush_live_window()
        first_summary = texts[0]

        for i in range(2):
            store.append(_episode(f"second window turn {i}"))
        store.flush_live_window()

        assert len(digests) == 2
        # Roll: the prior summary leads, and only the newly flushed
        # transcripts are appended after it.
        assert digests[1] == (
            first_summary + "\n" + "second window turn 0\nsecond window turn 1"
        )
        assert digests[1].startswith(first_summary)
        # No duplication: already-summarized episodes are carried forward
        # only inside the prior summary text — the tail after that prefix
        # is exactly the newly flushed transcripts, nothing re-added.
        tail = digests[1][len(first_summary):]
        assert tail == "\n" + "second window turn 0\nsecond window turn 1"
        assert digests[1].count("second window turn 0") == 1

    def test_summary_refresh_rolls_from_the_prior_at_run_time(self, tmp_path):
        digests: list[str] = []
        texts: list[str] = []
        runs: list = []
        store = _store(
            tmp_path,
            summarizer=_recording_summarizer(digests, texts),
            schedule_async=lambda run: runs.append(run),  # captured, not run
        )
        store.append(_episode("first window turn 0"))
        store.flush_live_window()
        store.append(_episode("second window turn 0"))
        store.flush_live_window()

        # Two flushes landed before either refresh ran: nothing has been
        # asked of Nano yet, and no prior summary exists on disk.
        assert len(runs) == 2
        assert digests == []

        runs[0]()
        runs[1]()  # must roll from the summary the first hook just wrote

        assert digests[0] == "first window turn 0"
        # The second hook re-reads the prior at run time, so its digest is
        # the first hook's summary text plus only the second flush's turn —
        # computed at flush time instead of run time, it would be stale and
        # silently drop a window from the chain.
        assert digests[1] == texts[0] + "\n" + "second window turn 0"
        assert store.compact_summary() == texts[1]

    def test_concurrent_refreshes_never_lose_a_roll(self, tmp_path):
        digests: list[str] = []
        marker_one = "alpha window marker"
        marker_two = "bravo window marker"
        gate = threading.Barrier(2)

        def summarizer(digest: str) -> str:
            digests.append(digest)  # record exactly what Nano received
            try:
                gate.wait(timeout=2.0)  # stall both writers so they overlap
            except threading.BrokenBarrierError:
                # A single serialized lock cannot let both arrivals coincide;
                # the first waiter times out and the second crosses a broken
                # gate — either order still exercises the overlap.
                pass
            return "rolled: " + digest

        runs: list = []
        store = _store(
            tmp_path,
            summarizer=summarizer,
            schedule_async=lambda run: runs.append(run),
        )
        store.append(_episode(marker_one))
        store.flush_live_window()
        store.append(_episode(marker_two))
        store.flush_live_window()

        errors: list[BaseException] = []

        def driver(hook) -> None:
            try:
                hook()
            except BaseException as exc:  # surface anything that escapes
                errors.append(exc)

        threads = [threading.Thread(target=driver, args=(hook,)) for hook in runs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5.0)
        # Defensive: a hung join must fail the test, never hang the suite.
        assert all(not thread.is_alive() for thread in threads)

        assert errors == []
        assert len(digests) == 2
        # The final file on disk must carry the roll of both windows: the
        # last writer's digest starts from the first writer's summary text.
        final = store.compact_summary()
        assert final is not None
        assert marker_one in final
        assert marker_two in final
        # A unique-per-write tmp also means no shared-tmp litter afterwards.
        litter = [
            p
            for p in store.summary_path.parent.iterdir()
            if p.name.endswith(".tmp")
        ]
        assert litter == []

    def test_without_summarizer_flush_still_works_and_summary_is_none(
        self, tmp_path
    ):
        store = _store(tmp_path)  # no summarizer, default scheduler
        eps = [_episode(f"no summary expected {i}") for i in range(2)]
        for ep in eps:
            store.append(ep)

        store.flush_live_window()  # must not raise

        assert store.live_window() == []  # flush still clears the window
        assert [e.transcript for e in store.search("no summary", limit=10)] == [
            e.transcript for e in reversed(eps)
        ]
        assert store.compact_summary() is None


class TestSummarizerDegradation:
    @pytest.mark.parametrize(
        "bad",
        [_boom, lambda _digest: b"binary", lambda _digest: ""],
        ids=["raises", "bytes-garbage", "empty-string"],
    )
    def test_bad_summarizer_never_breaks_flush_and_keeps_prior_summary(
        self, tmp_path, bad
    ):
        prior = "the previous honest summary"
        _seed_summary(tmp_path, prior)
        store = _store(
            tmp_path,
            summarizer=bad,
            schedule_async=lambda run: run(),  # run the failure inline
        )

        store.append(_episode("turn through a broken summarizer"))
        store.flush_live_window()  # must not propagate the failure

        # The window did flush (the episode is durable) ...
        assert store.live_window() == []
        assert len(store.search("broken summarizer", limit=5)) == 1
        # ... and the previous summary survives untouched.
        assert store.compact_summary() == prior


class TestCorruptDb:
    def test_garbage_file_degrades_to_memory_and_retains_the_window(
        self, tmp_path
    ):
        db = tmp_path / "memory" / "episodes.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"this is not a sqlite database\n" * 4)

        store = EpisodeStore(path=db, clock=FakeClock())  # must not raise

        assert store.live_window() == []

        ep = _episode("turn in a broken regime")
        store.append(ep)
        assert [e.transcript for e in store.live_window()] == [
            "turn in a broken regime"
        ]

        # Flush cannot persist anything, so it must not drop the data: the
        # window is retained for a later flush, never cleared.
        store.flush_live_window()
        assert store.live_window() == [ep]

        # And search honestly claims nothing was ever recalled.
        assert store.search("broken") == []


class TestDefaultScheduler:
    def test_without_the_hook_the_thread_scheduler_is_wired(self, tmp_path):
        store = _store(tmp_path)
        assert store._schedule_async is EpisodeStore._default_schedule_async

        injected = _store(tmp_path, schedule_async=lambda run: run())
        assert injected._schedule_async is not EpisodeStore._default_schedule_async


class TestStoreStats:
    """Ticket 25: the Memory page needs real store facts, never guesses."""

    def test_stats_reports_path_bytes_count_and_readability(self, tmp_path):
        store = _store(tmp_path)

        empty = store.stats()
        assert empty["path"].endswith("episodes.db")
        assert empty["readable"] is True
        assert empty["count"] == 0
        assert empty["bytes"] is not None and empty["bytes"] > 0

        store.append(_episode("open the file"))
        store.flush_live_window()

        filled = store.stats()
        assert filled["readable"] is True
        assert filled["count"] == 1
        assert filled["bytes"] >= empty["bytes"]

    def test_a_corrupt_store_reports_unreadable_instead_of_zero(self, tmp_path):
        db = tmp_path / "memory" / "episodes.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"this is not a sqlite database\n" * 4)

        store = EpisodeStore(path=db, clock=FakeClock())
        stats = store.stats()

        assert stats["readable"] is False
        assert stats["count"] is None
        assert stats["reason"]


class TestRecentPage:
    """Ticket 25 review: a readable store whose rows cannot be decoded is
    labelled, never folded into a fabricated empty log."""

    def test_recent_page_counts_rows_it_cannot_reconstruct(self, tmp_path):
        store = _store(tmp_path)
        store.append(_episode("good turn"))
        store.flush_live_window()
        assert store.stats()["count"] == 1

        # Damage the row the store itself wrote. The store never writes
        # UPDATE; an external writer (or a broken version of it) could have.
        conn = store._conn
        conn.execute("UPDATE episodes SET sequence_json = '{not json'")
        conn.commit()

        episodes, skipped = store.recent_page()
        assert episodes == []
        assert skipped == 1
        assert store.recent() == [], "recent() is the page's rows, unchanged"

    def test_a_mid_read_failure_is_none_never_zero(self, tmp_path):
        store = _store(tmp_path)
        store.append(_episode("mid read failure"))
        store.flush_live_window()

        class MidReadFailure:
            """A handle whose query dies part-way through the read."""

            @staticmethod
            def execute(*_args, **_kwargs):
                raise sqlite3.Error("disk I/O error")

        store._conn = MidReadFailure()  # type: ignore[assignment]

        episodes, skipped = store.recent_page()
        assert episodes == []
        assert skipped is None

    def test_a_non_positive_limit_is_an_empty_page_with_no_skips(self, tmp_path):
        store = _store(tmp_path)
        store.append(_episode("limit zero"))
        store.flush_live_window()
        assert store.recent_page(0) == ([], 0)
