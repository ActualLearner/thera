#!/usr/bin/env bash
# Format a file right after an edit, so checks never fail on formatting. Sorts Python
# imports but leaves unused ones: the next edit may be about to use them.
file=$(jq -r '.tool_input.file_path // empty')
root=$(git -C "$(dirname "$file")" rev-parse --show-toplevel 2>/dev/null) || exit 0
export PATH="$HOME/.cargo/bin:$PATH"
case "$file" in
  *.py)
    ruff="$root/backend/.venv/bin/ruff"
    [ -x "$ruff" ] || exit 0
    "$ruff" check --quiet --select I --fix --force-exclude "$file" >/dev/null 2>&1
    "$ruff" format --quiet --force-exclude "$file" >/dev/null 2>&1
    ;;
  *.rs) rustfmt --edition 2021 "$file" >/dev/null 2>&1 ;;
  *.js | *.mjs | *.css | *.html | *.json)
    prettier="$root/node_modules/.bin/prettier"
    [ -x "$prettier" ] && (cd "$root" && "$prettier" --log-level silent --write "$file") >/dev/null 2>&1
    ;;
esac
exit 0
