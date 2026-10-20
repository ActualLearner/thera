"""pc_state_snapshot — the live machine-state query used for liveness.

``wmctrl -lp`` output is parsed behind an injected runner: no test spawns a
process or needs a display. Missing/broken wmctrl is a labelled degraded
snapshot (A3), never an exception.
"""

from __future__ import annotations

import pytest

from thera.memory.state import (
    PcStateSnapshot,
    WindowSnapshot,
    parse_wmctrl_lp,
    pc_state_snapshot,
)


def test_parses_wmctrl_lp_lines_with_titles_containing_spaces():
    text = (
        "0x01200007  0 1234  hostname Docs — Chrome\n"
        "0x03a0000b -1 5678 hostname  Terminal\n"
    )
    assert parse_wmctrl_lp(text) == [
        WindowSnapshot("0x01200007", "Docs — Chrome", pid=1234),
        WindowSnapshot("0x03a0000b", "Terminal", pid=5678),
    ]


def test_unknown_pid_is_none_not_a_dropped_window():
    # wmctrl prints a negative PID for windows without _NET_WM_PID; that is a
    # live window, not corrupt data, so the row must survive as pid=None.
    windows = parse_wmctrl_lp("0x0000000c 0 -1 host Untitled window\n")
    assert windows == [WindowSnapshot("0x0000000c", "Untitled window", pid=None)]


def test_skips_malformed_or_corrupt_lines_without_guessing():
    text = (
        "0x00000001 0 100 host Good\n"
        "not a window line\n"
        "0xZZZZ 0 100 host Broken\n"
        "\n"
        "0x00000002 0 200 host Also Good\n"
    )
    assert [w.window_id for w in parse_wmctrl_lp(text)] == [
        "0x00000001",
        "0x00000002",
    ]


def test_empty_output_is_an_empty_snapshot_not_an_error():
    assert parse_wmctrl_lp("") == []
    assert parse_wmctrl_lp("   \n\n") == []


def test_snapshot_uses_the_injected_runner():
    seen: list[list[str]] = []

    def runner(argv):
        seen.append(argv)
        return "0x1 0 42 host Thera\n"

    snapshot = pc_state_snapshot(runner=runner)
    assert isinstance(snapshot, PcStateSnapshot)
    assert seen == [["wmctrl", "-lp"]]
    assert snapshot.windows == (WindowSnapshot("0x1", "Thera", pid=42),)
    assert snapshot.focused is None
    assert snapshot.degraded_reason is None


@pytest.mark.parametrize("failure", [OSError("no wmctrl"), RuntimeError("boom")])
def test_missing_or_failing_wmctrl_degrades_and_claims_nothing(failure):
    def runner(_argv):
        raise failure

    snapshot = pc_state_snapshot(runner=runner)
    assert snapshot.windows == ()
    assert snapshot.focused is None
    assert snapshot.degraded_reason is not None
    assert "wmctrl" in snapshot.degraded_reason
