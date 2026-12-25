"""Run with: python3 -m unittest discover .claude/hooks (part of scripts/check lint)."""

import unittest

from guard import DESKTOP, DISCARD, STASH, check


class GuardTests(unittest.TestCase):
    def check(self, line, dirty=True):
        return check(line, "/repo", dirty_main=lambda path: dirty)

    def test_unsafe_stash_is_refused(self):
        for line in (
            "git stash",
            "git stash pop",
            "git -C /repo stash push",
            "ls && rtk git stash",
            "git stash clear",
            "true\ngit stash",
        ):
            self.assertEqual(self.check(line), STASH, line)

    def test_named_and_read_only_stash_is_allowed(self):
        for line in ("git stash list", "git stash push -u -m tag", "git stash apply abc123"):
            self.assertIsNone(self.check(line), line)

    def test_discarding_a_dirty_main_checkout_is_refused(self):
        for line in (
            "git reset --hard origin/main",
            "git clean -fd",
            "git checkout -- .",
            "git restore src/a.py",
            "cd sub; git reset --hard",
            "(git reset --hard)",
        ):
            self.assertEqual(self.check(line), DISCARD, line)
            self.assertIsNone(self.check(line, dirty=False), line)

    def test_directory_follows_cd_and_dash_c(self):
        seen = []
        check("cd /a && git -C b reset --hard", "/repo", lambda path: seen.append(path))
        self.assertEqual(seen, ["/a/b"])

    def test_starting_thera_needs_the_virtual_desktop(self):
        for line in (
            "npm run tauri dev",
            "npx tauri dev",
            "src-tauri/target/debug/thera",
            "THERA_HOME=/tmp/x timeout 5 ./target/release/thera",
            "cargo run",
            "scripts/dev",
            "./release/Thera_1.0.0_amd64.AppImage --hidden",
            "python -m thera",
            "uv run --project backend python -m thera",
        ):
            self.assertEqual(self.check(line), DESKTOP, line)
            self.assertIsNone(self.check(f"scripts/virtual-desktop {line}"), line)

    def test_ordinary_commands_are_allowed(self):
        for line in (
            "git reset HEAD~1",
            "git restore --staged a.py",
            "git commit -m 'stop using git stash; git reset --hard; npm run tauri dev'",
            "cat > note.md <<'EOF'\ngit stash\ngit reset --hard\nEOF",
            "npm run tauri build",
            "cargo test",
            "ls backend/thera",
            "python -m pytest backend/tests",
            "echo 'oops",
        ):
            self.assertIsNone(self.check(line), line)


if __name__ == "__main__":
    unittest.main()
