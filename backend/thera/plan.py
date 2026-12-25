"""The plan a model returns for one goal: a short reply and an ordered list of steps.

Everything a step can do is in `Action`. There is no action that runs arbitrary code; what
each one may touch is decided in `policy.py`, never by the model.
"""

from typing import Literal, get_args

import msgspec

Action = Literal[
    "open_app",
    "open_url",
    "open_path",
    "focus_window",
    "close_window",
    "minimize_window",
    "maximize_window",
    "place_window_left",
    "place_window_right",
    "type_text",
    "press_keys",
    "run_command",
]

ACTIONS: tuple[Action, ...] = get_args(Action)
WINDOW_ACTIONS: frozenset[Action] = frozenset(a for a in ACTIONS if a.endswith("_window")) | {
    "place_window_left",
    "place_window_right",
}
INPUT_ACTIONS: frozenset[Action] = frozenset({"type_text", "press_keys"})

#: The window that the latest step opened or focused, as a target for a window action.
LATEST = "latest"

MAX_STEPS = 12


class Step(msgspec.Struct, frozen=True):
    """One action and the single thing it acts on: an app name, URL, window ref, text…"""

    action: Action
    target: str


class Plan(msgspec.Struct, frozen=True):
    """What the planner decided. No steps means the reply is the whole answer."""

    reply: str
    steps: list[Step]


#: The same shape as a strict JSON Schema, for providers that can enforce one.
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": list(ACTIONS)},
                    "target": {"type": "string"},
                },
                "required": ["action", "target"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["reply", "steps"],
    "additionalProperties": False,
}
