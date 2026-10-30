# 25: Memory — episode log, search, profile

**Status:** in progress — ready for review (ticket-25-memory → integration/hud-v3)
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

## What shipped

**Data path (backend owns the store).**

- `backend/thera/queue/deferred.py` — `EpisodesCommand` (`{"type":"episodes",
  "limit":N}`), its `parse_sidecar_command` case (limit 1..1000, default 200,
  a malformed limit is a labelled invalid line), and the queue-FSM rejection
  (it is a composition command, not a queue command).
- `backend/thera/memory/episodes.py` — `EpisodeStore.stats()`: path, bytes,
  real row count, `readable`, and a reason. A corrupt/unopenable store reports
  `count=None` + `readable=False`, never a fabricated zero. `recent_page()`
  returns the newest page plus the number of rows the store wrote but could
  not reconstruct (`skipped`); `None` means the page read itself failed.
  `recent()` delegates to it, so the search service is unchanged.
- `backend/thera/composition.py` — `EpisodesListed` (with `skipped`) /
  `EpisodesUnavailable`, `memory_frame(store, profile, limit)`,
  `_episode_frame` (timestamp, transcript, confidence, rationale, steps,
  results with derived `ok`), `_machine_summary` (counts and the real home
  from the boot profile), and `CompositionApp.episodes(limit)` which writes
  the frame and returns the outcome. `boot()` wires the real store, boot
  profile and `wire.write_frame`.
- `src-tauri/src/ipc.rs` — `BackendCommand::Episodes { limit }`,
  `MemoryFrame` (opaque relay, like `ChatFrame`), `MEMORY_EVENT_CHANNEL`, and
  the `BackendFrame::Memory` arm.
- `src-tauri/src/sidecar.rs` / `lib.rs` — `memory_episodes(limit)` command
  behind the same `invoke_guard` as `hud_invoke` (no supervisor / dead sidecar
  is an honest error), and the `memory-event` relay.

**Frontend (`src/hud/`).**

- `memory-view.js` (new, pure) — `episodeTime`, `dayKey`, `dayLabel`,
  `groupEpisodes`, `filterEpisodes`, `highlightSegments`, `quoteOf`,
  `episodeOutcome`, `episodeMeta`, `episodeSteps`, `formatBytes`,
  `machineFacts`, `memorySummary`, `unavailableState`.
- `memory.html` + `memory.css` + `memory.js` (new) — the same 236px sidebar
  and 56px head; day groups, 44px time column, amber `mark` highlights, live
  search count, hidden empty groups, designed no-results block with clear,
  episode dialog (time, quote, derived outcome, detail, rationale, real action
  list, store path, recorded confidence), right-column machine/store facts and
  the neutral "never sent raw" block.
- `memory-demo.js` (new) — the `?demo=1` canned frame. Real mode never
  substitutes it.
- `index.html` / `memory.html` — the Memory row (active on Memory), Console
  links back. Settings stays absent until ticket 26.
- Tests: `test/memory-view.test.mjs` (pure model) and `test/memory.test.mjs`
  (render, live filter, no-results + clear, dialog, empty vs unavailable,
  missing bridge, rejected query, demo, theme).

## Honest deviations

- **The tag is derived from the recorded step results, not a verdict.** The
  frozen `Episode` contract stores `timestamp`, `transcript`,
  `action_sequence` and `results` — there is no turn verdict and no elapsed
  time. A row therefore says `all ok`, `exit N`, `partial`, `not run`,
  `no actions`, `outcome unavailable`, or `failed` (a recorded `ok: false`
  with no usable exit code, including `exit 0` with a reason), and the dialog
  explains exactly what the results show. It never prints `succeeded`,
  `aborted by you`, or a duration.
- **Rescan is not wired.** The mockup's machine-profile Rescan needs a profile
  rescan command that does not exist yet. The card shows the boot profile and
  says so; no dead button is rendered.
- **The full log is paged.** The HUD asks for 200 rows (the backend caps at
  1000). When the store holds more, the store card says `Showing the newest
  200` and the head status keeps the full count.
- **Unavailable ≠ empty.** An unreadable store, a missing bridge, or a
  rejected query shows `Memory is unavailable` with the reason. A readable
  store whose fetched rows all failed to decode shows `Some episodes could not
  be read.` with the real store count; it never claims the log is empty. Only
  a readable store with zero rows shows "Turns appear here after the first
  goal."

## Deferred (named, not hidden)

- **Settings row / provider block.** Ticket 26 (BYOK surface).
- **Machine-profile Rescan.** Needs a profile rescan command; the machine card
  names the gap today.
- **Search over step args/tools.** Search matches the stored transcript only,
  which is what the page promises ("Only turns you actually took are
  searchable"). A tool/args search can come with the recall surface.
