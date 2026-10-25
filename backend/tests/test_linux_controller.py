"""LinuxController: every primitive, hermetically.

The subprocess runner and the grounding resolver are injected, so no window is
ever opened, no key is typed, no shell runs and no X display is needed. One
test exercises the real subprocess path against a binary that cannot exist, to
prove the 127 mapping without side effects.
"""

from __future__ import annotations

import subprocess

import pytest

from thera.contracts import ActionSequence, GroundingMethod, GroundingResult, Step
from thera.execution.executor import Executor
from thera.execution.linux import EXIT_DRIVER_ERROR, LinuxController
from thera.execution.policy import CommandPolicy

# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeRunner:
    """Stands in for subprocess.run."""

    def __init__(self, result: Completed | Exception) -> None:
        self.result = result
        self.calls: list[tuple[list[str], float]] = []
        self.envs: list[dict[str, str] | None] = []

    def __call__(
        self, argv: list[str], timeout: float, env: dict[str, str] | None = None
    ) -> Completed:
        self.calls.append((argv, timeout))
        self.envs.append(env)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeResolver:
    """Stands in for the GroundingResolver protocol."""

    def __init__(self, result: GroundingResult | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str | None]] = []

    def resolve(self, target: str, window_hint: str | None = None) -> GroundingResult:
        self.calls.append((target, window_hint))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


# --------------------------------------------------------------------------
# xdg-open happy path
# --------------------------------------------------------------------------


def test_xdg_open_invokes_xdg_open_with_target():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdg-open", {"target": "https://youtube.com"}))

    assert runner.calls == [(["xdg-open", "https://youtube.com"], controller.timeout)]
    assert result.exit_code == 0
    assert result.ok


def test_xdg_open_passes_timeout_to_runner():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner, timeout=2.5)

    controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    assert runner.calls[0][1] == 2.5


def test_xdg_open_rejects_undocumented_url_alias():
    """The wire shape is {"target": ...} only (tier1.py system prompt).

    The undocumented "url" alias was removed per code review: two files
    disagreed about the wire shape of the same tool. A url-only step must
    fail explicitly rather than be silently accepted.
    """
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdg-open", {"url": "https://example.com"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "bad_args"
    assert "'target'" in result.stderr
    assert runner.calls == []  # nothing was executed


# --------------------------------------------------------------------------
# Failure mapping
# --------------------------------------------------------------------------


def test_other_os_errors_map_to_driver_error():
    """PermissionError & friends become failed StepResults, not escapes."""
    runner = FakeRunner(PermissionError("permission denied"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "os_error"
    assert "permission denied" in result.stderr
    assert not result.ok


def test_missing_binary_maps_to_exit_code_127():
    runner = FakeRunner(FileNotFoundError("xdg-open"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    assert result.exit_code == 127
    assert result.stderr
    assert not result.ok


def test_timeout_maps_to_nonzero_and_mentions_timeout():
    runner = FakeRunner(subprocess.TimeoutExpired(cmd=["xdg-open"], timeout=5))
    controller = LinuxController(runner=runner, timeout=5)

    result = controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    assert result.exit_code != 0
    assert "timeout" in result.stderr.lower() or "timed out" in result.stderr.lower()
    assert not result.ok


def test_nonzero_exit_is_preserved():
    runner = FakeRunner(Completed(returncode=4, stderr="no handler"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdg-open", {"target": "mailto:x@y.z"}))

    assert result.exit_code == 4
    assert result.stderr == "no handler"


def test_missing_target_is_driver_error_not_a_crash():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdg-open", {}))

    assert result.exit_code != 0
    assert runner.calls == []
    assert not result.ok


def test_unsupported_tool_is_reported_not_raised():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    # `screenshot` is a real Tier-2-only tool, but LinuxController deliberately
    # does not implement it: it must be reported, never silently mishandled.
    result = controller.execute(Step("screenshot", {}))

    assert result.exit_code != 0
    assert result.reason == "unsupported_tool"
    assert runner.calls == []


def test_real_subprocess_path_maps_missing_binary_to_127():
    """Uses the true subprocess runner against a binary that cannot exist."""
    controller = LinuxController(xdg_open_binary="thera-definitely-not-a-real-binary")

    result = controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    assert result.exit_code == 127


# --------------------------------------------------------------------------
# xdotool: a fixed, deny-by-default action set
# --------------------------------------------------------------------------


def test_xdotool_key_builds_key_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "ctrl+s"}))

    assert runner.calls == [(["xdotool", "key", "ctrl+s"], controller.timeout)]
    assert result.ok


@pytest.mark.parametrize("key", ["ctrl++", "++", "+s", "ctrl+"])
def test_xdotool_key_rejects_an_empty_plus_segment(key):
    """L-3: `"ctrl++"` is not an honourable xdotool key spec — the '+' with an
    empty segment would be swallowed by the native sink's split-on-'+', turning
    e.g. 'ctrl' + '+' into just 'ctrl' and typing a modifier alone. The
    controller declines it before any process or native call."""

    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "key", "key": key}))

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_xdotool_type_builds_type_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("xdotool", {"action": "type", "text": "hello world"}))

    assert runner.calls[0][0] == ["xdotool", "type", "hello world"]


def test_xdotool_mousemove_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("xdotool", {"action": "mousemove", "x": 10, "y": 20}))

    assert runner.calls[0][0] == ["xdotool", "mousemove", "10", "20"]


def test_xdotool_click_defaults_to_button_one():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("xdotool", {"action": "click"}))

    assert runner.calls[0][0] == ["xdotool", "click", "1"]


def test_xdotool_click_accepts_explicit_button():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("xdotool", {"action": "click", "button": 3}))

    assert runner.calls[0][0] == ["xdotool", "click", "3"]


def test_xdotool_windowactivate_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(
        Step("xdotool", {"action": "windowactivate", "window": "0x03a0000a"})
    )

    assert runner.calls[0][0] == ["xdotool", "windowactivate", "0x03a0000a"]


def test_xdotool_unknown_action_is_bad_args_and_runs_nothing():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "exec", "command": "rm -rf /"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "bad_args"
    assert runner.calls == []


def test_xdotool_rejects_non_integer_coordinates():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(
        Step("xdotool", {"action": "mousemove", "x": "10", "y": 20})
    )

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_xdotool_rejects_out_of_range_click_button():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "click", "button": 10}))

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_xdotool_missing_binary_is_reported_as_tool_missing():
    runner = FakeRunner(FileNotFoundError("xdotool"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "Return"}))

    assert result.exit_code == 127
    assert result.reason == "tool_missing"
    assert not result.ok


def test_xdotool_timeout_is_reported():
    runner = FakeRunner(subprocess.TimeoutExpired(cmd=["xdotool"], timeout=5))
    controller = LinuxController(runner=runner, timeout=5)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "Return"}))

    assert result.exit_code == 124
    assert result.reason == "timeout"
    assert not result.ok


def test_xdotool_nonzero_exit_is_preserved():
    runner = FakeRunner(Completed(returncode=1, stderr="cannot find window"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "Return"}))

    assert result.exit_code == 1
    assert result.stderr == "cannot find window"
    assert not result.ok


def test_xdotool_option_like_text_is_rejected_not_parsed_as_a_flag():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(
        Step("xdotool", {"action": "type", "text": "--clearmodifiers"})
    )

    assert result.reason == "bad_args"
    assert runner.calls == []


# --------------------------------------------------------------------------
# wmctrl: a fixed, deny-by-default action set
# --------------------------------------------------------------------------


def test_wmctrl_activate_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("wmctrl", {"action": "activate", "window": "Chrome"}))

    assert runner.calls[0][0] == ["wmctrl", "-a", "Chrome"]


def test_wmctrl_close_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("wmctrl", {"action": "close", "window": "Chrome"}))

    assert runner.calls[0][0] == ["wmctrl", "-c", "Chrome"]


def test_wmctrl_minimize_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("wmctrl", {"action": "minimize", "window": "Chrome"}))

    assert runner.calls[0][0] == ["wmctrl", "-r", "Chrome", "-b", "add,hidden"]


def test_wmctrl_maximize_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("wmctrl", {"action": "maximize", "window": "Chrome"}))

    assert runner.calls[0][0] == [
        "wmctrl",
        "-r",
        "Chrome",
        "-b",
        "add,maximized_vert,maximized_horz",
    ]


def test_wmctrl_move_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(
        Step("wmctrl", {"action": "move", "window": "Chrome", "x": 5, "y": 10})
    )

    assert runner.calls[0][0] == ["wmctrl", "-r", "Chrome", "-e", "0,5,10,-1,-1"]


def test_wmctrl_resize_builds_argv():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(
        Step("wmctrl", {"action": "resize", "window": "Chrome", "width": 800, "height": 600})
    )

    assert runner.calls[0][0] == ["wmctrl", "-r", "Chrome", "-e", "0,-1,-1,800,600"]


def test_wmctrl_unknown_action_is_bad_args_and_runs_nothing():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("wmctrl", {"action": "kill", "window": "Chrome"}))

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_wmctrl_missing_window_is_bad_args():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("wmctrl", {"action": "close"}))

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_wmctrl_option_like_window_is_rejected_not_parsed_as_a_flag():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("wmctrl", {"action": "close", "window": "-l"}))

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_wmctrl_resize_rejects_non_positive_dimensions():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(
        Step("wmctrl", {"action": "resize", "window": "Chrome", "width": 0, "height": 600})
    )

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_wmctrl_missing_binary_is_reported_as_tool_missing():
    runner = FakeRunner(FileNotFoundError("wmctrl"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("wmctrl", {"action": "close", "window": "Chrome"}))

    assert result.exit_code == 127
    assert result.reason == "tool_missing"


# --------------------------------------------------------------------------
# bash: policy-bounded, deny-by-default
# --------------------------------------------------------------------------


def test_bash_allowed_command_runs_through_bash_c():
    runner = FakeRunner(Completed(returncode=0, stdout="hi\n"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {"command": "echo hi"}))

    assert runner.calls == [(["bash", "-c", "echo hi"], controller.timeout)]
    assert result.exit_code == 0
    assert result.stdout == "hi\n"


def test_bash_denied_command_is_reported_and_never_runs():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {"command": "rm -rf /"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "denied_by_policy"
    assert "rm" in result.stderr
    assert runner.calls == []


def test_bash_shell_injection_is_denied():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {"command": "echo hi; rm -rf /"}))

    assert result.reason == "denied_by_policy"
    assert runner.calls == []


def test_bash_custom_policy_is_honoured():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(
        runner=runner, command_policy=CommandPolicy(allowed={"date"})
    )

    allowed = controller.execute(Step("bash", {"command": "date"}))
    denied = controller.execute(Step("bash", {"command": "echo hi"}))

    assert allowed.ok
    assert denied.reason == "denied_by_policy"
    assert runner.calls == [(["bash", "-c", "date"], controller.timeout)]


def test_bash_missing_command_is_bad_args():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {}))

    assert result.reason == "bad_args"
    assert runner.calls == []


def test_bash_missing_binary_is_reported_as_tool_missing():
    runner = FakeRunner(FileNotFoundError("bash"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {"command": "echo hi"}))

    assert result.exit_code == 127
    assert result.reason == "tool_missing"


# --------------------------------------------------------------------------
# bash environment: sanitized PATH, bash-only
# --------------------------------------------------------------------------


def test_only_bash_gets_the_sanitized_environment():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    controller.execute(Step("bash", {"command": "echo hi"}))
    controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    bash_env, xdg_env = runner.envs
    assert bash_env is not None
    assert bash_env["PATH"] == "/usr/bin:/bin:/usr/local/bin"
    assert xdg_env is None


def test_bash_ignores_a_planted_binary_on_the_ambient_path(tmp_path, monkeypatch):
    """Ambient PATH is not trusted for the allow-list's non-builtin heads.

    A planted `ls` must not resolve; the bash-only environment points PATH at
    the standard system directories. Builtin-only entries are unaffected.
    """
    plant_dir = tmp_path / "plant"
    plant_dir.mkdir()
    plant = plant_dir / "ls"
    plant.write_text("#!/bin/sh\necho PATH-HIJACK\n")
    plant.chmod(0o755)
    monkeypatch.setenv("PATH", str(plant_dir))

    controller = LinuxController()  # real subprocess runner

    result = controller.execute(Step("bash", {"command": "ls"}))

    assert "PATH-HIJACK" not in result.stdout
    assert "PATH-HIJACK" not in result.stderr

    builtin = controller.execute(Step("bash", {"command": "echo still-here"}))
    assert builtin.exit_code == 0
    assert builtin.stdout == "still-here\n"


def test_bash_does_not_source_an_ambient_bash_env(tmp_path, monkeypatch):
    """BASH_ENV is sourced by non-interactive bash; it must not come along."""
    inject = tmp_path / "inject.sh"
    inject.write_text(
        "echo BASH_ENV-INJECTED\n"
        "echo BASH_ENV-INJECTED >&2\n"
    )
    monkeypatch.setenv("BASH_ENV", str(inject))

    controller = LinuxController()  # real subprocess runner

    result = controller.execute(Step("bash", {"command": "echo ok"}))

    assert "BASH_ENV-INJECTED" not in result.stdout
    assert "BASH_ENV-INJECTED" not in result.stderr
    assert result.exit_code == 0


def test_bash_env_drops_code_injection_vars_and_keeps_the_rest(monkeypatch):
    for name in ("BASH_ENV", "ENV", "CDPATH", "LD_PRELOAD", "LD_AUDIT"):
        monkeypatch.setenv(name, "/tmp/thera-inject")
    monkeypatch.setenv("HOME", "/home/thera-probe")

    runner = FakeRunner(Completed(returncode=0))
    LinuxController(runner=runner).execute(Step("bash", {"command": "echo ok"}))

    env = runner.envs[0]
    assert env is not None
    for name in ("BASH_ENV", "ENV", "CDPATH", "LD_PRELOAD", "LD_AUDIT"):
        assert name not in env
    assert env["HOME"] == "/home/thera-probe"
    assert env["PATH"] == "/usr/bin:/bin:/usr/local/bin"


# --------------------------------------------------------------------------
# bash audit identity: the checked text is exactly the executed text
# --------------------------------------------------------------------------


def test_bash_executes_exactly_the_stripped_text_it_validated():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {"command": "   echo ok   "}))

    assert runner.calls[0][0] == ["bash", "-c", "echo ok"]
    assert result.ok


def test_bash_strips_before_denying_a_control_character():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("bash", {"command": "  echo hi\x00  "}))

    assert result.reason == "denied_by_policy"
    assert runner.calls == []


# --------------------------------------------------------------------------
# Embedded NUL / control bytes: deny at the policy layer, and never let a
# driver-level `ValueError` escape `_invoke` into the app path.
#
# POSIX exec(2) takes NUL-terminated strings, so an argv entry containing an
# embedded NUL is unrepresentable and CPython's subprocess raises ValueError
# before any process starts. The controller must report that, not propagate it.
# --------------------------------------------------------------------------


def test_bash_nul_is_denied_by_policy_before_the_real_runner():
    controller = LinuxController()  # the real subprocess runner

    result = controller.execute(Step("bash", {"command": "echo hi\x00"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "denied_by_policy"
    assert not result.ok


def test_xdg_open_nul_is_reported_as_bad_args_by_the_real_runner():
    controller = LinuxController()  # the real subprocess runner

    result = controller.execute(
        Step("xdg-open", {"target": "https://example.com\x00x"})
    )

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "bad_args"
    assert not result.ok


def test_xdotool_nul_is_reported_as_bad_args_by_the_real_runner():
    controller = LinuxController()  # the real subprocess runner

    result = controller.execute(
        Step("xdotool", {"action": "type", "text": "hi\x00there"})
    )

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "bad_args"
    assert not result.ok


def test_invalid_runner_arguments_never_escape_the_controller():
    runner = FakeRunner(ValueError("embedded null byte"))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "Return"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "bad_args"
    assert "null" in result.stderr.lower() or "invalid" in result.stderr.lower()


# --------------------------------------------------------------------------
# gui_click: resolver -> screen point -> xdotool
# --------------------------------------------------------------------------


def test_gui_click_resolves_then_clicks_the_point():
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(
        GroundingResult(found=True, x=42, y=99, method=GroundingMethod.DOM)
    )
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save button"}))

    assert resolver.calls == [("Save button", None)]
    assert runner.calls == [
        (["xdotool", "mousemove", "42", "99", "click", "1"], controller.timeout)
    ]
    assert result.ok


def test_gui_click_forwards_window_hint_to_resolver():
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(GroundingResult(found=True, x=1, y=2))
    controller = LinuxController(runner=runner, resolver=resolver)

    controller.execute(
        Step("gui_click", {"target": "minimize", "window_hint": "Chrome"})
    )

    assert resolver.calls == [("minimize", "Chrome")]


def test_gui_click_no_grounding_reports_a_miss_not_a_failure_exit():
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(GroundingResult(found=False))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.exit_code == 0
    assert result.reason == "no_grounding"
    assert not result.ok
    assert runner.calls == []


def test_gui_click_corrupt_point_claims_nothing():
    """found=True with no usable point must not produce a click at (None, None)."""
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(GroundingResult(found=True, x=None, y=None))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.reason == "no_grounding"
    assert runner.calls == []


def test_gui_click_rejects_non_integer_point():
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(GroundingResult(found=True, x="10", y=20))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.reason == "no_grounding"
    assert runner.calls == []


def test_gui_click_resolver_exception_is_reported_not_raised():
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(RuntimeError("CDP socket closed"))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "grounding_error"
    assert "CDP socket closed" in result.stderr
    assert runner.calls == []


def test_gui_click_without_resolver_is_reported():
    runner = FakeRunner(Completed(returncode=0))
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.exit_code == EXIT_DRIVER_ERROR
    assert result.reason == "no_resolver"
    assert runner.calls == []


def test_gui_click_missing_target_is_bad_args():
    runner = FakeRunner(Completed(returncode=0))
    resolver = FakeResolver(GroundingResult(found=True, x=1, y=2))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {}))

    assert result.reason == "bad_args"
    assert resolver.calls == []
    assert runner.calls == []


def test_gui_click_missing_xdotool_claims_no_success():
    runner = FakeRunner(FileNotFoundError("xdotool"))
    resolver = FakeResolver(GroundingResult(found=True, x=10, y=20))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.exit_code == 127
    assert result.reason == "tool_missing"
    assert not result.ok


def test_gui_click_nonzero_xdotool_exit_is_preserved():
    runner = FakeRunner(Completed(returncode=1, stderr="no window"))
    resolver = FakeResolver(GroundingResult(found=True, x=10, y=20))
    controller = LinuxController(runner=runner, resolver=resolver)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.exit_code == 1
    assert result.stderr == "no window"


# --------------------------------------------------------------------------
# Constructor misuse fails loud; runtime failures never do
# --------------------------------------------------------------------------


def test_resolver_without_resolve_is_constructor_misuse():
    with pytest.raises(ValueError, match="resolve"):
        LinuxController(resolver=object())


def test_command_policy_without_check_is_constructor_misuse():
    with pytest.raises(ValueError, match="check"):
        LinuxController(command_policy=object())


# --------------------------------------------------------------------------
# End-to-end through the Executor: the new tool keeps first-dispatch semantics
# --------------------------------------------------------------------------


def test_first_dispatch_is_recorded_before_the_gui_click_reaches_the_os():
    """The dispatch timestamp must precede the controller's OS call, not just
    co-exist with it. Both events append to the same list, so a reversed order
    fails."""
    order: list[str] = []

    def runner(
        argv: list[str], timeout: float, env: dict[str, str] | None = None
    ) -> Completed:
        order.append("os")
        return Completed(returncode=0)

    resolver = FakeResolver(GroundingResult(found=True, x=7, y=8))
    controller = LinuxController(runner=runner, resolver=resolver)

    executor = Executor(
        controller, on_first_dispatch=lambda ts: order.append("dispatch")
    )
    report = executor.run_with_report(
        ActionSequence(steps=[Step("gui_click", {"target": "Save"})])
    )

    assert order == ["dispatch", "os"]
    assert report.succeeded
