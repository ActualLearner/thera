"""Failures the user can read. The message is shown as is, so it says what to do next."""

from typing import Literal

ProviderProblem = Literal[
    "missing_key", "rejected", "limited", "model_gone", "unreachable", "bad_answer"
]


class TheraError(Exception):
    """A failure with a message written for the user."""


class StepFailed(TheraError):
    """A step did not do what it says. The planner may try the rest another way.

    The message goes to the planner. `output` is what a program printed: only the user sees it.
    """

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output


class StepRefused(TheraError):
    """The policy forbids a step. Never retried: the next plan would only dress it up."""


class ProviderError(TheraError):
    """A hosted service could not do its part."""

    def __init__(self, problem: ProviderProblem, message: str, retry_s: float = 60.0) -> None:
        super().__init__(message)
        self.problem = problem
        #: When a limit is reached, how long until it is worth asking again.
        self.retry_s = retry_s
