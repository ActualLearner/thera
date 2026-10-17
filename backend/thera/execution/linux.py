"""LinuxController: OSController implementation for the xdg-open tool.

Hackathon scope is deliberately narrow — ticket 1 needs exactly one primitive
to prove the vertical slice. Other ActionSequence tools (`xdotool`, `wmctrl`,
`bash`, `gui_click`) are recognised and reported as unimplemented rather than
silently mishandled, so a planner that emits them produces a clear failed
StepResult instead of odd OS behaviour.

Exit-code conventions:
  * 0   success
  * 127 command not found (missing binary) — preserved as exit_code, never raised
  * 124 conventional timeout code (matches `timeout(1)`)
  * 1   driver-level error (missing args, unsupported tool)
"""

from __future__ import annotations

import subprocess
from typing import Callable, Protocol

from thera.contracts import Step, StepResult

#: Default wall-clock budget for a single primitive.
DEFAULT_TIMEOUT_S = 10.0

#: Conventional exit codes.
EXIT_DRIVER_ERROR = 1
EXIT_NOT_FOUND = 127
EXIT_TIMEOUT = 124


class _Completed(Protocol):
    returncode: int
    stdout: str
    stderr: str


#: `subprocess.run(argv, timeout=...)`-shaped callable. Injectable for tests.
Runner = Callable[[list[str], float], _Completed]


def _subprocess_runner(argv: list[str], timeout: float) -> _Completed:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class LinuxController:
    """Executes Steps via Linux process primitives."""

    def __init__(
        self,
        runner: Runner | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        xdg_open_binary: str = "xdg-open",
    ) -> None:
        self._runner: Runner = runner or _subprocess_runner
        self.timeout = timeout
        self._xdg_open_binary = xdg_open_binary

    def execute(self, step: Step) -> StepResult:
        if step.tool == "xdg-open":
            return self._xdg_open(step)
        return StepResult(
            step=step,
            exit_code=EXIT_DRIVER_ERROR,
            stderr=f"tool {step.tool!r} is not implemented in LinuxController",
            reason="unsupported_tool",
        )

    # -- xdg-open ----------------------------------------------------------

    def _xdg_open(self, step: Step) -> StepResult:
        target = step.args.get("target")
        if not target:
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr="xdg-open requires a 'target' argument",
                reason="bad_args",
            )

        argv = [self._xdg_open_binary, str(target)]
        try:
            completed = self._runner(argv, self.timeout)
        except FileNotFoundError:
            return StepResult(
                step=step,
                exit_code=EXIT_NOT_FOUND,
                stderr=f"{self._xdg_open_binary}: command not found",
            )
        except subprocess.TimeoutExpired:
            return StepResult(
                step=step,
                exit_code=EXIT_TIMEOUT,
                stderr=f"timeout: {self._xdg_open_binary} exceeded {self.timeout}s",
            )
        except OSError as exc:
            # FileNotFoundError is handled above; any other OS-level failure
            # (PermissionError, ...) must become a failed StepResult, not an
            # exception escaping the controller mid-sequence.
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr=f"{self._xdg_open_binary}: {exc}",
                reason="os_error",
            )

        return StepResult(
            step=step,
            exit_code=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )
