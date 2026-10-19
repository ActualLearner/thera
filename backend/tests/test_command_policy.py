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


def test_absolute_path_resolves_to_basename_before_the_allowlist():
    policy = CommandPolicy()

    assert policy.check("/bin/echo hello") is None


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


def test_policy_allowed_property_is_a_frozenset():
    policy = CommandPolicy(allowed=["echo", "date"])

    assert policy.allowed == frozenset({"echo", "date"})
