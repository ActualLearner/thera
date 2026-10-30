# Thera UI — mockups (v3, implementation spec)

Static HTML on one shared stylesheet. **These six pages are the fidelity target**: the
shipped HUD is screenshot-compared against them at 1440×900 in both themes. There is no
build step and no external asset — the only requests are the two local files
`tokens.css` and `switcher.js`.

```bash
cd docs/design/mockups && python3 -m http.server 4173
# → http://127.0.0.1:4173/console.html
```

| File | Surface |
|---|---|
| `tokens.css` | Every colour, radius, shadow, type size, and shared component. Pages add layout only. |
| `switcher.js` | Mockup-only chrome: theme, nav state, dialogs, run cards, stop, queue, composer, search, scrollspy, chip preview. Not shipped as-is. |
| `console.html` | Transcript, run cards, stacked queue, composer |
| `memory.html` | Episode log + machine profile |
| `settings.html` | Provider legs + BYOK key management, voice, vision, machine risk, data paths |
| `first-run.html` | Three reversible choices before the first goal |
| `chip.html` | Ambient pill, four states, quick composer (review harness) |
| `index.html` | Redirect to the console |

The anti-AI-tell checklist this pass was designed against is
[`anti-ai-tells.md`](anti-ai-tells.md).

---

## 1. Shell

One layout for the whole product. There is no second navigation language.

- **Sidebar rail, 236px.** Brand mark, `Thera`, `0.4`; three workspace items; a compact
  provider block with live/fallback dots; footer with theme toggle and `local only`.
- **Nav is full-bleed.** Hover and active backgrounds run from the rail's left edge to
  its right edge. The active row also gets a 2px amber bar at `left: 0`. No inset
  rounded rectangle, no left/right gap. Measured at 1440×900: `left: 0`, `right: 1`
  (the 1px is the rail's own border).
- **Page head, 56px, fixed.** `h1` at 19px/600, an optional short inline sub (e.g.
  `Console · Today`), and status on the right. No eyebrow, no lede, no explanatory
  paragraph. The head never scrolls.
- **Body.** Only `.main-scroll` scrolls. The document itself is locked to the viewport:
  at 1440×900 every page measures `scrollHeight 900 / clientHeight 900`, so no page
  height shift from a scrollbar. The shell is flex-centred with 24px padding rather than
  margins — margin collapse was the old 24px overflow.
- **Fit rule.** If content fits, the region must not scroll. Memory and first-run
  measure 0px inner overflow. Settings scrolls because it is genuinely long.
- **Focus order.** Skip link → rail → head → body → dock. Nothing is reachable only by
  mouse.

The first-run page keeps the rail but swaps workspace nav for a three-step setup index
and pins its primary action to a dock outside the scroll area.

## 2. Tokens — Terminal Dusk

Defined once in `tokens.css`; pages never hardcode a colour.

| Role | Dark | Light | Use |
|---|---|---|---|
| `--bg` / `--bg-2` | `#141110` / `#0f0c0a` | `#f7f2e9` / `#e8e0d1` | app surface / desk behind it |
| `--surface` … `--surface-3` | `#1a1613` → `#2a231c` | `#fffdf8` → `#e8dfce` | cards, rows, wells |
| `--ink` / `--muted` / `--faint` | `#f0e8db` / `#a89e8c` / `#8a8071` | `#241f1a` / `#675d4f` / `#6f6557` | three text weights only |
| `--primary` | `#d9a44a` | `#8a5a10` | action, attention, listening |
| `--accent` | `#4fd1b0` | `#146b58` | success, execution, live legs |

- **Amber = something needs you or is hearing you.** Listening, partials, the active nav
  bar, disclosure, provider fallback, search highlights, the primary button.
- **Teal = something worked.** Succeeded turns, completed steps, live provider dots,
  running-with-no-risk. Never decorative.
- **No red.** Destructive is amber and two-step; queue removal is not destructive and is
  one click. Stopped/aborted states are neutral: `--faint` text, `--line-2` borders.
- Contrast measured on the real token pairs: faint 4.63–4.84:1 (dark), 5.12–5.62:1
  (light); muted 5.79–7.10:1; primary 5.30–8.38:1; accent 5.75–9.92:1. `--line-3` is for
  hairlines and glyphs, never body text.
- Type: **IBM Plex Sans** for prose, **IBM Plex Mono** for values. One ramp:
  19 (page `h1`) / 16 (dialog `h3`) / 14.5 (chat) / 13.5 (section `h2`, provider name) /
  13 (body, settings row) / 12.5 (buttons, secondary) / 11.5 (meta) / 10.5 (mono values).
- Radii 5 / 8 / 11 / 14 (composer) / 16 / 22. Hairlines are 1px `--line`.
- One elevation pair (`--shadow`, `--shadow-sm`) for the window and dialogs. Nothing
  else gets a shadow.

## 3. Component language

Shared, so the same thing looks the same on every page:

- `.status` — head status. `live` teal, `attention` amber, `working` teal dot, default
  faint.
- `.tag` — inline verdict, mono 10px. `ok` teal, `warn` amber, `stop` neutral. Never a
  tag with no textual label.
- `.btn` / `.btn-primary` / `.btn-ghost` / `.btn-sm` / `.icon-btn` — 32px tall, 26px for
  `.btn-sm`; disabled at 42% opacity, never hidden.
- `.input` — 36px well, amber focus ring; search uses an inside-left icon.
- `.card` + `.card-head`; `.section` with a plain title. No numbered section labels.
- `.switch` — 36×21, amber when on, focus ring on the track, 40% when disabled.
- `dialog` — 460px, `margin: auto` (the global margin reset removed UA centering),
  blurred scrim, amber primary on the right.
- `.kbd` — only for shortcuts that actually ship (`Ctrl+Space`, `Esc`, `Enter`).

## 4. Page commitments

### Console — the transcript

The chat is not a messenger. It is an agent transcript, modelled on CLI agents and
Warp-style blocks:

- **Prompt line.** `❯` in amber mono, then the sentence in 14.5px ink. No bubble, no
  avatar, no tail, no right alignment.
- **Output hangs under the prompt**, indented 23px (the width of the glyph + gap). Run
  card, reply, outcome, and hint all share that spine.
- **Turns are separated by a hairline**, not by whitespace alone. The first turn has no
  rule above it.
- **Run card, collapsed by default.** Status glyph, `Ran 3 steps`, real duration,
  chevron. Expanded: one row per step — mark, tool name, args, duration. Steps are real
  binaries (`xdg-open`, `xdotool`, `wmctrl`, `gsettings`, `memory_search`).
- **Steer** is an inline amber-ruled block inside the run it interrupted, naming the
  sentence and the classifier leg (`Groq fallback`).
- **Stopped** is neutral, names the missing capability, and says nothing ran:
  “No installed app or binary on this machine can send mail.”
- **Aborted** says `Stopped by you · 2 of 4 steps`; unrun steps are dimmed and say
  `not run`.
- **Running** says `Running · step 3 of 3`, `started 09:51:58`, with Stop on the card.
  No elapsed time is invented while it runs.
- **Partial** is an amber prompt line with a caret and the note `partial · sentence not
  final`. Nothing acts on it.
- **The transcript opens on the live turn**, not on old history. The top edge fades only
  when the region is actually scrolled.
- **Queue** is a compact stack above the composer: `Queued 5` + `runs after this turn`,
  one line per goal, one-click `×`. It hides at zero. No right rail, no numbered cards,
  no FIFO vocabulary.
- **The queue is capped, not unbounded.** Three rows (102px), then the list scrolls
  inside itself. The transcript never loses its space to a growing queue. The count in
  the header is the true total.
- **Interrupt contract.** When a turn is running, the queue footer says
  `Alt+M interrupts and sends the first goal now`. It is the only keyboard hint in the
  dock besides `Enter`, and it disappears when the turn is idle.
- **Composer** is one 14px-radius card: auto-growing textarea (max 132px), mic toggle,
  the live STT leg (`nova-3`), and one primary action whose label follows the run:
  **`Queue`** while a turn is running, **`Send`** when idle. The placeholder and the
  `Enter` hint follow the same state (`Queue a goal for after this turn…` / `Type a
  goal…`; `to queue` / `to send`). A control never says Send while it queues.

### Memory — the log

- Day groups, 44px time column, one-line quote with amber `mark` highlights.
- Search filters live, updates the count (`N episodes`), hides empty day groups, and
  shows a designed no-results block with a clear action. No fake search button.
- Episode dialog: time, quote, verdict tag, plain-language detail, the real action list,
  and the store path. No delete affordance — the log is append-only and the UI says so.
- Right column: machine profile (session, app count, PATH count, projects) with rescan;
  store size and path; a neutral “never sent raw” block.
- Empty store: one line, “Turns appear here after the first goal.” No placeholder rows.

### Settings — the truth

- Providers are three rows, each naming its env var, its real state (`live`,
  `fallback`), and what it does. A missing key is never shown as live.
- Keys are bring-your-own and managed in place — see **Keys** below.
- Copy buttons copy the real path, confirm in place for 1.6s, and say `Copy failed` if
  the clipboard is blocked.
- **Voice capture** is the only capture switch. Input mode and voice verbosity are
  tagged `stored · not wired` — the values persist, nothing consumes them yet.
- **Vision** has a disclosure dialog before enable (and a link to preview it). The copy
  states what leaves the machine, that frames are not stored, and that nothing is
  captured without a planner leg.
- Machine-risk flags (`prewarm_cdp`, `native_x11`) are off by default and explain the
  fallback in their own copy.
- A sticky section index tracks the section in view on ≥1080px.
- Footnotes survive only where they state a consequence the user cannot see: env keys,
  corrupt settings.

### First run — three decisions

- Voice (off by default, waveform flat at rest), episode memory (path, append-only tag),
  providers (three rows, real states).
- Keyless state is designed explicitly: typed goals still flow, every one ends
  `stopped` with the planner reason named, voice stays off, no transcript invented.
- Primary CTA is pinned in a dock outside the scroll: `Start with the console →`,
  secondary `Open Settings`, shortcut hints at the right.

### Chip — the ambient surface

- Four states, one at a time: **idle** (faint, no label), **listening** (amber, pulsing
  dot + equalizer), **executing** (teal, spinner, `working`), **with goal** (teal,
  spinner, ellipsised goal). Footprint stays under 10% of screen.
- Colours mean exactly one thing each; the review panel states the key.
- Quick composer expands above the pill: mic, input, send, `Enter` sends, `Esc`
  collapses, `Ctrl+Space` toggles.
- The mockup shows the chip over an inert faux editor so the ambient scale is honest;
  the real surface floats over the user's desktop.

## 5. Honesty rules (apply to every page)

1. No fabricated transcript, label, confidence, duration, or success.
2. Every degraded state names the missing thing and the consequence.
3. Placeholders are visibly provisional and never actioned.
4. No shortcut hint, icon, or button that does not ship.
5. Queue removal is one click because it is reversible; anything destructive is amber
   and two-step.
6. Numbers shown are counts of real records (`N in store`, `N episodes`), never
   estimates.
7. Mockup sample data is the user's own machine. The degraded variant is specified on
   the same page, not hidden in a doc.

### Keys — bring your own

Three keys, one per leg. A leg never borrows another leg's key.

- **Storage.** `~/.thera/keys.json`, mode `0600`, atomic write. Never in
  `settings.json`, never in the log, never rendered back in full.
- **Precedence.** Shell export beats the stored key. The row shows the source
  (`environment` / `key file` / `absent`) so a stale export cannot silently shadow a
  stored key. There is no `.env` loader and no keyring dependency.
- **A key is not live until a probe says so.** States: `live`, `fallback` (the leg
  works but is not the preferred provider), `testing…`, `rejected` (the provider's
  error is named), `absent` (the consequence is named). No green badge on paste.
- **Each row:** masked last-4 (`••••••••7f2a`), source, last probe time, then `Test`,
  `Replace`, `Remove`. `Remove` is amber, two-step, and names the consequence; it is
  the only destructive control on the page.
- **Three places agree.** The head status (`3 legs up`), the rail block, and the key
  count in Data are all driven by the same state. Removing a key updates all three.
- **First run** offers one `Connect` per leg and says plainly that skipping still runs
  typed goals — each one ending `stopped` with the missing leg named.
- **Deliberately absent:** provider base-URL editing (the planner needs tool-calling and
  the classifier a strict schema; BYOP is a later, labelled capability).

## 6. States to implement

- **Console**: listening/partial, executing, succeeded, stopped, aborted, steer; run
  collapsed/expanded; queue filled / overflowing / empty; composer running (`Queue`) and
  idle (`Send`); composer focus and grow; top fade; narrow reflow at 1000/760.
- **Memory**: populated, filtered, no results, empty store, dialog open/close;
  rescanning.
- **Settings**: 3 legs up / one fallback / all absent; key testing → live → rejected →
  absent; connect / replace / remove dialogs; copy success and failure; vision dialog
  open/close; disabled switch; corrupt-settings footnote; scrollspy active.
- **First run**: voice off/on (waveform + disclosure line), keyless, all legs up.
- **Chip**: four states, composer open/closed, hover/focus/press, reduced motion.
- **All**: light + dark, skip link, `:focus-visible`, keyboard-only traversal, reduced
  motion (state cues remain, ambient motion stops).

## 7. Review hooks

`switcher.js` accepts URL params so any state can be screenshotted without clicking:

```
console.html?theme=light
console.html?scroll=top          # skip the auto-scroll to the live turn
console.html?state=idle          # stopped turn + idle composer (Send)
settings.html?scroll=providers   # land on the key rows
settings.html?keys=absent        # all three legs down
settings.html?keys=rejected      # one key rejected, 2 legs up
settings.html?key=connect        # connect dialog, from the absent state
settings.html?key=remove         # remove confirmation
chip.html?state=idle|listening|executing|goal
chip.html?composer=open
```

Theme is persisted in `localStorage` under `thera-mock-theme`; the param wins for that
load. These hooks are review-only and must not be copied into `src/hud/`.

## 8. Verification status

- All six pages return 200 from `127.0.0.1:4173`; HTML tag balance checked per page;
  `node --check switcher.js` clean.
- Document height at 1440×900: 900/900 on every page. Inner overflow: console chat and
  settings scroll by design; memory and first-run 0px.
- **91 scripted interaction checks pass** (55 core + 36 BYOK): run expand/collapse,
  stop → aborted, queue removal and empty hide, composer queue + clear, theme toggle,
  search filter/no-results/clear, episode dialog, vision gate confirm, TOC scrollspy,
  chip state + composer, queue cap and overflow, Queue/Send mode, Alt+M interrupt, plus
  key test/replace/remove/reconnect, dialog titles and
  consequences, mask tails, key count, head/rail agreement (up / fallback / rejected /
  absent), and per-page layout at 1440×900.
- Screenshotted headlessly at 1440×900 in dark and light, plus 900×800 and 420×900
  reflows (`/tmp/thera-shots/`).
- The checks are reproducible: `_test.html` (core) and `_test_byok.html` (keys) run the
  assertions in a headless browser and print PASS/FAIL. They are review harnesses, not
  product files.
- Contrast measured from the shipped token pairs (see §2).
- Known intentional gaps: no delete affordance (append-only store), `stored · not wired`
  settings, no TTS — each is labelled in the UI rather than mocked as working.

## 9. Implementation notes

- Port `tokens.css` into `src/hud/` essentially verbatim; layout CSS stays per view.
- Use the same DOM order and class names where possible so screenshot diffs are
  meaningful.
- Icons are 16px stroke 1.4 inline SVG (no icon font, no external requests).
- Dialogs use native `<dialog>` + `showModal()`; restore focus to the trigger.
- Breakpoints: 1240 (tighten columns), 1080/1040 (drop right column), 1000 (rail
  collapses to icons), 900, 760 (rail becomes a top bar; the document scrolls again).
- At ≤760 the shell stops flex-centring. A centred flex item taller than the viewport
  clips its own top.
