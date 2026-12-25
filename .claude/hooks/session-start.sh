#!/usr/bin/env bash
# Tell the agent when the checkout it is about to read is stale or was never set up.
# Silent when all is well.
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
timeout 8 git fetch --quiet origin main 2>/dev/null
behind=$(git rev-list --count HEAD..origin/main 2>/dev/null || echo 0)
if [ "$behind" -ge 5 ]; then
  echo "This checkout ($(git branch --show-current)) is $behind commits behind origin/main, so its AGENTS.md, docs and code are out of date."
  echo "For new work: git worktree add -b <type>/<slug> .claude/worktrees/<slug> origin/main, then run scripts/setup there and read that AGENTS.md."
fi
{ [ -x backend/.venv/bin/ruff ] && [ -d node_modules ]; } || echo "This checkout is not set up yet: run scripts/setup before scripts/check."
exit 0
