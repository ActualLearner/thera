"""classifier_probe.py: the ticket-23 --provider leg selection, hermetically.

The script is imported from scripts/ via sys.path — it is not a package
module. No test touches the network: the provider clients are injected
through the module's names, exactly the seam ``latency_smoke``'s tests use.
"""

from __future__ import annotations

import pathlib
import sys
import time

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts")
)

import classifier_probe  # type: ignore[import-not-found]  # scripts/ is not a package module

from tests.composition_fakes import FakeHttpClient, groq_verdict_reply  # noqa: E402


def _clear_keys(monkeypatch) -> None:
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def test_auto_selection_prefers_typesafe_when_both_keys_exist(monkeypatch) -> None:
    _clear_keys(monkeypatch)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setenv("GROQ_API_KEY", "k")
    assert classifier_probe._select_provider(None) == "typesafe"


def test_auto_selection_falls_through_to_groq(monkeypatch) -> None:
    _clear_keys(monkeypatch)
    assert classifier_probe._select_provider(None) is None
    monkeypatch.setenv("GROQ_API_KEY", "k")
    assert classifier_probe._select_provider(None) == "groq"


def test_explicit_provider_wins_over_auto(monkeypatch) -> None:
    _clear_keys(monkeypatch)
    assert classifier_probe._select_provider("groq") == "groq"
    assert classifier_probe._select_provider("typesafe") == "typesafe"


def test_explicit_groq_leg_without_key_reports_instead_of_measuring(
    monkeypatch, capsys
) -> None:
    """A requested leg with no key never prints a (100% degraded) run as if
    it had measured anything — it names the missing key and exits 2."""
    _clear_keys(monkeypatch)
    exit_code = classifier_probe.main(["hello", "--provider", "groq"])
    assert exit_code == 2
    assert "GROQ_API_KEY is not set" in capsys.readouterr().out


def test_groq_leg_probes_the_real_client_hermetically(monkeypatch, capsys) -> None:
    """With the Groq leg seeded, main() drives the REAL GroqClassifierClient
    against the injected transport — one POST per call, honest summary."""
    _clear_keys(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "fake-groq-key")
    http = FakeHttpClient(*[groq_verdict_reply("steer", True) for _ in range(3)])

    class SeededClient(classifier_probe.GroqClassifierClient):
        def __init__(self) -> None:  # test-forced transport, real parse path
            super().__init__(http_client=http, clock=time.perf_counter)

    monkeypatch.setattr(classifier_probe, "GroqClassifierClient", SeededClient)
    exit_code = classifier_probe.main(["stop", "--provider", "groq", "--calls", "3"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "provider: groq" in out
    assert "uncalibrated" in out  # the leg's honesty note is on the record
    assert "p50" in out
    assert len(http.calls) == 3  # exactly the calls the probe claims it made
