# 25: Memory — episode log, search, profile

**Status:** backlog — after 24
**Blocked by:** 24 (shell + tokens)
**Source:** approved `docs/design/mockups/memory.html`, README §4 Memory.

## What to build

- New `memory.html` + `memory.js` in the same shell. Day groups, 44px time
  column, quote with amber mark highlights, verdict tag.
- Live search filters rows and updates `N episodes`; empty groups hide; a
  designed no-results block with clear. No fake search button.
- Episode dialog: time, quote, verdict, detail, real action list, store path.
  No delete affordance (append-only).
- Right column: machine profile (session, app count, PATH count, projects),
  store size/path, neutral "never sent raw" block.
- Data source: the HUD's `chat` records are not the episode store. Read
  `~/.thera/memory/episodes.db` through a new shell command (read-only) or the
  existing backend query path; do not fabricate rows. If the store is absent,
  the empty state says so.
- Sidebar gains the Memory row.

## Acceptance criteria

- Search/filter/dialog/empty state covered by node tests (pure view model) and
  a headless interaction pass.
- No fabricated episode; an unavailable store is labelled, not filled.
- Screenshot parity at 1280×860 dark + light; document 900/900 equivalent
  (no page scroll; the log region scrolls).
