"""Conservative command policy for the `bash` tool.

The `bash` tool is the one primitive that can do anything the process user can
do, so it is deny-by-default: a command is allowed only when it parses as a
single, metacharacter-free invocation of a **bare allow-listed command word**.
There is no free-form shell passthrough — `;`, `|`, `&`, redirection, command
substitution, variable expansion, globbing and comments are rejected outright,
so the `bash -c` wrapper cannot chain or inject a second command.

Accepted grammar (exactly this, nothing else)::

    command    := bare-head arg*
    bare-head  := an allow-list entry containing no '/', '\\' or '='
    arg        := any shlex token with no shell metacharacter or control char

Why so strict about the head:

  * **Assignments.** Under `bash -c`, a leading `NAME=value` word is an
    assignment and bash executes the *next* word. So `X=/bin/echo id` runs
    `id`, not `echo`. That is a parse-time property of the input, not a
    runtime one, so the policy recognises the assignment shape only to deny
    it: head position must be a bare allow-listed token. Even a
    harmless-looking assignment is refused, because `PATH=...` changes which
    binary a bare head resolves to and `LD_PRELOAD=...` injects code into it.
  * **Paths.** `/bin/echo`, `./echo` and `sub/echo` are denied. Matching on
    `os.path.basename` would let a planted `/tmp/probe/echo` masquerade as the
    allow-listed `echo`; a path-qualified head is a different identity, not a
    synonym. Supporting absolute paths later would require `shutil.which` plus
    trusted-directory realpath checks — not this policy.

Because assignments and paths are denied, a shell/interpreter in a custom
allow-list would re-introduce free-form execution; do not add `sh`, `bash`,
`env`, `xargs`, `python`, etc.

A denied command is *reported* as a failed `StepResult`, never repaired and
never silently dropped.
"""

from __future__ import annotations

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

#: Characters that make a command word something other than a bare name.
_NON_BARE_HEAD_CHARACTERS = frozenset("/\\=")


def _first_non_printable(text: str) -> str | None:
    """Return the first character that is not printable, or `None`.

    This covers NUL, ASCII control bytes (tab, newline, ESC, DEL) and other
    non-printing code points. POSIX exec(2) needs NUL-terminated strings, so
    an embedded NUL can never reach the runner; refusing controls here keeps
    the failure at the policy layer with an actionable reason.
    """
    for char in text:
        if not char.isprintable():
            return char
    return None


class CommandPolicy:
    """Allow-list policy for single-command `bash` invocations.

    Args:
        allowed: bare command names that may run. `None` selects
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
        """Return a human-readable denial reason, or `None` when allowed.

        The grammar is the one in the module docstring: one bare allow-listed
        command word followed by plain arguments. Anything else is denied.
        """
        if not isinstance(command, str):
            return f"command must be a string, got {type(command).__name__}"

        stripped = command.strip()
        if not stripped:
            return "empty command"

        control = _first_non_printable(stripped)
        if control is not None:
            return (
                "command contains a non-printable control character "
                f"({control!r}); only printable characters are allowed"
            )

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

        command_word = argv[0]
        if _NON_BARE_HEAD_CHARACTERS.intersection(command_word):
            if "=" in command_word:
                return (
                    f"command word {command_word!r} is an assignment, not a bare "
                    "allow-list token; leading NAME=value words are not accepted "
                    "(bash -c treats them as assignments, not executables)"
                )
            return (
                f"command word {command_word!r} is path-qualified; the bash "
                "policy requires a bare allow-list token (no '/', '\\' or '=')"
            )

        if command_word not in self._allowed:
            return (
                f"command {command_word!r} is not in the bash allow-list "
                f"({', '.join(sorted(self._allowed))})"
            )
        return None


__all__ = ["DEFAULT_BASH_ALLOWLIST", "CommandPolicy"]
