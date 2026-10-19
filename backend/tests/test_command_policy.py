"""CommandPolicy: deny-by-default allow-list for the `bash` tool.

The policy is the only thing standing between a planner-emitted `bash` step and
a real shell, so it is tested directly rather than through the controller: a
command is allowed only when it is a single, metacharacter-free invocation of an
explicitly allow-listed executable.
"""

from __future__ import annotations

import pytest

from thera.execution.policy import (
    DEFAULT_BASH_ALLOWLIST,
    CommandPolicy,
)


# --------------------------------------------------------------------------
# Defaults
# --------------------------------------------------------------------------


def test_default_allowlist_is_conservative():
    """The default must not hand the planner a general-purpose shell."""
    assert isinstance(DEFAULT_BASH_ALLOWLIST, frozenset)
    for dangerous in ("rm", "mv", "cp", "dd", "sh", "bash", "curl", "wget", "python"):
        assert dangerous not in DEFAULT_BASH_ALLOWLIST


def test_allowlisted_command_is_allowed():
    policy = CommandPolicy()

    assert policy.check("echo hello") is None


def test_path_qualified_command_word_is_denied():
    """A leading path is an identity change, not a synonym for the bare name.

    `os.path.basename` used to make `/tmp/probe/echo` pass as `echo`; the
    command word must be a bare allow-list token.
    """
    policy = CommandPolicy()

    assert policy.check("/bin/echo hello") is not None
    assert policy.check("/tmp/thera-probe/echo hi") is not None
    assert policy.check("thera-probe/echo hi") is not None


def test_assignment_shaped_argument_after_the_head_is_a_plain_argument():
    """Only words *before* the command word are assignments to bash.

    `echo A=1` prints `A=1`; it does not run `A=1`. Pinning this shows the
    grammar is "bare allowed head, then plain args" rather than "deny `=`".
    """
    policy = CommandPolicy()

    assert policy.check("echo FOO=bar") is None
    assert policy.check("ls -la /tmp") is None
    assert policy.check("printf %s one two three") is None


def test_denied_command_returns_an_actionable_reason():
    policy = CommandPolicy()

    denial = policy.check("rm -rf /")

    assert denial is not None
    assert "rm" in denial and "allow-list" in denial


def test_empty_and_whitespace_commands_are_denied():
    policy = CommandPolicy()

    assert policy.check("") is not None
    assert policy.check("   \t ") is not None


# --------------------------------------------------------------------------
# Shell syntax is rejected outright — no chaining, substitution or redirection
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "echo hi; rm -rf /",
        "echo hi && rm -rf /",
        "echo hi || rm -rf /",
        "echo hi | rm -rf /",
        "echo hi > /tmp/pwn",
        "echo hi >> /tmp/pwn",
        "cat < /etc/passwd",
        "echo $(id)",
        "echo `id`",
        "echo ${HOME}",
        "echo $HOME",
        "(echo hi)",
        "{ echo hi; }",
        "echo hi \\\n rm -rf /",
        "echo *.txt",
        "echo hi # comment",
    ],
)
def test_shell_metacharacters_are_denied(command):
    policy = CommandPolicy()

    assert policy.check(command) is not None


def test_unbalanced_quotes_are_denied():
    policy = CommandPolicy()

    denial = policy.check('echo "unterminated')

    assert denial is not None
    assert "quot" in denial.lower()


# --------------------------------------------------------------------------
# Assignment prefixes: `bash -c` treats NAME=value before the command word as
# an assignment and runs the *next* word. The policy therefore only recognises
# a bare allowed head; any assignment in head position is denied.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "X=/bin/echo id",
        "A=/echo rm -rf /",
        "PATH=/usr/bin/date date",
        '"X"=/bin/echo id',
        "X=1 Y=2 echo hi",
        "X=1 echo hi",
        "LD_PRELOAD=/tmp/evil.so echo hi",
    ],
)
def test_leading_assignment_prefixes_are_denied(command):
    policy = CommandPolicy()

    denial = policy.check(command)

    assert denial is not None


def test_assignment_denial_says_the_command_word_is_not_bare():
    policy = CommandPolicy()

    denial = policy.check("X=/bin/echo id")

    assert denial is not None
    assert "bare" in denial.lower() or "assignment" in denial.lower()


def test_bash_env_assignment_is_denied_like_any_other_assignment():
    assert CommandPolicy().check("BASH_ENV=/tmp/inject echo ok") is not None


# --------------------------------------------------------------------------
# Control characters: an embedded NUL cannot be passed to exec(2), and other
# non-printable bytes have no place in a single-command policy.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "echo hi\x00",
        "echo\x00hi",
        "echo hi\x01",
        "echo hi\x1b[31m",
        "echo hi\x7f",
        "echo\thi",
    ],
)
def test_control_characters_are_denied(command):
    policy = CommandPolicy()

    denial = policy.check(command)

    assert denial is not None
    assert "control" in denial.lower() or "printable" in denial.lower()


# --------------------------------------------------------------------------
# Injection
# --------------------------------------------------------------------------


def test_custom_allowlist_is_authoritative():
    policy = CommandPolicy(allowed={"echo"})

    assert policy.check("echo hi") is None
    assert policy.check("date") is not None


def test_non_string_allowlist_entries_are_constructor_misuse():
    with pytest.raises(ValueError):
        CommandPolicy(allowed={"echo", ""})

    with pytest.raises(ValueError):
        CommandPolicy(allowed={"echo", 7})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "entry",
    [
        "/bin/echo",  # path-qualified: can never match a bare head
        "sub/echo",   # relative path: same
        "ec\\ho",     # backslash: same
        "X=1",        # assignment: same
    ],
)
def test_dead_or_non_bare_allowlist_entries_are_constructor_misuse(entry):
    """Entries that can never match are silently dead config; fail loud."""
    with pytest.raises(ValueError, match="bare"):
        CommandPolicy(allowed={entry})


@pytest.mark.parametrize(
    "entry",
    [
        "sh",
        "bash",
        "env",
        "xargs",
        "python",
        "perl",
        "awk",
        "sed",
        "find",
        "xauth",
    ],
)
def test_interpreter_allowlist_entries_are_constructor_misuse(entry):
    """A head that takes further code text re-opens free-form execution."""
    with pytest.raises(ValueError, match="interpreter|forwarder"):
        CommandPolicy(allowed={entry})


def test_default_allowlist_constructs():
    """The shipped defaults must themselves satisfy the entry rules."""
    policy = CommandPolicy()

    assert policy.allowed == DEFAULT_BASH_ALLOWLIST


def test_benign_custom_allowlist_constructs():
    policy = CommandPolicy(allowed={"echo"})

    assert policy.check("echo hi") is None


def test_policy_allowed_property_is_a_frozenset():
    policy = CommandPolicy(allowed=["echo", "date"])

    assert policy.allowed == frozenset({"echo", "date"})
