"""PreToolUse guard for the commands that have no undo here.

It stops accidents, not attackers: it reads the command line, so anything that
hides a command (a script, `eval`) gets past it.
"""

import json
import re
import shlex
import subprocess
import sys

STASH = (
    "The stash is shared by every worktree of this repo, so a bare stash or pop can "
    "take another session's work. Commit instead: git commit -am 'wip'."
)
DISCARD = (
    "This would discard uncommitted work in the main checkout, which belongs to the "
    "user. Work in .claude/worktrees/<slug>, or ask first."
)
DESKTOP = (
    "Thera sends real keys, clicks and window changes. Run it on a virtual display: "
    "scripts/virtual-desktop <command>."
)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE)
#: Programs that act on whatever display they find.
APP_COMMANDS = re.compile(
    r"(^|/)(thera|thera-backend)$|^thera_backend\.py$|(^|/)thera_backend\.py$"
)


def split_commands(line: str) -> list[list[str]]:
    """Split a shell line into simple commands. Quoted text stays one word."""
    lexer = shlex.shlex(HEREDOC.sub(" ", line), posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    commands: list[list[str]] = [[]]
    for token in lexer:
        if set(token) <= set(";&|()\n"):
            commands.append([])
        else:
            commands[-1].append(token)
    return [command for command in commands if command]


def is_dirty_main_checkout(path: str) -> bool:
    """True in the primary checkout (not a linked worktree) with local changes."""

    def git(*args: str) -> str:
        result = subprocess.run(
            ["git", "-C", path, *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return result.stdout.strip()

    git_dir = git("rev-parse", "--absolute-git-dir")
    if not git_dir or "/worktrees/" in git_dir:
        return False
    return bool(git("status", "--porcelain"))


def discards_changes(args: list[str]) -> bool:
    command, rest = args[0], args[1:]
    if command == "reset":
        return "--hard" in rest
    if command == "clean":
        return any(re.fullmatch(r"-\w*f\w*|--force", arg) for arg in rest)
    if command == "checkout":
        return "--" in rest or "." in rest or "-f" in rest or "--force" in rest
    if command == "restore":
        return "--staged" not in rest or "--worktree" in rest
    if command == "switch":
        return "-f" in rest or "--discard-changes" in rest
    return False


def is_unsafe_stash(args: list[str]) -> bool:
    action = args[1] if len(args) > 1 else "push"
    if action in {"list", "show", "apply", "create", "branch"}:
        return False
    if action in {"push", "save"}:
        return not any(arg in {"-m", "--message"} for arg in args)
    return action != "drop" or len(args) < 3


def starts_app(words: list[str]) -> bool:
    if words[:3] in (["npm", "run", "tauri"], ["npx", "tauri", "dev"]):
        return "build" not in words
    if words[0] == "cargo" and "run" in words[1:3]:
        return True
    if words[-2:] == ["-m", "thera"]:
        return True
    return any(APP_COMMANDS.search(word) for word in words[:4] if not word.startswith("-"))


def check(line: str, cwd: str, dirty_main=is_dirty_main_checkout) -> str | None:
    """Return why the command is refused, or None."""
    try:
        commands = split_commands(line)
    except ValueError:  # unbalanced quotes: let the shell report it
        return None
    for words in commands:
        while words and re.fullmatch(r"\w+=.*|rtk|sudo|command|timeout|nice|\d+", words[0]):
            words = words[1:]
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cwd = words[1] if words[1].startswith("/") else f"{cwd}/{words[1]}"
        elif words[0] == "git":
            path, args = cwd, words[1:]
            while len(args) > 1 and args[0] in {"-C", "-c"}:
                if args[0] == "-C":
                    path = args[1] if args[1].startswith("/") else f"{path}/{args[1]}"
                args = args[2:]
            if args and args[0] == "stash" and is_unsafe_stash(args):
                return STASH
            if args and discards_changes(args) and dirty_main(path):
                return DISCARD
        elif words[0] in {"npm", "npx", "cargo", "python", "python3", "uv"} or APP_COMMANDS.search(
            words[0]
        ):
            if starts_app(words):
                return DESKTOP
    return None


def main() -> None:
    event = json.load(sys.stdin)
    line = event.get("tool_input", {}).get("command", "")
    reason = check(line, event.get("cwd", "."))
    if reason:
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            sys.stdout,
        )


if __name__ == "__main__":
    main()
