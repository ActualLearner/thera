"""LinuxController: the OSController implementation for Linux.

Tools (the wire shape is the contract shared with the Tier-1 planner):

  * `xdg-open`  — `{"target": "<url-or-path>"}`. Opens with the desktop handler.
  * `xdotool`   — `{"action": ..., ...}`. A fixed, deny-by-default action set:
        - `{"action": "key", "key": "ctrl+s"}`
        - `{"action": "type", "text": "hello"}`
        - `{"action": "mousemove", "x": 100, "y": 200}`
        - `{"action": "click", "button": 1}`
        - `{"action": "windowactivate", "window": "<x11-window-id>"}`
  * `wmctrl`    — `{"action": ..., "window": "<id-or-title>"}`. A fixed,
    deny-by-default action set: `activate`, `close`, `minimize`, `maximize`,
    `move` (needs `x`, `y`), `resize` (needs `width`, `height`).
  * `bash`      — `{"command": "echo hi"}`. Bounded by `CommandPolicy`
    (deny-by-default allow-list; no chaining/substitution/redirection).
  * `gui_click` — `{"target": "Save button", "window_hint": "Chrome"?}`.
    Asks the injected `GroundingResolver` for a screen point, then
    `xdotool mousemove <x> <y> click 1`. A miss is `reason="no_grounding"`.

The resolver and the subprocess runner are injected, so tests never touch a
real desktop or spawn a process. The resolver is typed against the frozen
`GroundingResolver` Protocol; no concrete grounding module is imported here.

The optional `x11` sink (ticket 16) is a long-lived X11 command path. When it
reports `X11Performed`, `xdotool`/`wmctrl`/`gui_click` actions run without a
subprocess; when it is absent or reports `X11Unavailable` (pool dead,
unsupported command), the controller falls back to spawning the same argv it
always built. The sink is injected, so the default (`None`) keeps every
existing test and caller on the spawn path with zero X access.

The default runner is `PopenRunner`, which keeps a handle on the live process
so `kill_current_step()` can terminate an in-flight step for a ticket-10
barge-in abort. The executor observes the abort latch; this controller owns the
process half. Injected runners without a `kill` method honestly report False.

The `bash` tool runs with a bash-only environment whose `PATH` is fixed to
`/usr/bin:/bin:/usr/local/bin`: the allow-list is interpreted against those
standard directories, so a planted binary earlier on the ambient `PATH` cannot
resolve. `BASH_ENV`, `ENV`, `CDPATH`, `LD_PRELOAD` and `LD_AUDIT` are dropped
because they let the ambient environment execute code outside the policy.
Other tools inherit the ambient environment unchanged (they do not execute
planner-chosen command text). The `bash` tool also validates the stripped
command text and executes that exact same text, so the audited string is the
executed string.

Every tool is best-effort: a missing binary, timeout, OS error or bad argument
(including an embedded NUL/control byte that exec cannot take) becomes a failed
`StepResult` — never an exception escaping into an app path. Nothing fabricates
success: a tool that is not present reports exit 127 with a `tool_missing`
reason, and corrupt grounding data claims nothing.

Exit-code conventions:
  * 0   success
  * 127 command not found (missing binary) — preserved as exit_code, never raised
  * 124 conventional timeout code (matches `timeout(1)`)
  * 1   driver-level error (missing args, unsupported tool, policy denial)
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from typing import Any, Callable, Protocol, TypeGuard, assert_never, cast

from thera.contracts import GroundingResolver, Step, StepResult
from thera.execution.policy import CommandPolicy
from thera.execution.x11 import (
    ActivateWindow,
    ClickAt,
    ClickButton,
    CloseWindow,
    KeyPress,
    MaximizeWindow,
    MinimizeWindow,
    MovePointer,
    MoveWindow,
    ResizeWindow,
    TypeText,
    X11CommandRequest,
    X11CommandSink,
    X11Performed,
    X11Unavailable,
)

logger = logging.getLogger(__name__)

#: Default wall-clock budget for a single primitive.
DEFAULT_TIMEOUT_S = 10.0

#: Conventional exit codes.
EXIT_DRIVER_ERROR = 1
EXIT_NOT_FOUND = 127
EXIT_TIMEOUT = 124


#: Fixed PATH used by the `bash` tool only. The allow-list is interpreted
#: against these standard system directories so an ambient PATH entry cannot
#: resolve a planted binary. Other tools inherit the ambient environment.
SAFE_BASH_PATH = "/usr/bin:/bin:/usr/local/bin"


class _Completed(Protocol):
    returncode: int
    stdout: str
    stderr: str


#: `subprocess.run(argv, timeout=..., env=...)`-shaped callable. Injectable for
#: tests. `env=None` inherits the ambient environment; the bash tool passes a
#: sanitized PATH and leaves every other tool's environment untouched.
Runner = Callable[[list[str], float, dict[str, str] | None], _Completed]


class _Process(Protocol):
    """The Popen surface `PopenRunner` uses (injectable for tests)."""

    returncode: int

    def communicate(self, timeout: float | None = None) -> tuple[str, str]: ...

    def kill(self) -> None: ...

    def poll(self) -> int | None: ...


class PopenRunner:
    """Real subprocess runner with an in-flight kill seam (ticket 10).

    The previous `subprocess.run` call had no handle, so a barge-in abort could
    only stop the *next* step. This runner keeps the live `Popen` under a lock;
    `kill()` terminates it, which unblocks `communicate()` immediately. The
    spawn function is injected so the kill path is tested without spawning a
    process (A2).

    `kill()` terminates the direct child only (same as the timeout path); it
    does not create or kill a process group, so a `bash -c` that has already
    forked a grandchild can outlive the abort. Process-group cleanup is a
    desktop-session follow-up, not claimed here.
    """

    def __init__(self, spawn: Callable[..., _Process] | None = None) -> None:
        self._spawn = spawn if spawn is not None else subprocess.Popen
        self._lock = threading.Lock()
        self._current: _Process | None = None

    def __call__(
        self, argv: list[str], timeout: float, env: dict[str, str] | None = None
    ) -> _Completed:
        # The default `subprocess.Popen` is not assignable to the injected
        # `Callable[..., _Process]` under mypy's stubs, so the join lands as a
        # union; both branches satisfy the _Process surface at runtime and the
        # cast records that (B1: reviewed like code).
        process = cast(
            _Process,
            self._spawn(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            ),
        )
        with self._lock:
            self._current = process
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        finally:
            with self._lock:
                self._current = None

        return subprocess.CompletedProcess(
            argv, process.returncode, stdout or "", stderr or ""
        )

    def kill(self) -> bool:
        """Kill the live process; return False when nothing was running."""
        with self._lock:
            process = self._current
        if process is None or process.poll() is not None:
            return False
        process.kill()
        return True


def _is_int(value: object) -> TypeGuard[int]:
    """TypeGuard so validated `step.args` values narrow to int at call sites."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_option_like(value: str) -> bool:
    """Whether `value` would be parsed as a flag rather than data.

    xdotool/wmctrl use getopt-style parsing, so a key/text/window beginning with
    `-` would change the command's meaning instead of being acted on. Rejecting
    it is the conservative choice; the caller gets an honest `bad_args` result.
    """
    return value.startswith("-")


def _bad_args(step: Step, message: str) -> StepResult:
    return StepResult(
        step=step,
        exit_code=EXIT_DRIVER_ERROR,
        stderr=message,
        reason="bad_args",
    )


class LinuxController:
    """Executes Steps via Linux process primitives."""

    def __init__(
        self,
        runner: Runner | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        xdg_open_binary: str = "xdg-open",
        xdotool_binary: str = "xdotool",
        wmctrl_binary: str = "wmctrl",
        bash_binary: str = "bash",
        resolver: GroundingResolver | None = None,
        command_policy: CommandPolicy | None = None,
        x11: X11CommandSink | None = None,
    ) -> None:
        if resolver is not None and not callable(getattr(resolver, "resolve", None)):
            raise ValueError(
                "resolver must provide a callable "
                "resolve(target, window_hint=...) method"
            )
        if command_policy is not None and not callable(
            getattr(command_policy, "check", None)
        ):
            raise ValueError(
                "command_policy must provide a callable check(command) method"
            )
        if x11 is not None and not callable(getattr(x11, "perform", None)):
            raise ValueError(
                "x11 must provide a callable perform(command) method, "
                f"got {type(x11).__name__}"
            )

        self._runner: Runner = runner if runner is not None else PopenRunner()
        self.timeout = timeout
        self._xdg_open_binary = xdg_open_binary
        self._xdotool_binary = xdotool_binary
        self._wmctrl_binary = wmctrl_binary
        self._bash_binary = bash_binary
        self._resolver = resolver
        self._command_policy = (
            command_policy if command_policy is not None else CommandPolicy()
        )
        self._x11 = x11

    def execute(self, step: Step) -> StepResult:
        if step.tool == "xdg-open":
            return self._xdg_open(step)
        if step.tool == "xdotool":
            return self._xdotool(step)
        if step.tool == "wmctrl":
            return self._wmctrl(step)
        if step.tool == "bash":
            return self._bash(step)
        if step.tool == "gui_click":
            return self._gui_click(step)
        return StepResult(
            step=step,
            exit_code=EXIT_DRIVER_ERROR,
            stderr=f"tool {step.tool!r} is not implemented in LinuxController",
            reason="unsupported_tool",
        )

    def kill_current_step(self) -> bool:
        """Kill the in-flight subprocess, if the runner can kill.

        This is the process half of the ticket-10 abort path; the Executor's
        abort latch is the sequence half. An injected runner without `kill`
        (the test doubles) honestly reports False. A kill failure is an OS
        failure and degrades to False rather than escaping into the app path.
        """
        kill = getattr(self._runner, "kill", None)
        if not callable(kill):
            return False
        try:
            return bool(kill())
        except AssertionError:
            # B5: an AssertionError from a kill callback is a broken internal
            # invariant (e.g. the barge-in re-entry guard), not bad data — it
            # must crash, never degrade to False.
            raise
        except Exception as exc:  # OS failure: report, never raise
            logger.warning("linux: failed to kill the in-flight step: %s", exc)
            return False

    # -- process plumbing --------------------------------------------------

    def _invoke(
        self,
        step: Step,
        argv: list[str],
        env: dict[str, str] | None = None,
    ) -> StepResult:
        """Run `argv`, mapping every transport failure to a failed StepResult.

        `env=None` inherits the ambient environment. Only the `bash` tool passes
        a sanitized environment; every other tool keeps the inherited one.
        """
        try:
            completed = self._runner(argv, self.timeout, env)
        except FileNotFoundError:
            return StepResult(
                step=step,
                exit_code=EXIT_NOT_FOUND,
                stderr=f"{argv[0]}: command not found",
                reason="tool_missing",
            )
        except subprocess.TimeoutExpired:
            return StepResult(
                step=step,
                exit_code=EXIT_TIMEOUT,
                stderr=f"timeout: {argv[0]} exceeded {self.timeout}s",
                reason="timeout",
            )
        except OSError as exc:
            # FileNotFoundError is handled above; any other OS-level failure
            # (PermissionError, ...) must become a failed StepResult, not an
            # exception escaping the controller mid-sequence.
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr=f"{argv[0]}: {exc}",
                reason="os_error",
            )
        except ValueError as exc:
            # POSIX exec(2) takes NUL-terminated strings, so an argv entry with
            # an embedded NUL is unrepresentable; CPython's subprocess raises
            # ValueError before starting a process. The bash policy denies
            # control characters earlier, but every tool goes through here, so
            # this is the belt-and-braces guard that keeps the exception out of
            # the app path (Executor/Pipeline).
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr=f"{argv[0]}: invalid subprocess arguments: {exc}",
                reason="bad_args",
            )

        return StepResult(
            step=step,
            exit_code=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )

    def _dispatch_x11(
        self,
        step: Step,
        command: X11CommandRequest,
        argv: list[str],
    ) -> StepResult:
        """Try the pooled X11 path; spawn `argv` when it cannot be used.

        The sink's contract is "degrade, never raise", but a custom/broken sink
        must still not take down the action path (A3), so any exception is
        logged and treated as unavailable — except an ``AssertionError``, which
        is the sink's own internal-invariant signal and propagates (B5).
        Fallback uses the exact argv the spawn path always used, so behaviour
        and step results are unchanged.
        """
        if self._x11 is not None:
            try:
                attempt = self._x11.perform(command)
            except AssertionError:
                # The sink's own exhaustiveness/bug signal: crash early (B5),
                # do not disguise it as an unavailable transport.
                raise
            except Exception as exc:  # broken injected sink: fall back, never escape
                logger.warning("linux: X11 sink failed, spawning instead: %s", exc)
            else:
                match attempt:
                    case X11Performed():
                        return StepResult(step=step, exit_code=0)
                    case X11Unavailable(reason=reason):
                        logger.info(
                            "linux: X11 pool unavailable (%s); spawning %s",
                            reason,
                            argv[0],
                        )
                    case _ as unreachable:
                        assert_never(unreachable)

        return self._invoke(step, argv)

    # -- xdg-open ----------------------------------------------------------

    def _xdg_open(self, step: Step) -> StepResult:
        target = step.args.get("target")
        if not target:
            return _bad_args(step, "xdg-open requires a 'target' argument")

        return self._invoke(step, [self._xdg_open_binary, str(target)])

    # -- xdotool -----------------------------------------------------------

    def _xdotool(self, step: Step) -> StepResult:
        action = step.args.get("action")

        if action == "key":
            key = step.args.get("key")
            if (
                not isinstance(key, str)
                or not key.strip()
                or _is_option_like(key)
                or any(segment == "" for segment in key.split("+"))
            ):
                return _bad_args(
                    step,
                    "xdotool key requires a non-empty 'key' without empty '+' "
                    "segments and not starting with '-'",
                )
            argv = [self._xdotool_binary, "key", key]
            command: X11CommandRequest = KeyPress(keys=key)
        elif action == "type":
            text = step.args.get("text")
            if not isinstance(text, str) or not text or _is_option_like(text):
                return _bad_args(
                    step, "xdotool type requires a non-empty 'text' not starting with '-'"
                )
            argv = [self._xdotool_binary, "type", text]
            command = TypeText(text=text)
        elif action == "mousemove":
            x, y = step.args.get("x"), step.args.get("y")
            if not _is_int(x) or not _is_int(y):
                return _bad_args(step, "xdotool mousemove requires integer 'x' and 'y'")
            argv = [self._xdotool_binary, "mousemove", str(x), str(y)]
            command = MovePointer(x=x, y=y)
        elif action == "click":
            button = step.args.get("button", 1)
            if not _is_int(button) or not 1 <= button <= 9:
                return _bad_args(step, "xdotool click requires an integer 'button' in 1..9")
            argv = [self._xdotool_binary, "click", str(button)]
            command = ClickButton(button=button)
        elif action == "windowactivate":
            window = step.args.get("window")
            if not isinstance(window, str) or not window.strip() or _is_option_like(window):
                return _bad_args(
                    step,
                    "xdotool windowactivate requires a non-empty 'window' "
                    "not starting with '-'",
                )
            argv = [self._xdotool_binary, "windowactivate", window]
            command = ActivateWindow(window=window)
        else:
            return _bad_args(
                step,
                "xdotool requires a supported 'action' "
                "(key, type, mousemove, click, windowactivate); "
                f"got {action!r}",
            )

        return self._dispatch_x11(step, command, argv)

    # -- wmctrl ------------------------------------------------------------

    def _wmctrl(self, step: Step) -> StepResult:
        action = step.args.get("action")
        window = step.args.get("window")
        if (
            not isinstance(window, str)
            or not window.strip()
            or _is_option_like(window)
        ):
            return _bad_args(
                step, "wmctrl requires a non-empty 'window' argument not starting with '-'"
            )

        if action == "activate":
            argv = [self._wmctrl_binary, "-a", window]
            command: X11CommandRequest = ActivateWindow(window=window)
        elif action == "close":
            argv = [self._wmctrl_binary, "-c", window]
            command = CloseWindow(window=window)
        elif action == "minimize":
            argv = [self._wmctrl_binary, "-r", window, "-b", "add,hidden"]
            command = MinimizeWindow(window=window)
        elif action == "maximize":
            argv = [
                self._wmctrl_binary,
                "-r",
                window,
                "-b",
                "add,maximized_vert,maximized_horz",
            ]
            command = MaximizeWindow(window=window)
        elif action == "move":
            x, y = step.args.get("x"), step.args.get("y")
            if not _is_int(x) or not _is_int(y):
                return _bad_args(step, "wmctrl move requires integer 'x' and 'y'")
            argv = [self._wmctrl_binary, "-r", window, "-e", f"0,{x},{y},-1,-1"]
            command = MoveWindow(window=window, x=x, y=y)
        elif action == "resize":
            width, height = step.args.get("width"), step.args.get("height")
            if not _is_int(width) or not _is_int(height) or width <= 0 or height <= 0:
                return _bad_args(
                    step, "wmctrl resize requires positive integer 'width' and 'height'"
                )
            argv = [self._wmctrl_binary, "-r", window, "-e", f"0,-1,-1,{width},{height}"]
            command = ResizeWindow(window=window, width=width, height=height)
        else:
            return _bad_args(
                step,
                "wmctrl requires a supported 'action' "
                "(activate, close, minimize, maximize, move, resize); "
                f"got {action!r}",
            )

        return self._dispatch_x11(step, command, argv)

    # -- bash --------------------------------------------------------------

    def _bash(self, step: Step) -> StepResult:
        command = step.args.get("command")
        if not isinstance(command, str) or not command.strip():
            return _bad_args(step, "bash requires a non-empty 'command' argument")

        # Audit identity: strip once, validate exactly this text, and execute
        # exactly this text. The policy's internal strip is then a no-op, so
        # the string that was judged is the string bash receives.
        text = command.strip()

        denial = self._command_policy.check(text)
        if denial is not None:
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr=f"bash command denied by policy: {denial}",
                reason="denied_by_policy",
            )

        return self._invoke(
            step, [self._bash_binary, "-c", text], env=self._bash_env()
        )

    def _bash_env(self) -> dict[str, str]:
        """Environment for the `bash` tool only: sanitized PATH, no
        code-injection env vars, rest ambient.

        The allow-list's non-builtin heads resolve against standard system
        directories, so a planted binary on the inherited PATH cannot run.
        Only this tool gets the sanitized env; xdg-open/xdotool/wmctrl keep the
        ambient environment unchanged.
        """
        env = dict(os.environ)
        env["PATH"] = SAFE_BASH_PATH
        # These let ambient environment execute code outside the policy:
        # BASH_ENV/ENV are sourced by non-interactive shells, CDPATH changes
        # `cd` resolution, and LD_PRELOAD/LD_AUDIT load code into every child.
        for name in ("BASH_ENV", "ENV", "CDPATH", "LD_PRELOAD", "LD_AUDIT"):
            env.pop(name, None)
        return env

    # -- gui_click ---------------------------------------------------------

    def _gui_click(self, step: Step) -> StepResult:
        target = step.args.get("target")
        if not isinstance(target, str) or not target.strip():
            return _bad_args(step, "gui_click requires a non-empty 'target' argument")

        window_hint = step.args.get("window_hint")
        if window_hint is not None and not isinstance(window_hint, str):
            return _bad_args(step, "gui_click 'window_hint' must be a string when given")

        if self._resolver is None:
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr=(
                    "gui_click requires a GroundingResolver; none was injected "
                    "into LinuxController"
                ),
                reason="no_resolver",
            )

        try:
            grounded = self._resolver.resolve(target, window_hint)
        except Exception as exc:  # noqa: BLE001 - controller must never raise
            # The resolver's contract is "no exception escapes", but a custom or
            # broken implementation must still be reported, not propagated.
            return StepResult(
                step=step,
                exit_code=EXIT_DRIVER_ERROR,
                stderr=f"grounding resolver failed: {exc}",
                reason="grounding_error",
            )

        # Corrupt or partial grounding data claims nothing: an unfound target,
        # a missing/non-integer point, or a non-GroundingResult object is a
        # miss, not a click at a fabricated coordinate.
        found = getattr(grounded, "found", False)
        x = getattr(grounded, "x", None)
        y = getattr(grounded, "y", None)
        if not found or not _is_int(x) or not _is_int(y):
            return StepResult(step=step, exit_code=0, reason="no_grounding")

        return self._dispatch_x11(
            step,
            ClickAt(x=x, y=y, button=1),
            [self._xdotool_binary, "mousemove", str(x), str(y), "click", "1"],
        )
