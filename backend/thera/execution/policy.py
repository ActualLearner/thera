"""Conservative command policy for the `bash` tool.

The `bash` tool is the one primitive that can do anything the process user can
do, so it is deny-by-default: a command is allowed only when it is a single,
metacharacter-free invocation whose executable is on an explicit allow-list.
There is no free-form shell passthrough — `;`, `|`, `&`, redirection, command
substitution, variable expansion, globbing and comments are rejected outright,
so the `bash -c` wrapper cannot chain or inject a second command.

The default allow-list is deliberately tiny and read-only-ish (`echo`, `ls`,
`date`, ...). Callers may inject a different list, but widening it is an
explicit, reviewable decision rather than a side effect of using the tool.

A denied command is *reported* as a failed `StepResult`, never repaired and
never silently dropped.
"""

from __future__ import annotations

import os
import shlex
from typing import Iterable

#: Deliberately small defaults. Add commands here only with a reason.
DEFAULT_BASH_ALLOWLIST: frozenset[str] = frozenset(
    {
        "date",
        "echo",
        "false",
        "ls",
        "printf",
        "pwd",
        "true",
        "uname",
        "whoami",
    }
)

#: Characters that let a shell chain, redirect, substitute, expand or glob.
#: Rejected anywhere in the command, including inside quotes: a conservative
#: policy may refuse more than strictly necessary, never less.
_SHELL_METACHARACTERS = frozenset(";|&><`$(){}\\\n\r*?[]~#")


class CommandPolicy:
    """Allow-list policy for single-command `bash` invocations.

    Args:
        allowed: executable basenames that may run. `None` selects
            `DEFAULT_BASH_ALLOWLIST`. Entries are normalised to a frozenset and
            must be non-empty, already-trimmed strings.

    Raises:
        ValueError: only on constructor misuse (a bad allow-list entry).
    """

    def __init__(self, allowed: Iterable[str] | None = None) -> None:
        names = DEFAULT_BASH_ALLOWLIST if allowed is None else frozenset(allowed)
        for name in names:
            if not isinstance(name, str) or not name or name != name.strip():
                raise ValueError(
                    "bash allow-list entries must be non-empty, trimmed strings; "
                    f"got {name!r}"
                )
        self._allowed = names

    @property
    def allowed(self) -> frozenset[str]:
        return self._allowed

    def check(self, command: str) -> str | None:
        """Return a human-readable denial reason, or `None` when allowed."""
        if not isinstance(command, str):
            return f"command must be a string, got {type(command).__name__}"

        stripped = command.strip()
        if not stripped:
            return "empty command"

        forbidden = sorted(char for char in _SHELL_METACHARACTERS if char in stripped)
        if forbidden:
            rendered = ", ".join(repr(char) for char in forbidden)
            return f"shell metacharacter(s) {rendered} are not allowed"

        try:
            argv = shlex.split(stripped)
        except ValueError as exc:
            return f"unbalanced quoting: {exc}"
        if not argv:
            return "empty command"

        executable = os.path.basename(argv[0])
        if executable not in self._allowed:
            return (
                f"command {executable!r} is not in the bash allow-list "
                f"({', '.join(sorted(self._allowed))})"
            )
        return None


__all__ = ["DEFAULT_BASH_ALLOWLIST", "CommandPolicy"]
