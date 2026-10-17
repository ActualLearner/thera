"""latency_smoke.py's dispatch must respect the pipeline confidence gate.

The smoke script bypasses Pipeline, so without a gate it would execute the
low-confidence guesses the application path refuses. These tests run the
script's main() hermetically with a fake planner and fake controller. The
script is imported from scripts/ via sys.path — it is not a package module.
"""

from __future__ import annotations

import os
import sys
import pathlib

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts")
)

import latency_smoke  # noqa: E402

from thera.contracts import ActionSequence, Step, StepResult  # noqa: E402


class FakePlanner:
    """Stands in for Tier1Planner without touching the network."""

    model = "fake/model"
    base_url = "fake://base"

    def __init__(self, sequence: ActionSequence):
        self._sequence = sequence

    def plan(self, transcript: str) -> ActionSequence:
        return self._sequence


class FakeController:
    def __init__(self):
        self.seen: list[Step] = []

    def execute(self, step: Step) -> StepResult:
        self.seen.append(step)
        return StepResult(step=step, exit_code=0)


def _run(
    monkeypatch, capsys, sequence: ActionSequence
) -> tuple[FakeController, str]:
    """Run latency_smoke.main() with the API key faked and fakes injected."""

    # The module reads NEBIUS_API_KEY at call time — fake it instead of the
    # real credential.
    monkeypatch.setenv("NEBIUS_API_KEY", "fake-key")
    controller = FakeController()
    monkeypatch.setattr(latency_smoke, "Tier1Planner", lambda: FakePlanner(sequence))
    monkeypatch.setattr(latency_smoke, "LinuxController", lambda: controller)
    exit_code = latency_smoke.main(["open youtube"])
    return controller, capsys.readouterr().out + (f"exit={exit_code}")


def test_below_threshold_confidence_is_not_dispatched(monkeypatch, capsys):
    """The gate mirrors Pipeline: low-confidence guesses never reach the OS."""
    sequence = ActionSequence(
        steps=[Step("xdg-open", {"target": "https://x"})], confidence=0.42
    )

    controller, out = _run(monkeypatch, capsys, sequence)

    assert controller.seen == []
    assert "not dispatching" in out
    assert "0.42" in out


def test_above_threshold_confidence_is_dispatched(monkeypatch, capsys):
    sequence = ActionSequence(
        steps=[Step("xdg-open", {"target": "https://x"})], confidence=0.90
    )

    controller, _ = _run(monkeypatch, capsys, sequence)

    assert controller.seen == [Step("xdg-open", {"target": "https://x"})]
