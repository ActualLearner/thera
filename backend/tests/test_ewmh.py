"""EWMH / wmctrl rung: window lookup by title + frame-button geometry.

No X display and no `wmctrl` binary needed — the subprocess runner is
injectable (see `thera.grounding.ewmh`).
"""

from __future__ import annotations

import pytest

from thera.grounding.ewmh import (
    FrameGeometry,
    WmctrlClient,
    WmctrlError,
    frame_button_point,
    is_plausible_frame,
    is_plausible_point,
    is_plausible_window_geometry,
    parse_frame_extents,
    parse_wmctrl_list,
)


# --------------------------------------------------------------------------
# Fixtures: canned `wmctrl -lG` output (id, desktop, x, y, w, h, machine, title)
# --------------------------------------------------------------------------

WMCTRL_LIST = """\
0x01600007  0 0     0    1920 1080 hostname Desktop
0x03a0000a  0 300   200  800  600  hostname Thera — Documentation — Chromium
0x03a0000b  0 100   100  800  600  hostname Terminal
"""


def test_parse_wmctrl_list_reads_id_and_geometry():
    windows = parse_wmctrl_list(WMCTRL_LIST)
    assert len(windows) == 3
    chromium = windows[1]
    assert chromium.window_id == "0x03a0000a"
    assert (chromium.x, chromium.y, chromium.width, chromium.height) == (300, 200, 800, 600)
    assert chromium.title == "Thera — Documentation — Chromium"


def test_parse_wmctrl_list_tolerates_blank_lines():
    assert parse_wmctrl_list("\n\n" + WMCTRL_LIST + "\n") == parse_wmctrl_list(WMCTRL_LIST)


def test_parse_wmctrl_list_rejects_zero_size_window():
    # Review H2: a zero-size window cannot be grounded, so it is skipped.
    listing = (
        "0x01  0 0 0 0 0 h Ghost\n"
        "0x02  0 10 10 100 100 h Real\n"
    )
    windows = parse_wmctrl_list(listing)
    assert [w.window_id for w in windows] == ["0x02"]


def test_parse_wmctrl_list_rejects_negative_sizes():
    listing = (
        "0x01  0 0 0 -800 -600 h Bad\n"
        "0x02  0 10 10 100 100 h Real\n"
    )
    assert [w.window_id for w in parse_wmctrl_list(listing)] == ["0x02"]


def test_parse_wmctrl_list_rejects_absurd_origin():
    # -100511 is the verified garbage-origin case from review H2.
    listing = (
        "0x01  0 -100511 -100511 800 600 h Garbage\n"
        "0x02  0 10 10 100 100 h Real\n"
    )
    assert [w.window_id for w in parse_wmctrl_list(listing)] == ["0x02"]


def test_parse_wmctrl_list_accepts_plausible_negative_origin():
    # A monitor to the left/above puts a real window at a negative origin
    # within the X11 16-bit coordinate range.
    listing = "0x01  0 -1920 -120 800 600 h LeftMonitor\n"
    windows = parse_wmctrl_list(listing)
    assert len(windows) == 1
    assert (windows[0].x, windows[0].y) == (-1920, -120)


def test_parse_wmctrl_list_skips_all_garbage_lines():
    assert parse_wmctrl_list("this is not wmctrl output at all\n") == []


def test_find_window_matches_title_substring_case_insensitively():
    client = WmctrlClient(runner=lambda argv: WMCTRL_LIST)
    win = client.find_window("chromium")
    assert win is not None
    assert win.window_id == "0x03a0000a"


def test_find_window_returns_none_when_absent():
    client = WmctrlClient(runner=lambda argv: WMCTRL_LIST)
    assert client.find_window("Photoshop") is None


def test_find_window_prefers_latest_when_multiple_match():
    listing = (
        "0x01  0 0 0 100 100 h Terminal - old\n"
        "0x02  0 0 0 100 100 h Terminal - new\n"
    )
    client = WmctrlClient(runner=lambda argv: listing)
    win = client.find_window("Terminal")
    assert win is not None and win.window_id == "0x02"


# --------------------------------------------------------------------------
# Frame extents -> frame-button coordinates
# --------------------------------------------------------------------------


def test_parse_frame_extents():
    # _NET_FRAME_EXTENTS: left, right, top, bottom
    extents = parse_frame_extents("1, 1, 28, 1")
    assert extents == FrameGeometry(left=1, right=1, top=28, bottom=1)


def test_parse_frame_extents_empty_is_zero():
    extents = parse_frame_extents("")
    assert extents == FrameGeometry(left=0, right=0, top=0, bottom=0)


def test_parse_frame_extents_rejects_negative():
    # Review H2: a negative extent is corrupt; collapse to a zero frame.
    assert parse_frame_extents("_NET_FRAME_EXTENTS(CARDINAL) = -1, 1, 28, 1") == FrameGeometry()


def test_parse_frame_extents_rejects_huge():
    assert parse_frame_extents(
        "_NET_FRAME_EXTENTS(CARDINAL) = 1, 1, 999999, 1"
    ) == FrameGeometry()



def test_frame_button_point_close_is_top_right():
    # Client geometry at (0, 0) sized 800x600, 1px borders, 28px titlebar.
    window = parse_wmctrl_list(
        "0x0a  0 0 0 800 600 h Firefox\n"
    )[0]
    extents = FrameGeometry(left=1, right=1, top=28, bottom=1)
    x, y = frame_button_point(window, extents, "close", button_size=16, titlebar_button_gap=4)
    # Right edge of the frame is client_x + width + right_extent = 801.
    # Button centre sits button_size/2 + gap inside that edge.
    assert x == 801 - 4 - 16 // 2
    # Vertical centre of the titlebar: client_y - top/2 = -14.
    assert y == -14


def test_frame_button_point_minimize_is_left_of_close():
    window = parse_wmctrl_list("0x0a  0 0 0 800 600 h Firefox\n")[0]
    extents = FrameGeometry(left=1, right=1, top=28, bottom=1)
    close = frame_button_point(window, extents, "close")
    maximize = frame_button_point(window, extents, "maximize")
    minimize = frame_button_point(window, extents, "minimize")
    assert minimize[0] < maximize[0] < close[0]
    assert minimize[1] == maximize[1] == close[1]


def test_frame_button_point_rejects_unknown_button():
    window = parse_wmctrl_list("0x0a  0 0 0 800 600 h Firefox\n")[0]
    extents = FrameGeometry(left=1, right=1, top=28, bottom=1)
    with pytest.raises(ValueError):
        frame_button_point(window, extents, "burger")


# --------------------------------------------------------------------------
# Shared plausibility helpers (used by the parsers *and* the resolver's
# injected-client guard — review F3)
# --------------------------------------------------------------------------


def test_is_plausible_window_geometry_bounds():
    assert is_plausible_window_geometry(-1920, -120, 800, 600)  # left-of-primary
    assert not is_plausible_window_geometry(100000, 0, 800, 600)  # origin too big
    assert not is_plausible_window_geometry(0, -40000, 800, 600)  # origin too small
    assert not is_plausible_window_geometry(0, 0, 0, 600)  # zero width
    assert not is_plausible_window_geometry(0, 0, 800, -600)  # negative height


def test_is_plausible_frame_rejects_negative_and_huge():
    assert is_plausible_frame(FrameGeometry(1, 1, 28, 1))
    assert not is_plausible_frame(FrameGeometry(-1, 1, 28, 1))
    assert not is_plausible_frame(FrameGeometry(1, 1, 99999, 1))


def test_is_plausible_point_accepts_negative_multi_monitor_and_rejects_extremes():
    assert is_plausible_point(-1131, -134)
    assert not is_plausible_point(100789, 0)
    assert not is_plausible_point(0, -40000)



def test_wmctrl_client_missing_binary_raises_actionable_error():
    def boom(argv):
        raise FileNotFoundError("wmctrl")

    client = WmctrlClient(runner=boom)
    with pytest.raises(WmctrlError) as excinfo:
        client.find_window("Chromium")
    assert "wmctrl" in str(excinfo.value)


def test_wmctrl_client_reads_frame_extents_via_xprop():
    calls: list[list[str]] = []

    def runner(argv):
        calls.append(argv)
        if argv[0] == "wmctrl":
            return WMCTRL_LIST
        # xprop -id <id> _NET_FRAME_EXTENTS
        assert argv[0] == "xprop"
        return "_NET_FRAME_EXTENTS(CARDINAL) = 1, 1, 28, 1\n"

    client = WmctrlClient(runner=runner)
    window = client.find_window("Chromium")
    assert window is not None
    extents = client.frame_extents(window)
    assert extents.top == 28
    assert [c[0] for c in calls] == ["wmctrl", "xprop"]
