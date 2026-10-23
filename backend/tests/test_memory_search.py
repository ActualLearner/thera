"""memory_search — implicit trigger, keyword recall, deictic resolution.

Every search runs against a real ``EpisodeStore`` in ``tmp_path`` (the same
append-only path the app uses), with the clock and the machine snapshot
injected. No test touches ``~/.thera``, a real desktop, or the network.

The retrieval is honest keyword/FTS5 ranking: there is no embedding model in
this build. Tests pin that label instead of claiming semantic vectors.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from thera.contracts import Tool

from thera.contracts import TIER1_TOOLS, ActionSequence, Episode, Step, StepResult
from thera.memory.episodes import EpisodeStore
from thera.memory.search import (
    DeicticLivenessFailed,
    DeicticNoAntecedent,
    DeicticResolved,
    EpisodeHit,
    LivenessFailureReason,
    LivenessStatus,
    MemorySearchService,
    RecallSkipped,
    ReferenceKind,
    SearchHits,
    SearchMiss,
    SearchSkipped,
    SearchTriggered,
    TimeRange,
    extract_antecedent,
    is_deictic_reference,
    parse_time_range,
    resolve_deictic,
)
from thera.memory.state import PcStateSnapshot, WindowSnapshot

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _episode(
    transcript: str,
    timestamp: float,
    *,
    tool: Tool = "bash",
    args: dict | None = None,
    results_ok: bool = True,
) -> Episode:
    step = Step(tool=tool, args=args if args is not None else {"command": "echo hi"})
    return Episode(
        timestamp=timestamp,
        transcript=transcript,
        action_sequence=ActionSequence(steps=[step], confidence=0.9),
        results=[
            StepResult(
                step=step,
                exit_code=0 if results_ok else 1,
                stdout="ok" if results_ok else "",
                stderr="" if results_ok else "window gone",
            )
        ],
    )


def _store(tmp_path) -> EpisodeStore:
    return EpisodeStore(path=tmp_path / "memory" / "episodes.db")


def _persisted(tmp_path, episodes: list[Episode]) -> EpisodeStore:
    store = _store(tmp_path)
    for episode in episodes:
        store.append(episode)
    store.flush_live_window()
    return store


def _local_midnight(year: int, month: int, day: int) -> float:
    return datetime(year, month, day).timestamp()


def _wednesday_noon() -> float:
    # 2026-10-21 is a Wednesday; the most recent Thursday is 2026-10-15.
    return datetime(2026, 10, 21, 12, 0).timestamp()


def _thursday_2026_10_15() -> float:
    return _local_midnight(2026, 10, 15) + 9 * 3600.0


def _snapshot(*windows: WindowSnapshot, degraded: str | None = None) -> PcStateSnapshot:
    return PcStateSnapshot(
        windows=tuple(windows), focused=None, degraded_reason=degraded
    )


# ---------------------------------------------------------------------------
# Seam 1 — the tool is in the frozen Tier-1 allowlist
# ---------------------------------------------------------------------------


def test_memory_search_is_tier1_allowlisted():
    assert "memory_search" in TIER1_TOOLS


# ---------------------------------------------------------------------------
# Seam 2 — deterministic time-reference parsing ("Thursday" -> one day)
# ---------------------------------------------------------------------------


class TestTimeReference:
    def test_weekday_resolves_to_the_most_recent_occurrence(self):
        now = _wednesday_noon()
        parsed = parse_time_range("bring up the assignment from Thursday", now)
        assert parsed == TimeRange(
            start=_local_midnight(2026, 10, 15),
            end=_local_midnight(2026, 10, 16),
            label="Thursday",
        )

    def test_today_weekday_resolves_to_today_not_a_week_ago(self):
        now = _wednesday_noon()
        parsed = parse_time_range("what did I do on Wednesday", now)
        assert parsed == TimeRange(
            start=_local_midnight(2026, 10, 21),
            end=_local_midnight(2026, 10, 22),
            label="Wednesday",
        )

    def test_yesterday_is_the_previous_calendar_day(self):
        parsed = parse_time_range("what did I do yesterday", _wednesday_noon())
        assert parsed == TimeRange(
            start=_local_midnight(2026, 10, 20),
            end=_local_midnight(2026, 10, 21),
            label="yesterday",
        )

    def test_explicit_month_day_resolves_in_the_current_year(self):
        parsed = parse_time_range("the assignment from October 16", _wednesday_noon())
        assert parsed == TimeRange(
            start=_local_midnight(2026, 10, 16),
            end=_local_midnight(2026, 10, 17),
            label="October 16",
        )

    def test_no_time_reference_is_none(self):
        assert parse_time_range("open firefox", _wednesday_noon()) is None

    def test_weekday_is_case_insensitive(self):
        parsed = parse_time_range("the thing from tHuRsDaY", _wednesday_noon())
        assert parsed is not None
        assert parsed.start == _local_midnight(2026, 10, 15)

    def test_last_week_is_the_previous_monday_to_sunday(self):
        parsed = parse_time_range("what did I do last week", _wednesday_noon())
        assert parsed == TimeRange(
            start=_local_midnight(2026, 10, 12),
            end=_local_midnight(2026, 10, 19),
            label="last week",
        )


# ---------------------------------------------------------------------------
# Seam 3 — implicit trigger: only when the window/summary cannot satisfy it
# ---------------------------------------------------------------------------


class TestTrigger:
    def test_max_hits_zero_is_constructor_misuse(self, tmp_path):
        with pytest.raises(ValueError):
            MemorySearchService(_store(tmp_path), max_hits=0)

    def test_no_reference_needs_no_search(self, tmp_path):
        service = MemorySearchService(_store(tmp_path))
        decision = service.decide("open firefox", [], None)
        assert isinstance(decision, SearchSkipped)
        assert decision.reference is None

    def test_time_reference_outside_the_live_window_triggers_search(self, tmp_path):
        service = MemorySearchService(_store(tmp_path), now=_wednesday_noon)
        decision = service.decide("the assignment from Thursday", [], None)
        assert isinstance(decision, SearchTriggered)
        assert decision.reference is ReferenceKind.TIME
        assert decision.time_range is not None
        assert decision.time_range.start == _local_midnight(2026, 10, 15)
        assert decision.query == "assignment"

    def test_time_reference_satisfied_by_the_live_window_is_not_searched(self, tmp_path):
        service = MemorySearchService(_store(tmp_path), now=_wednesday_noon)
        live = [_episode("database assignment", _thursday_2026_10_15())]
        decision = service.decide("the assignment from Thursday", live, None)
        assert isinstance(decision, SearchSkipped)
        assert decision.reference is ReferenceKind.TIME

    def test_deictic_reference_with_a_live_antecedent_is_not_searched(self, tmp_path):
        service = MemorySearchService(_store(tmp_path))
        live = [
            _episode(
                "open the docs",
                _wednesday_noon(),
                tool="xdg-open",
                args={"target": "/tmp/docs.txt"},
            )
        ]
        decision = service.decide("undo that", live, None)
        assert isinstance(decision, SearchSkipped)
        assert decision.reference is ReferenceKind.DEICTIC

    def test_deictic_reference_without_a_live_antecedent_triggers_search(self, tmp_path):
        service = MemorySearchService(_store(tmp_path))
        decision = service.decide("undo that", [], None)
        assert isinstance(decision, SearchTriggered)
        assert decision.reference is ReferenceKind.DEICTIC

    def test_episodic_reference_satisfied_by_the_compact_summary_is_not_searched(self, tmp_path):
        service = MemorySearchService(_store(tmp_path))
        decision = service.decide(
            "what did I do with the database assignment",
            [],
            "You worked on the database assignment and opened the docs.",
        )
        assert isinstance(decision, SearchSkipped)
        assert decision.reference is ReferenceKind.EPISODIC

    def test_episodic_reference_not_in_summary_triggers_search(self, tmp_path):
        service = MemorySearchService(_store(tmp_path))
        decision = service.decide("what did I do with the database assignment", [], None)
        assert isinstance(decision, SearchTriggered)
        assert decision.reference is ReferenceKind.EPISODIC

    def test_range_only_query_returns_the_weeks_episodes(self, tmp_path):
        last_week = _episode("planning notes", _local_midnight(2026, 10, 14) + 3600)
        this_week = _episode("planning notes again", _local_midnight(2026, 10, 19) + 3600)
        store = _persisted(tmp_path, [last_week, this_week])
        service = MemorySearchService(store, now=_wednesday_noon)

        outcome = service.recall("what did I do last week", [], None)

        assert isinstance(outcome, SearchHits)
        assert [hit.episode.transcript for hit in outcome.hits] == ["planning notes"]


# ---------------------------------------------------------------------------
# Seam 4 — recall: date-scoped hits, honest ranking, labelled misses
# ---------------------------------------------------------------------------


class TestRecall:
    def test_date_scoped_search_returns_only_that_day(self, tmp_path):
        thursday = _episode("database assignment notes", _thursday_2026_10_15())
        wednesday = _episode("database assignment draft", _local_midnight(2026, 10, 14) + 3600)
        friday = _episode("database assignment review", _local_midnight(2026, 10, 16) + 3600)
        store = _persisted(tmp_path, [wednesday, thursday, friday])
        service = MemorySearchService(store, now=_wednesday_noon)

        outcome = service.recall("bring up the assignment from Thursday", [], None)

        assert isinstance(outcome, SearchHits)
        assert [hit.episode.transcript for hit in outcome.hits] == [
            "database assignment notes"
        ]
        assert outcome.method == "keyword+date-range"

    def test_hits_are_bounded_and_newest_first(self, tmp_path):
        episodes = [
            _episode(f"database assignment {i}", _thursday_2026_10_15() + i)
            for i in range(5)
        ]
        store = _persisted(tmp_path, episodes)
        service = MemorySearchService(store, now=_wednesday_noon, max_hits=2)

        outcome = service.recall("the assignment from Thursday", [], None)

        assert isinstance(outcome, SearchHits)
        assert len(outcome.hits) == 2
        # Equal term frequency -> newest first (4 then 3).
        assert [hit.episode.timestamp for hit in outcome.hits] == [
            episodes[4].timestamp,
            episodes[3].timestamp,
        ]

    def test_ranking_prefers_more_term_mentions(self, tmp_path):
        sparse = _episode(
            "the database assignment", _thursday_2026_10_15() + 10
        )
        dense = _episode(
            "database assignment: the database assignment is due",
            _thursday_2026_10_15(),
        )
        store = _persisted(tmp_path, [sparse, dense])
        service = MemorySearchService(store, now=_wednesday_noon, max_hits=2)

        outcome = service.recall("the database assignment from Thursday", [], None)

        assert isinstance(outcome, SearchHits)
        assert outcome.hits[0].episode.transcript.startswith("database assignment:")
        assert outcome.hits[0].score > outcome.hits[1].score
        assert outcome.hits[0].matched_terms == ("database", "assignment")

    def test_hitless_search_is_a_labelled_miss_not_an_exception(self, tmp_path):
        store = _persisted(
            tmp_path, [_episode("open firefox", _thursday_2026_10_15())]
        )
        service = MemorySearchService(store, now=_wednesday_noon)

        outcome = service.recall("the assignment from Thursday", [], None)

        assert isinstance(outcome, SearchMiss)
        assert outcome.reference is ReferenceKind.TIME
        assert "no episode" in outcome.reason

    def test_search_skipped_when_no_reference(self, tmp_path):
        service = MemorySearchService(_store(tmp_path))
        outcome = service.recall("open firefox", [], None)
        assert isinstance(outcome, RecallSkipped)

    def test_store_failure_degrades_to_a_labelled_miss(self, tmp_path):
        class BrokenStore:
            def search(self, query, limit=5):
                raise OSError("disk unplugged")

            def search_between(self, query, start, end, limit=5):
                raise OSError("disk unplugged")

            def recent(self, limit=20):
                raise OSError("disk unplugged")

        service = MemorySearchService(BrokenStore(), now=_wednesday_noon)
        outcome = service.recall("the assignment from Thursday", [], None)
        assert isinstance(outcome, SearchMiss)
        assert "unavailable" in outcome.reason

    def test_format_for_prompt_is_bounded_and_labels_a_miss(self, tmp_path):
        store = _persisted(
            tmp_path,
            [
                _episode("database assignment notes", _thursday_2026_10_15()),
                _episode("database assignment draft", _thursday_2026_10_15() + 60),
            ],
        )
        service = MemorySearchService(store, now=_wednesday_noon)

        hits_text = service.planning_context("the assignment from Thursday")
        assert hits_text is not None
        assert "memory_search" in hits_text.casefold()
        assert "database assignment notes" in hits_text
        assert "database assignment draft" in hits_text

        miss_text = service.planning_context("the budget spreadsheet from Thursday")
        assert miss_text is not None
        assert "no matching episode" in miss_text.casefold()

        assert service.planning_context("open firefox") is None


# ---------------------------------------------------------------------------
# Seam 5 — deictic resolution + liveness
# ---------------------------------------------------------------------------


class TestDeicticResolution:
    def _window_episode(self, title: str = "Docs — Chrome") -> Episode:
        return _episode(
            "switch to the docs window",
            _wednesday_noon(),
            tool="wmctrl",
            args={"action": "activate", "window": title},
        )

    def test_extracts_a_window_antecedent(self):
        antecedent = extract_antecedent(self._window_episode())
        assert antecedent is not None
        assert antecedent.kind.value == "window"
        assert antecedent.target == "Docs — Chrome"
        assert antecedent.step_index == 0

    def test_most_recent_antecedent_wins(self, tmp_path):
        older = self._window_episode("Old window")
        newer = _episode(
            "open the file",
            _wednesday_noon() + 10,
            tool="xdg-open",
            args={"target": "/tmp/notes.txt"},
        )
        store = _persisted(tmp_path, [older, newer])
        snapshot = _snapshot(WindowSnapshot("0x1", "Old window"))
        outcome = resolve_deictic(
            "undo that", store, lambda: snapshot, path_exists=lambda _p: True
        )
        assert isinstance(outcome, DeicticResolved)
        assert outcome.antecedent.episode.transcript == "open the file"

    def test_live_window_antecedent_is_tried_before_persisted_history(self, tmp_path):
        persisted = self._window_episode("Persisted window")
        store = _persisted(tmp_path, [persisted])
        live = [
            _episode(
                "open the live file",
                _wednesday_noon() + 100,
                tool="xdg-open",
                args={"target": "/tmp/live.txt"},
            )
        ]
        outcome = resolve_deictic(
            "undo that",
            store,
            lambda: _snapshot(),
            live_window=live,
            path_exists=lambda _p: True,
        )
        assert isinstance(outcome, DeicticResolved)
        assert outcome.antecedent.episode.transcript == "open the live file"

    def test_liveness_verified_for_a_still_open_window(self, tmp_path):
        store = _persisted(tmp_path, [self._window_episode()])
        snapshot = _snapshot(WindowSnapshot("0x1", "Docs — Chrome"))
        outcome = resolve_deictic("undo that", store, lambda: snapshot)
        assert isinstance(outcome, DeicticResolved)
        assert outcome.liveness is LivenessStatus.VERIFIED

    def test_window_title_match_is_case_insensitive(self, tmp_path):
        store = _persisted(tmp_path, [self._window_episode()])
        snapshot = _snapshot(WindowSnapshot("0x1", "docs — chrome"))
        outcome = resolve_deictic("undo that", store, lambda: snapshot)
        assert isinstance(outcome, DeicticResolved)
        assert outcome.liveness is LivenessStatus.VERIFIED

    def test_window_id_match_works_when_titles_differ(self, tmp_path):
        episode = _episode(
            "activate the window",
            _wednesday_noon(),
            tool="xdotool",
            args={"action": "windowactivate", "window": "0x00a"},
        )
        store = _persisted(tmp_path, [episode])
        snapshot = _snapshot(WindowSnapshot("0xa", "A completely different title"))
        outcome = resolve_deictic("undo that", store, lambda: snapshot)
        assert isinstance(outcome, DeicticResolved)

    def test_gone_window_fails_liveness_with_one_honest_sentence(self, tmp_path):
        store = _persisted(tmp_path, [self._window_episode()])
        snapshot = _snapshot(WindowSnapshot("0x1", "Something else"))
        outcome = resolve_deictic("undo that", store, lambda: snapshot)

        assert isinstance(outcome, DeicticLivenessFailed)
        assert outcome.reason is LivenessFailureReason.WINDOW_GONE
        sentence = outcome.sentence
        assert sentence.endswith(".")
        assert sentence.count(". ") == 0
        assert "Docs — Chrome" in sentence
        assert "no longer open" in sentence

    def test_missing_snapshot_degrades_to_one_honest_sentence(self, tmp_path):
        store = _persisted(tmp_path, [self._window_episode()])
        outcome = resolve_deictic("undo that", store, lambda: None)
        assert isinstance(outcome, DeicticLivenessFailed)
        assert outcome.reason is LivenessFailureReason.SNAPSHOT_UNAVAILABLE
        assert outcome.sentence.count(". ") == 0
        assert "can't check" in outcome.sentence

    def test_snapshot_provider_raising_never_escapes(self, tmp_path):
        store = _persisted(tmp_path, [self._window_episode()])

        def boom():
            raise RuntimeError("wmctrl died")

        outcome = resolve_deictic("undo that", store, boom)
        assert isinstance(outcome, DeicticLivenessFailed)
        assert outcome.reason is LivenessFailureReason.SNAPSHOT_UNAVAILABLE

    def test_degraded_snapshot_cannot_verify_liveness(self, tmp_path):
        store = _persisted(tmp_path, [self._window_episode()])
        snapshot = _snapshot(degraded="wmctrl unavailable")
        outcome = resolve_deictic("undo that", store, lambda: snapshot)
        assert isinstance(outcome, DeicticLivenessFailed)
        assert outcome.reason is LivenessFailureReason.SNAPSHOT_UNAVAILABLE

    def test_gone_path_fails_liveness(self, tmp_path):
        store = _persisted(
            tmp_path,
            [
                _episode(
                    "open the notes",
                    _wednesday_noon(),
                    tool="xdg-open",
                    args={"target": "/tmp/notes.txt"},
                )
            ],
        )
        outcome = resolve_deictic(
            "undo that", store, lambda: _snapshot(), path_exists=lambda _p: False
        )
        assert isinstance(outcome, DeicticLivenessFailed)
        assert outcome.reason is LivenessFailureReason.PATH_GONE
        assert outcome.sentence.count(". ") == 0

    def test_existing_path_resolves(self, tmp_path):
        store = _persisted(
            tmp_path,
            [
                _episode(
                    "open the notes",
                    _wednesday_noon(),
                    tool="xdg-open",
                    args={"target": "/tmp/notes.txt"},
                )
            ],
        )
        outcome = resolve_deictic(
            "undo that", store, lambda: _snapshot(), path_exists=lambda _p: True
        )
        assert isinstance(outcome, DeicticResolved)

    def test_url_target_is_not_applicable_not_reported_dead(self, tmp_path):
        store = _persisted(
            tmp_path,
            [
                _episode(
                    "open the docs site",
                    _wednesday_noon(),
                    tool="xdg-open",
                    args={"target": "https://example.test/docs"},
                )
            ],
        )
        outcome = resolve_deictic("undo that", store, lambda: _snapshot())
        assert isinstance(outcome, DeicticResolved)
        assert outcome.liveness is LivenessStatus.NOT_APPLICABLE

    def test_no_antecedent_is_labelled_not_raised(self, tmp_path):
        store = _persisted(
            tmp_path, [_episode("hello there", _wednesday_noon())]
        )
        outcome = resolve_deictic("undo that", store, lambda: _snapshot())
        assert isinstance(outcome, DeicticNoAntecedent)

    def test_service_exposes_the_injected_snapshot_seam(self, tmp_path):
        store = _persisted(
            tmp_path,
            [
                _episode(
                    "activate the browser",
                    _wednesday_noon(),
                    tool="wmctrl",
                    args={"action": "activate", "window": "Browser"},
                )
            ],
        )
        service = MemorySearchService(
            store, snapshot=lambda: _snapshot(WindowSnapshot("0x1", "Browser"))
        )
        outcome = service.resolve_deictic("undo that")
        assert isinstance(outcome, DeicticResolved)

    def test_deictic_terms_prefer_a_matching_antecedent(self, tmp_path):
        newer = _episode(
            "open notes",
            _wednesday_noon() + 100,
            tool="xdg-open",
            args={"target": "/tmp/notes.txt"},
        )
        older = _episode(
            "activate the browser",
            _wednesday_noon(),
            tool="wmctrl",
            args={"action": "activate", "window": "Browser"},
        )
        store = _persisted(tmp_path, [older, newer])
        snapshot = _snapshot(WindowSnapshot("0x1", "Browser"))
        outcome = resolve_deictic(
            "undo the browser window", store, lambda: snapshot
        )
        assert isinstance(outcome, DeicticResolved)
        assert outcome.antecedent.episode.transcript == "activate the browser"

    def test_deictic_file_phrase_matches_a_path_antecedent(self, tmp_path):
        older = _episode(
            "activate the browser",
            _wednesday_noon(),
            tool="wmctrl",
            args={"action": "activate", "window": "Browser"},
        )
        newer = _episode(
            "open notes",
            _wednesday_noon() + 100,
            tool="xdg-open",
            args={"target": "/tmp/notes.txt"},
        )
        store = _persisted(tmp_path, [older, newer])
        outcome = resolve_deictic(
            "undo the file I opened",
            store,
            lambda: _snapshot(WindowSnapshot("0x1", "Browser")),
            path_exists=lambda _p: True,
        )
        assert isinstance(outcome, DeicticResolved)
        assert outcome.antecedent.episode.transcript == "open notes"

    def test_is_deictic_reference_recognises_the_documented_phrases(self):
        for phrase in ("undo that", "close it", "the one you just opened", "the last thing"):
            assert is_deictic_reference(phrase), phrase
        assert not is_deictic_reference("open firefox")


# ---------------------------------------------------------------------------
# Seam 6 — exhaustiveness (B3): every outcome is handled, new variants fail
# ---------------------------------------------------------------------------


def _recall_label(outcome) -> str:
    from typing import assert_never

    match outcome:
        case SearchHits():
            return "hits"
        case SearchMiss():
            return "miss"
        case RecallSkipped():
            return "skipped"
        case _:  # pragma: no cover - unreachable while the union is exhaustive
            assert_never(outcome)


def _deictic_label(outcome) -> str:
    from typing import assert_never

    match outcome:
        case DeicticResolved():
            return "resolved"
        case DeicticLivenessFailed():
            return "liveness-failed"
        case DeicticNoAntecedent():
            return "no-antecedent"
        case _:  # pragma: no cover
            assert_never(outcome)


def test_outcome_unions_are_exhaustively_handled():
    hits = SearchHits(
        query="q",
        hits=(EpisodeHit(_episode("x", 1.0), 1.0, ("x",)),),
        method="keyword",
        reference=ReferenceKind.TIME,
        time_range=None,
    )
    miss = SearchMiss("q", "no episode", ReferenceKind.TIME, None)
    skipped = RecallSkipped("no reference", None)
    assert [
        _recall_label(o) for o in (hits, miss, skipped)
    ] == ["hits", "miss", "skipped"]

    resolved = DeicticResolved(
        antecedent=extract_antecedent(_episode("x", 1.0, tool="wmctrl", args={"action": "activate", "window": "w"})),
        liveness=LivenessStatus.NOT_APPLICABLE,
    )
    failed = DeicticLivenessFailed(
        antecedent=resolved.antecedent,
        reason=LivenessFailureReason.SNAPSHOT_UNAVAILABLE,
        sentence="I can't check that right now.",
    )
    none = DeicticNoAntecedent("nothing to undo")
    assert [
        _deictic_label(o) for o in (resolved, failed, none)
    ] == ["resolved", "liveness-failed", "no-antecedent"]


# ---------------------------------------------------------------------------
# Seam 7 — planner wiring: retrieved hits land in the Tier-1 user message
# ---------------------------------------------------------------------------


def _planner_with_memory(store, now, http_client):
    from thera.planning.tier1 import Tier1Planner

    service = MemorySearchService(store, now=now)
    return Tier1Planner(
        api_key="test-key",
        base_url="https://api.example.test/v1",
        model="nano-test",
        http_client=http_client,
        memory=service,
    )


class _FakeResponse:
    status_code = 200

    def json(self):
        return {
            "choices": [
                {
                    "message": {
                        "content": '{"steps": [{"tool": "xdg-open", '
                        '"args": {"target": "/tmp/a"}}], "confidence": 0.9}'
                    }
                }
            ]
        }


class _RecordingClient:
    def __init__(self):
        self.calls: list[dict] = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return _FakeResponse()


def test_planner_injects_retrieved_episode_into_the_user_message(tmp_path):
    store = _persisted(
        tmp_path,
        [_episode("database assignment notes", _thursday_2026_10_15())],
    )
    client = _RecordingClient()
    planner = _planner_with_memory(store, _wednesday_noon, client)

    planner.plan("bring up the assignment from Thursday")

    user_message = client.calls[0]["json"]["messages"][1]["content"]
    assert "database assignment notes" in user_message
    assert "memory_search" in user_message.casefold()


def test_planner_injects_an_honest_miss_note_too(tmp_path):
    store = _persisted(
        tmp_path, [_episode("open firefox", _thursday_2026_10_15())]
    )
    client = _RecordingClient()
    planner = _planner_with_memory(store, _wednesday_noon, client)

    planner.plan("the budget spreadsheet from Thursday")

    user_message = client.calls[0]["json"]["messages"][1]["content"]
    assert "no matching episode" in user_message.casefold()


def test_planner_without_memory_is_unchanged(tmp_path):
    from thera.planning.tier1 import Tier1Planner

    client = _RecordingClient()
    planner = Tier1Planner(
        api_key="test-key",
        base_url="https://api.example.test/v1",
        model="nano-test",
        http_client=client,
    )
    planner.plan("open firefox")
    user_message = client.calls[0]["json"]["messages"][1]["content"]
    assert "memory_search" not in user_message.casefold()
