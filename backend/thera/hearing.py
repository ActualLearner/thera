"""What a spoken sentence means while Thera is busy or waiting for a yes.

Listening starts with a key press, so whatever is heard is meant for Thera. A few fixed
phrases then decide quicker and more predictably than a model would (ADR-0011).
"""

import re
from dataclasses import dataclass
from typing import Literal

Meaning = Literal["stop", "allow", "refuse", "replace", "later", "goal"]

_STOP = {
    "stop",
    "stop it",
    "stop that",
    "cancel",
    "cancel that",
    "cancel it",
    "abort",
    "never mind",
    "nevermind",
    "leave it",
    "forget it",
    "forget that",
    "quit it",
}
_YES = {
    "yes",
    "yeah",
    "yep",
    "ok",
    "okay",
    "sure",
    "allow",
    "allow it",
    "go ahead",
    "do it",
    "yes do it",
}
_NO = {"no", "nope", "don't", "do not", "don't do it", "no don't", "no thanks"}
_POLITE = re.compile(r"^(hey |ok |okay )?thera |^please | please$| thera$")
_REPLACE_START = re.compile(r"^(actually|instead|no|wait|sorry)\b[ ,]+(?=\S+ \S)", re.IGNORECASE)
_REPLACE_END = re.compile(r",? instead[.!]*$", re.IGNORECASE)
_LATER = re.compile(
    r"^(and )?(then|after that|afterwards|next(?=,)|when you're done|when you are done"
    r"|once you're done|when that's done|after this)\b[ ,]+"
)


@dataclass(frozen=True)
class Heard:
    meaning: Meaning
    #: The goal without the words that only say when to do it.
    goal: str = ""


def interpret(text: str, *, busy: bool, asking: bool) -> Heard:
    """Decide what a sentence is for. Without a clear sign it is a goal of its own."""
    plain = re.sub(r"[.!?…]+$", "", " ".join(text.casefold().replace("’", "'").split()))
    plain = _POLITE.sub("", plain.replace(",", "")).strip()
    if asking:
        if plain in _YES:
            return Heard("allow")
        if plain in _NO | _STOP:
            return Heard("refuse")
    if busy and plain in _STOP:
        return Heard("stop")
    goal = text.strip()
    if not busy:
        return Heard("goal", goal)
    if match := _LATER.search(goal.casefold().replace("’", "'")):
        return Heard("later", _capital(goal[match.end() :]))
    if _REPLACE_START.search(goal) or _REPLACE_END.search(goal):
        rest = _REPLACE_END.sub("", _REPLACE_START.sub("", goal))
        return Heard("replace", _capital(rest))
    return Heard("later", goal)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]
