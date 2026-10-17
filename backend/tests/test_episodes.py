"""Episodes store tests (ADR-0002, ADR-0006 layer 4).

Covers the append-only ``episodes.db`` store, the in-memory Live Window, and
the 50%-of-context data-driven flush. Every path is injected (``tmp_path``);
no test touches the real ``~/.thera``.
"""

from __future__ import annotations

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
