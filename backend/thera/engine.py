"""The engine: takes goals one at a time from the first word to the last step.

    goal → plan → policy → (ask) → moves → (one more try) → history

Everything runs on one asyncio loop, and a goal is one task. Stop cancels that task, which
interrupts whatever it is waiting for: the model, a yes, a command, a window.
"""

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from typing import Protocol

from thera.desktop.model import Snapshot, Window
from thera.errors import StepFailed, StepRefused, TheraError
from thera.hearing import interpret
from thera.history import HistoryStore
from thera.moves import Move
from thera.plan import INPUT_ACTIONS, WINDOW_ACTIONS, Plan, Step
from thera.planner import Attempt
from thera.policy import Situation, admit, question
from thera.protocol import Notice, Question, Queue, QueuedGoal, StepView, Turn

log = logging.getLogger(__name__)

MAX_QUEUED = 10
MAX_GOAL = 2000


class PlansGoals(Protocol):
    async def plan(
        self,
        goal: str,
        snapshot: Snapshot,
        earlier: Sequence[Turn] = (),
        attempt: Attempt | None = None,
    ) -> Plan: ...


class CarriesOut(Protocol):
    @property
    def window(self) -> Window | None: ...
    async def do(self, move: Move, *, then_uses_window: bool = False) -> str: ...


class LooksAndActs(Protocol):
    async def snapshot(self) -> Snapshot: ...
    def begin(self, snapshot: Snapshot) -> CarriesOut: ...


class Engine:
    def __init__(
        self,
        *,
        planner: PlansGoals,
        desktop: LooksAndActs,
        history: HistoryStore,
        emit: Callable[[Turn | Queue | Notice], None],
    ) -> None:
        self.planner = planner
        self.desktop = desktop
        self.history = history
        self._emit = emit
        self._queue: deque[QueuedGoal] = deque()
        self._waiting = False
        self._turn: Turn | None = None
        self._task: asyncio.Task[None] | None = None
        self._allowed: asyncio.Future[bool] | None = None

    # -- what the user can do ---------------------------------------------------------------

    @property
    def current(self) -> Turn | None:
        return self._turn

    @property
    def queue(self) -> Queue:
        return Queue(list(self._queue), self._waiting)

    def submit(self, goal: str, *, spoken_at: float | None = None) -> None:
        """Start a goal, or queue it while another one runs.

        `spoken_at` is the moment the speaker stopped, for a goal that was spoken.
        """
        goal = goal.strip()
        if not goal:
            return
        if len(goal) > MAX_GOAL:
            self._emit(Notice(f"A goal can have up to {MAX_GOAL} characters."))
        elif self._turn is None:
            self._waiting = False
            self._start(goal, spoken_at)
        elif len(self._queue) >= MAX_QUEUED:
            self._emit(Notice(f"The queue is full ({MAX_QUEUED} goals)."))
        else:
            self._queue.append(QueuedGoal(_new_id(), goal, spoken_at is not None))
            self._emit(self.queue)

    def hear(self, text: str, spoken_at: float) -> None:
        """Act on a spoken sentence: a goal, an answer, or a change of mind."""
        turn = self._turn
        heard = interpret(
            text, busy=turn is not None, asking=turn is not None and turn.state == "asking"
        )
        match heard.meaning:
            case "stop":
                self.stop()
            case "allow" | "refuse" if turn is not None:
                self.answer(turn.id, heard.meaning == "allow")
            case "replace":
                self._queue.appendleft(QueuedGoal(_new_id(), heard.goal, spoken=True))
                self.run_next()
            case _:
                self.submit(heard.goal, spoken_at=spoken_at)

    def stop(self) -> None:
        """Stop the running goal and hold the queue."""
        if self._task is not None:
            self._waiting = bool(self._queue)
            self._task.cancel()

    def run_next(self) -> None:
        """Go on with the first queued goal, stopping the running one."""
        if not self._queue:
            return
        self._waiting = False
        if self._task is not None:
            self._task.cancel()  # the queue goes on when the task ends
        else:
            self._start_next()

    def answer(self, turn: str, allow: bool) -> None:
        """Answer the question the running goal is waiting on."""
        if self._turn is None or self._turn.id != turn or self._allowed is None:
            return  # an old question: the goal has moved on
        if not self._allowed.done():
            self._allowed.set_result(allow)

    def unqueue(self, identifier: str) -> None:
        self._queue = deque(goal for goal in self._queue if goal.id != identifier)
        self._waiting = self._waiting and bool(self._queue)
        self._emit(self.queue)

    async def close(self) -> None:
        """Stop for good."""
        self._queue.clear()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    # -- one goal ---------------------------------------------------------------------------

    def _start(self, goal: str, spoken_at: float | None = None) -> None:
        self._turn = Turn(_new_id(), goal, time.time(), spoken=spoken_at is not None)
        began = time.monotonic() if spoken_at is None else spoken_at
        self._task = asyncio.create_task(self._run(self._turn, began))

    def _start_next(self) -> None:
        queued = self._queue.popleft()
        self._start(queued.goal, time.monotonic() if queued.spoken else None)
        self._emit(self.queue)

    async def _run(self, turn: Turn, began: float) -> None:
        self.show(turn)
        try:
            await _Goal(self, turn, began).reach()
            turn.state = "done"
        except asyncio.CancelledError:
            turn.state = "stopped"
        except TheraError as failure:
            turn.state, turn.error = "failed", str(failure)
        except Exception:
            log.exception("a goal failed in an unexpected way")
            turn.state = "failed"
            turn.error = "Something went wrong inside Thera. The log has the details."
        turn.questions = []
        turn.took_ms = _since(began)
        for step in turn.steps:
            if step.state in {"pending", "running"}:
                step.state = "skipped"
        try:
            self.history.add(turn)
        except Exception:
            log.exception("a goal could not be saved")
            self._emit(Notice("This goal could not be saved to the history."))
        self._turn = self._task = None
        self.show(turn)
        if self._queue and not self._waiting:
            self._start_next()
        else:
            self._emit(self.queue)

    async def ask(self, turn: Turn, questions: list[Question]) -> bool:
        """Show the questions and wait for one answer to all of them."""
        turn.state, turn.questions = "asking", questions
        self._allowed = asyncio.get_running_loop().create_future()
        self.show(turn)
        try:
            return await self._allowed
        finally:
            self._allowed = None
            turn.state, turn.questions = "running", []

    def show(self, turn: Turn) -> None:
        self._emit(turn)


class _Refused(TheraError):
    """The user said no."""


class _Goal:
    """Reaches one goal with a plan, or with a second one when the first gets stuck."""

    def __init__(self, engine: Engine, turn: Turn, began: float) -> None:
        self._engine = engine
        self._turn = turn
        self._began = began
        self._asked_s = 0.0
        #: What has happened so far, across both plans.
        self._situation: Situation | None = None

    async def reach(self) -> None:
        turn, engine = self._turn, self._engine
        earlier = engine.history.recall(turn.goal)
        attempt = None
        while True:
            snapshot = await engine.desktop.snapshot()
            plan = await engine.planner.plan(turn.goal, snapshot, earlier, attempt)
            turn.reply = plan.reply.strip()
            views = [StepView(_draft_label(step)) for step in plan.steps]
            turn.steps = [step for step in turn.steps if step.state in {"done", "failed"}] + views
            try:
                await self._carry_out(plan, views, snapshot)
                return
            except StepFailed as failure:
                if attempt is not None:
                    raise
                states = [
                    (f"{s.action} {s.target}", v.state)
                    for s, v in zip(plan.steps, views, strict=True)
                ]
                attempt = Attempt(
                    done=tuple(step for step, state in states if state == "done"),
                    failed=next((step for step, state in states if state == "failed"), "the plan"),
                    reason=str(failure),
                )
                turn.state = "retrying"
                engine.show(turn)

    async def _carry_out(self, plan: Plan, views: list[StepView], snapshot: Snapshot) -> None:
        # The whole plan has to pass before any of it happens.
        moves: list[Move] = []
        for step, view in zip(plan.steps, views, strict=True):
            try:
                moves.append(admit(step, snapshot))
            except (StepFailed, StepRefused) as failure:
                view.state, view.detail = "failed", str(failure)
                raise
            view.label = moves[-1].label
        goal = self._turn.goal
        agreed: set[Question] = set()
        situation = foreseen = Situation.at_start(snapshot, self._situation)
        for move in moves:
            if reason := question(move, goal, foreseen):
                agreed.add(Question(move.label, reason))
            foreseen = foreseen.after(move)
        if agreed:
            ordered = sorted(agreed, key=lambda q: [m.label for m in moves].index(q.label))
            await self._need_yes(ordered)

        hands = self._engine.desktop.begin(snapshot)
        for index, (move, view) in enumerate(zip(moves, views, strict=True)):
            # Ask again when the desktop turned out different from what was foreseen, such as
            # a terminal in front where a browser was expected.
            situation = situation.in_front(hands.window)
            reason = question(move, goal, situation)
            if reason and Question(move.label, reason) not in agreed:
                await self._need_yes([Question(move.label, reason)])
            await self._do(hands, move, view, _needs_window(plan.steps[index + 1 :]))
            self._situation = situation = situation.after(move)

    async def _do(self, hands: CarriesOut, move: Move, view: StepView, wait: bool) -> None:
        turn = self._turn
        turn.state = "running"
        view.state = "running"
        if turn.first_action_ms is None:
            turn.first_action_ms = _since(self._began) - round(self._asked_s * 1000)
        self._engine.show(turn)
        try:
            view.detail = await hands.do(move, then_uses_window=wait)
        except StepFailed as failure:
            view.state, view.detail = "failed", failure.output or str(failure)
            raise
        view.state = "done"
        self._engine.show(turn)

    async def _need_yes(self, questions: list[Question]) -> None:
        started = time.monotonic()
        allowed = await self._engine.ask(self._turn, questions)
        self._asked_s += time.monotonic() - started
        if not allowed:
            raise _Refused("You said no, so nothing more was done.")


def _draft_label(step: Step) -> str:
    """What to call a step until the policy has turned it into a move."""
    return f"{step.action.replace('_', ' ').capitalize()}: {step.target}"


def _needs_window(steps: Sequence[Step]) -> bool:
    return any(step.action in INPUT_ACTIONS | WINDOW_ACTIONS for step in steps)


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _since(began: float) -> int:
    return round((time.monotonic() - began) * 1000)
