import pytest

from thera.hearing import Heard, interpret


@pytest.mark.parametrize(
    "text", ["Stop.", "stop it", "Thera, cancel that", "Never mind.", "Cancel please"]
)
def test_stop_phrases_stop_a_running_goal(text: str) -> None:
    assert interpret(text, busy=True, asking=False).meaning == "stop"


@pytest.mark.parametrize("text", ["Stop the music", "cancel my meeting", "stop listening to jazz"])
def test_a_goal_that_starts_like_stop_is_a_goal(text: str) -> None:
    assert interpret(text, busy=True, asking=False).meaning == "later"


@pytest.mark.parametrize(
    ("text", "meaning"),
    [
        ("Yes.", "allow"),
        ("Go ahead!", "allow"),
        ("ok", "allow"),
        ("No.", "refuse"),
        ("Don’t do it", "refuse"),
        ("stop", "refuse"),
        ("yes but not that file", "later"),
        ("I said no", "later"),
    ],
)
def test_only_a_plain_yes_is_a_yes(text: str, meaning: str) -> None:
    assert interpret(text, busy=True, asking=True).meaning == meaning


@pytest.mark.parametrize(
    ("text", "heard"),
    [
        ("Actually, open Firefox", Heard("replace", "Open Firefox")),
        ("No, play some jazz", Heard("replace", "Play some jazz")),
        ("Open Firefox instead.", Heard("replace", "Open Firefox")),
        ("After that, close my notes.", Heard("later", "Close my notes.")),
        ("and then open YouTube", Heard("later", "Open YouTube")),
        ("Open my notes", Heard("later", "Open my notes")),
        ("Next song", Heard("later", "Next song")),
        ("Next, open YouTube", Heard("later", "Open YouTube")),
    ],
)
def test_sentences_said_while_busy(text: str, heard: Heard) -> None:
    assert interpret(text, busy=True, asking=False) == heard


def test_everything_is_a_goal_while_idle() -> None:
    for text in ("Stop.", "yes", "Actually, open Firefox"):
        assert interpret(text, busy=False, asking=False) == Heard("goal", text)
