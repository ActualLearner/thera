"""LinuxController: xdg-open dispatch with timeout and exit-code preservation.

The subprocess runner is injectable so these run hermetically — no window is
ever opened. One test exercises the real subprocess path against a binary that
cannot exist, to prove the 127 mapping without side effects.
"""

from __future__ import annotations

import subprocess

from thera.contracts import Step
from thera.execution.linux import EXIT_DRIVER_ERROR, LinuxController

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

    def __call__(self, argv: list[str], timeout: float) -> Completed:
        self.calls.append((argv, timeout))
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

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.exit_code != 0
    assert runner.calls == []
    assert result.reason is not None


def test_real_subprocess_path_maps_missing_binary_to_127():
    """Uses the true subprocess runner against a binary that cannot exist."""
    controller = LinuxController(xdg_open_binary="thera-definitely-not-a-real-binary")

    result = controller.execute(Step("xdg-open", {"target": "https://example.com"}))

    assert result.exit_code == 127
