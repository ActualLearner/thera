"""The engine through its public calls, with a prepared planner and a pretend desktop."""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from tests.world import (
    FIREFOX_WINDOW,
    NOTES_WINDOW,
    TERMINAL_WINDOW,
    FakeDesktop,
    FakePlanner,
    plan,
)
from thera.engine import MAX_QUEUED, Engine
from thera.errors import ProviderError
from thera.history import HistoryStore
from thera.protocol import ENDED, Notice, Queue, Turn, TurnState


class Bench:
    """An engine with everything it says recorded."""

    def __init__(self, folder: Path) -> None:
        self.planner = FakePlanner()
        self.desktop = FakeDesktop(NOTES_WINDOW)
        self.history = HistoryStore(folder / "history.db")
        self.events: list[Turn | Queue | Notice] = []
        self.states: list[TurnState] = []
        self.engine = Engine(
            planner=self.planner, desktop=self.desktop, history=self.history, emit=self._note
        )

    def _note(self, event: Turn | Queue | Notice) -> None:
        self.events.append(event)
        if isinstance(event, Turn) and self.states[-1:] != [event.state]:
            self.states.append(event.state)

    @property
    def turn(self) -> Turn:
        return next(event for event in reversed(self.events) if isinstance(event, Turn))

    @property
    def done(self) -> list[str]:
        return [move.label for move in self.desktop.done]

    async def until(self, condition: Callable[[], bool]) -> None:
        async with asyncio.timeout(2):
            while not condition():  # noqa: ASYNC110 - the engine shows its state only in events
                await asyncio.sleep(0)

    async def until_state(self, *states: TurnState) -> Turn:
        await self.until(lambda: bool(self.states) and self.turn.state in states)
        return self.turn

    async def ended(self) -> Turn:
        await self.until(lambda: self.engine.current is None)
        return self.turn


@pytest.fixture
async def bench(tmp_path: Path) -> AsyncIterator[Bench]:
    bench = Bench(tmp_path)
    yield bench
    await bench.engine.close()
    bench.history.close()


async def test_a_goal_is_planned_carried_out_and_saved(bench: Bench) -> None:
    bench.planner.plans = [plan(("open_app", "Notes"), ("type_text", "milk"), reply="Adding it.")]
    bench.engine.submit("  add milk to my notes ")
    turn = await bench.ended()
    assert bench.states == ["planning", "running", "done"]
    assert bench.done == ["Open Notes", "Type “milk”"]
    assert (turn.goal, turn.reply) == ("add milk to my notes", "Adding it.")
    assert [step.state for step in turn.steps] == ["done", "done"]
    assert turn.took_ms is not None
    assert turn.first_action_ms is not None
    assert [saved.goal for saved in bench.history.search()] == ["add milk to my notes"]


async def test_a_plan_without_steps_is_an_answer(bench: Bench) -> None:
    bench.planner.plans = [plan(reply="Which notes do you mean?")]
    bench.engine.submit("open the notes")
    turn = await bench.ended()
    assert (turn.state, turn.steps, turn.first_action_ms) == ("done", [], None)


async def test_nothing_happens_before_a_yes(bench: Bench) -> None:
    bench.planner.plans = [plan(("open_app", "Konsole"), ("type_text", "ls\n"))]
    bench.engine.submit("list my files in the terminal")
    turn = await bench.until_state("asking")
    assert [question.label for question in turn.questions] == ["Type “ls”, then press Enter"]
    assert bench.done == []
    bench.engine.answer(turn.id, True)
    await bench.ended()
    assert bench.done == ["Open Konsole", "Type “ls”, then press Enter"]
    assert bench.states == ["planning", "asking", "running", "done"]


async def test_a_no_ends_the_goal_without_a_second_plan(bench: Bench) -> None:
    bench.planner.plans = [plan(("press_keys", "delete"))]
    bench.engine.submit("tidy up")
    turn = await bench.until_state("asking")
    bench.engine.answer(turn.id, False)
    turn = await bench.ended()
    assert (turn.state, bench.done) == ("failed", [])
    assert [step.state for step in turn.steps] == ["skipped"]


async def test_an_answer_to_an_old_question_is_ignored(bench: Bench) -> None:
    bench.planner.plans = [plan(("press_keys", "delete"))]
    bench.engine.submit("tidy up")
    await bench.until_state("asking")
    bench.engine.answer("some-other-turn", True)
    await asyncio.sleep(0.01)
    assert bench.turn.state == "asking"


async def test_a_surprise_on_the_desktop_is_asked_about_again(bench: Bench) -> None:
    """The app that opened turned out to be a terminal, so the text could run there."""
    bench.desktop.opens = TERMINAL_WINDOW
    bench.planner.plans = [plan(("open_app", "Notes"), ("type_text", "milk"))]
    bench.engine.submit("add milk to my notes")
    turn = await bench.until_state("asking")
    assert bench.done == ["Open Notes"]
    assert turn.questions[0].reason == "Text in a terminal can run as a command."


async def test_a_refused_step_stops_the_plan_before_it_starts(bench: Bench) -> None:
    bench.planner.plans = [plan(("open_app", "Notes"), ("run_command", "rm -rf ~"))]
    bench.engine.submit("clean my home folder")
    turn = await bench.ended()
    assert (turn.state, bench.done) == ("failed", [])
    assert "read-only commands" in turn.error
    assert len(bench.planner.goals) == 1


async def test_a_failed_step_gets_one_new_plan_for_the_rest(bench: Bench) -> None:
    bench.desktop.failing = {"Open Firefox": "Firefox could not be opened."}
    bench.planner.plans = [
        plan(("open_app", "Notes"), ("open_app", "Firefox")),
        plan(("open_url", "https://example.org")),
    ]
    bench.engine.submit("open my notes and example.org")
    turn = await bench.ended()
    assert "retrying" in bench.states
    assert bench.done == ["Open Notes", "Open example.org"]
    assert [step.state for step in turn.steps] == ["done", "failed", "done"]
    attempt = bench.planner.attempts[1]
    assert attempt is not None
    assert (attempt.done, attempt.failed) == (("open_app Notes",), "open_app Firefox")


async def test_a_second_failure_is_final(bench: Bench) -> None:
    bench.planner.plans = [plan(("open_app", "Photoshop")), plan(("open_app", "Gimp"))]
    bench.engine.submit("edit a photo")
    turn = await bench.ended()
    assert (turn.state, turn.error) == ("failed", "No app called “Gimp” is installed.")


async def test_a_provider_problem_is_shown_in_its_own_words(bench: Bench) -> None:
    bench.planner.plans = [ProviderError("limited", "Groq's limit is reached.")]
    bench.engine.submit("open my notes")
    turn = await bench.ended()
    assert (turn.state, turn.error) == ("failed", "Groq's limit is reached.")


async def test_an_unexpected_error_ends_only_this_goal(bench: Bench) -> None:
    bench.planner.plans = [RuntimeError("secret detail"), plan(reply="Hello.")]
    bench.engine.submit("first")
    bench.engine.submit("second")
    await bench.until_state("failed")
    await bench.until(lambda: bench.turn.goal == "second" and bench.turn.state in ENDED)
    first = bench.history.search("first")[0]
    assert first.state == "failed"
    assert "secret" not in first.error


async def test_goals_wait_their_turn(bench: Bench) -> None:
    bench.planner.plans = [plan(("press_keys", "delete")), plan(reply="Two."), plan(reply="Three.")]
    for goal in ("one", "two", "three"):
        bench.engine.submit(goal)
    assert [queued.goal for queued in bench.engine.queue.goals] == ["two", "three"]
    bench.engine.unqueue(bench.engine.queue.goals[0].id)
    turn = await bench.until_state("asking")
    bench.engine.answer(turn.id, True)
    await bench.ended()
    assert bench.planner.goals == ["one", "three"]


async def test_the_queue_has_an_end(bench: Bench) -> None:
    bench.planner.plans = [plan(("press_keys", "delete"))]
    for number in range(MAX_QUEUED + 2):
        bench.engine.submit(f"goal {number}")
    assert len(bench.engine.queue.goals) == MAX_QUEUED
    assert isinstance(bench.events[-1], Notice)


async def test_stop_ends_the_goal_and_holds_the_queue(bench: Bench) -> None:
    bench.planner.plans = [plan(("press_keys", "delete")), plan(reply="Two.")]
    bench.engine.submit("one")
    bench.engine.submit("two")
    await bench.until_state("asking")
    bench.engine.stop()
    turn = await bench.ended()
    assert turn.state == "stopped"
    assert bench.engine.queue.waiting
    bench.engine.run_next()
    turn = await bench.until_state("done")
    assert turn.goal == "two"
    assert not bench.engine.queue.waiting


async def test_run_next_drops_the_running_goal(bench: Bench) -> None:
    bench.planner.plans = [plan(("press_keys", "delete")), plan(reply="Two.")]
    bench.engine.submit("one")
    bench.engine.submit("two")
    await bench.until_state("asking")
    bench.engine.run_next()
    await bench.until(lambda: bench.turn.goal == "two" and bench.turn.state == "done")
    assert bench.history.search("one")[0].state == "stopped"


async def test_stop_and_run_next_do_nothing_when_idle(bench: Bench) -> None:
    bench.engine.stop()
    bench.engine.run_next()
    bench.engine.submit("   ")
    assert bench.engine.current is None


async def test_spoken_answers_and_changes_of_mind(bench: Bench) -> None:
    bench.planner.plans = [
        plan(("press_keys", "delete")),
        plan(("press_keys", "delete")),
        plan(reply="Opened."),
    ]
    bench.engine.hear("Delete that file.", 0.0)
    turn = await bench.until_state("asking")
    assert turn.spoken
    bench.engine.hear("Yes.", 0.0)
    await bench.ended()
    assert bench.done == ["Press Delete"]
    bench.engine.hear("Delete it again", 0.0)
    await bench.until_state("asking")
    bench.engine.hear("Actually, open my notes instead.", 0.0)
    await bench.until(lambda: bench.turn.state == "done")
    assert bench.planner.goals[-1] == "Open my notes"


async def test_a_second_plan_answers_for_what_the_first_one_did(bench: Bench) -> None:
    bench.desktop.failing = {"Open Firefox": "Firefox could not be opened."}
    bench.planner.plans = [
        plan(("press_keys", "ctrl+l"), ("open_app", "Firefox")),
        plan(("type_text", "javascript:alert(1)")),
    ]
    bench.engine.submit("send it")
    turn = await bench.until_state("asking")
    assert [question.label for question in turn.questions] == ["Type “javascript:alert(1)”"]


async def test_the_planner_hears_about_earlier_goals(bench: Bench) -> None:
    bench.desktop.shown = FakeDesktop(NOTES_WINDOW, FIREFOX_WINDOW).shown
    bench.planner.plans = [plan(("focus_window", "w2")), plan(reply="Fine.")]
    bench.engine.submit("show me the offers")
    await bench.ended()
    bench.engine.submit("go back")
    await bench.ended()
    assert [turn.goal for turn in bench.planner.earlier[1]] == ["show me the offers"]
