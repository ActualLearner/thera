"""What Thera keeps on disk: settings, keys, history and the login entry."""

import json
import stat
from pathlib import Path

import pytest

from thera.errors import TheraError
from thera.history import HistoryStore
from thera.login import LoginEntry
from thera.protocol import StepView, Turn
from thera.settings import KeyStore, Settings, SettingsStore, thera_home

KEY = "gsk_made_up_key_for_tests"


def turn(number: int, goal: str, **more: object) -> Turn:
    return Turn(f"t{number}", goal, 1_700_000_000.0 + number, state="done", **more)  # type: ignore[arg-type]


@pytest.fixture
def history(tmp_path: Path) -> HistoryStore:
    return HistoryStore(tmp_path / "history.db")


def goals(turns: list[Turn]) -> list[str]:
    return [turn.goal for turn in turns]


def test_history_survives_a_restart(tmp_path: Path) -> None:
    first = HistoryStore(tmp_path / "history.db")
    first.add(turn(1, "open my notes", steps=[StepView("Open Notes", "done")]))
    first.close()
    again = HistoryStore(tmp_path / "history.db")
    assert again.search()[0].steps == [StepView("Open Notes", "done")]
    assert stat.S_IMODE((tmp_path / "history.db").stat().st_mode) == 0o600


def test_search_looks_at_goals_replies_and_steps(history: HistoryStore) -> None:
    history.add(turn(1, "play music", reply="Playing jazz."))
    history.add(turn(2, "tidy up", steps=[StepView("Close Firefox", "done")]))
    history.add(turn(3, "how full is my disk"))
    assert goals(history.search()) == ["how full is my disk", "tidy up", "play music"]
    assert goals(history.search("JAZ")) == ["play music"]
    assert goals(history.search("close fire")) == ["tidy up"]
    assert history.search("jazz firefox") == []


@pytest.mark.parametrize("query", ['"', "' OR 1=1 --", "NEAR(", "*", "a AND", "goal:x", "ሰላም"])
def test_search_takes_any_text(history: HistoryStore, query: str) -> None:
    history.add(turn(1, "play music"))
    assert history.search(query) == []


def test_turns_can_be_forgotten(history: HistoryStore, tmp_path: Path) -> None:
    for number in range(3):
        history.add(turn(number, f"secret{number}"))
    history.delete("t1")
    assert goals(history.search("secret")) == ["secret2", "secret0"]
    history.clear()
    assert history.total() == 0
    history.close()
    assert b"secret" not in (tmp_path / "history.db").read_bytes()


def test_recall_brings_recent_and_related_goals(history: HistoryStore) -> None:
    history.add(turn(0, "open the budget sheet"))
    for number in range(1, 10):
        history.add(turn(number, f"play song {number}"))
    recalled = history.recall("open the budget again", recent=2)
    assert goals(recalled) == ["open the budget sheet", "play song 8", "play song 9"]


def test_settings_are_saved_and_checked(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.change("theme", "dark")
    store.change("planner_model", "  some/model ")
    for name, value in (
        ("theme", "pink"),
        ("voice", "yes"),
        ("nonsense", 1),
        ("planner_url", "ftp://x"),
        ("shortcut", "Ctrl+C"),
    ):
        with pytest.raises(ValueError, match=r"."):
            store.change(name, value)
    again = SettingsStore(tmp_path / "settings.json").current
    assert (again.theme, again.planner_model) == ("dark", "some/model")
    assert store.change("planner_model", " ").planner_model == Settings().planner_model


@pytest.mark.parametrize("content", ["", "{", "[]", "null"])
def test_a_broken_settings_file_is_set_aside(tmp_path: Path, content: str) -> None:
    (tmp_path / "settings.json").write_text(content)
    assert SettingsStore(tmp_path / "settings.json").current == Settings()
    assert (tmp_path / "settings.broken").read_text() == content


def test_one_bad_value_does_not_spoil_the_others(tmp_path: Path) -> None:
    old = {"theme": "dark", "voice": "loud", "verbosity": 3}
    (tmp_path / "settings.json").write_text(json.dumps(old))
    settings = SettingsStore(tmp_path / "settings.json").current
    assert (settings.theme, settings.voice) == ("dark", True)


def test_keys_are_private_and_the_environment_wins(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    store = KeyStore(path, {})
    store.set("planner", f" {KEY}\n")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert (store.get("planner"), store.source("planner")) == (KEY, "file")
    assert store.source("speech") == "none"
    exported = KeyStore(path, {"GROQ_API_KEY": "exported"})
    assert (exported.get("planner"), exported.source("planner")) == ("exported", "environment")
    with pytest.raises(ValueError, match="no spaces"):
        store.set("speech", "two words")
    store.set("planner", "")
    assert KEY not in path.read_text()


def test_a_planner_key_belongs_to_the_server_it_was_entered_for(tmp_path: Path) -> None:
    path, groq = tmp_path / "keys.json", "https://api.groq.com/openai/v1"
    chosen = [groq]
    store = KeyStore(path, {}, lambda: chosen[0])
    exported = KeyStore(path, {"GROQ_API_KEY": "exported"}, lambda: chosen[0])
    store.set("planner", KEY)
    for other in ("https://elsewhere.example/v1", "http://api.groq.com/openai/v1"):
        chosen[0] = other
        assert (store.get("planner"), store.source("planner")) == ("", "none")
        assert (exported.get("planner"), exported.source("planner")) == ("", "none")
    chosen[0] = groq
    assert KeyStore(path, {}, lambda: groq).get("planner") == KEY


def test_the_speech_key_from_before_1_0_still_counts(tmp_path: Path) -> None:
    (tmp_path / "keys.json").write_text('{"stt": "old"}')
    assert KeyStore(tmp_path / "keys.json", {}).get("speech") == "old"


def test_the_folder_can_be_moved(tmp_path: Path) -> None:
    assert thera_home({"THERA_HOME": str(tmp_path)}) == tmp_path


def test_starting_at_login(tmp_path: Path) -> None:
    config = {"XDG_CONFIG_HOME": str(tmp_path)}
    entry = LoginEntry({**config, "THERA_LAUNCHER": '/opt/my "apps"/100%/Thera.AppImage'})
    assert not entry.is_on
    entry.set(True)
    text = (tmp_path / "autostart/sh.thera.desktop").read_text()
    assert 'Exec="/opt/my \\"apps\\"/100%%/Thera.AppImage" --hidden\n' in text
    assert LoginEntry(config).is_on
    entry.set(False)
    entry.set(False)
    assert not LoginEntry(config).is_on
    with pytest.raises(TheraError):
        LoginEntry(config).set(True)
