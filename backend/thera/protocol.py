"""The messages between the window and the backend: one JSON object per line.

`Command` is everything the window can ask for, on stdin. The structs below it are what the
backend sends back, on stdout. A turn is always sent whole, so the window only ever replaces
what it has and cannot drift from the truth.
"""

from typing import Any, Literal

import msgspec

from thera.settings import KeySource, Provider, Settings

TurnState = Literal["planning", "asking", "running", "retrying", "done", "failed", "stopped"]
StepState = Literal["pending", "running", "done", "failed", "skipped"]
KeyState = Literal["untested", "testing", "working", "failing"]
MicState = Literal["off", "listening", "transcribing"]
Link = Literal["groq_keys", "deepgram_keys"]

ENDED: frozenset[TurnState] = frozenset({"done", "failed", "stopped"})


# -- from the window ------------------------------------------------------------------------


class Hello(msgspec.Struct, tag="hello"):
    """A window opened: send it everything."""


class Submit(msgspec.Struct, tag="submit"):
    goal: str


class Stop(msgspec.Struct, tag="stop"):
    """Stop the running goal. Queued goals wait until the user goes on."""


class RunNext(msgspec.Struct, tag="run_next"):
    """Stop the running goal, if any, and start the first queued one."""


class Answer(msgspec.Struct, tag="answer"):
    turn: str
    allow: bool


class Unqueue(msgspec.Struct, tag="unqueue"):
    id: str


class Listen(msgspec.Struct, tag="listen"):
    """Start listening, or finish at once when already listening."""


class CancelListening(msgspec.Struct, tag="cancel_listening"):
    pass


class ChangeSetting(msgspec.Struct, tag="change_setting"):
    name: str
    value: Any


class SetKey(msgspec.Struct, tag="set_key"):
    """Store a key and test it. An empty key removes the stored one."""

    provider: Provider
    key: str


class TestKey(msgspec.Struct, tag="test_key"):
    provider: Provider


class StartOnLogin(msgspec.Struct, tag="start_on_login"):
    on: bool


class SearchHistory(msgspec.Struct, tag="search_history"):
    query: str = ""


class DeleteTurn(msgspec.Struct, tag="delete_turn"):
    id: str


class ClearHistory(msgspec.Struct, tag="clear_history"):
    pass


class OpenLink(msgspec.Struct, tag="open_link"):
    """Open one of Thera's own links in the browser."""

    link: Link


Command = (
    Hello
    | Submit
    | Stop
    | RunNext
    | Answer
    | Unqueue
    | Listen
    | CancelListening
    | ChangeSetting
    | SetKey
    | TestKey
    | StartOnLogin
    | SearchHistory
    | DeleteTurn
    | ClearHistory
    | OpenLink
)


# -- to the window --------------------------------------------------------------------------


class StepView(msgspec.Struct):
    label: str
    state: StepState = "pending"
    #: What a command printed, or why the step failed.
    detail: str = ""


class Question(msgspec.Struct, frozen=True):
    """One thing in the plan that needs a yes, and why."""

    label: str
    reason: str


class Turn(msgspec.Struct, tag="turn"):
    """One goal from start to end, and all there is to show for it."""

    id: str
    goal: str
    started_at: float
    spoken: bool = False
    state: TurnState = "planning"
    reply: str = ""
    error: str = ""
    steps: list[StepView] = []
    questions: list[Question] = []
    #: From the goal to the first action, without the time spent waiting for a yes.
    first_action_ms: int | None = None
    took_ms: int | None = None


class QueuedGoal(msgspec.Struct, frozen=True):
    id: str
    goal: str
    spoken: bool = False


class Queue(msgspec.Struct, tag="queue"):
    goals: list[QueuedGoal]
    #: The user pressed Stop, so queued goals wait for a new goal or for "run next".
    waiting: bool


class Microphone(msgspec.Struct, tag="microphone"):
    state: MicState
    #: Loudness from 0 to 1 while listening.
    level: float = 0.0
    #: Why nothing was heard, when that is the outcome.
    problem: str = ""


class ProviderStatus(msgspec.Struct, frozen=True):
    source: KeySource
    #: The last four characters of the key.
    hint: str
    state: KeyState
    detail: str = ""


class Status(msgspec.Struct, tag="status"):
    """Settings, keys and what this machine allows."""

    settings: Settings
    providers: dict[Provider, ProviderStatus]
    models: list[str]
    starts_on_login: bool
    #: Why windows and keys are out of reach, or "".
    no_control: str
    #: Why the microphone cannot be used, or "".
    no_voice: str
    folder: str
    version: str


class History(msgspec.Struct, tag="history"):
    """The answer to a search, newest first."""

    query: str
    turns: list[Turn]
    total: int


class Notice(msgspec.Struct, tag="notice"):
    """Something the user asked for could not be done."""

    text: str


Event = Turn | Queue | Microphone | Status | History | Notice
