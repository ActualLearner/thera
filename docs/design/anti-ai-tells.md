# AI tells in interface design — the list we design against

This is a working checklist, not a rulebook. Every item is something that makes a
screen read as *generated* rather than *designed*: a default nobody chose, repeated
because the model saw it in training data. Some are fine in isolation. The tell is
the pattern — the same move on every page, in every product, with no reason.

Status column: **gone** = removed from v3 · **kept** = deliberate, with a reason ·
**n/a** = does not apply to a local desktop HUD.

Sources are listed at the end. The short version: real products are uneven. They
have one strong idea and a lot of boring, functional decisions around it. AI design
is uniformly decorated and uniformly explained.

---

## 1. Page structure

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 1 | Eyebrow label above every heading (`WORKSPACE`, `SETTINGS`, `01 —`) | The model adds a category line because it has no hierarchy to express. Real pages let the `h1` do the work. | gone |
| 2 | A lede paragraph under every page title explaining what the page is | Restates the heading. A settings page does not need to be introduced. | gone |
| 3 | Every page opening with the same hero: title, subtitle, two buttons | Pages are not landing pages. Settings, logs, and chat have different jobs. | gone |
| 4 | A "Getting started" card on every surface | Filler that pushes real content down. | gone |
| 5 | Numbered section labels (`01`, `02`, `03`) on ordinary pages | Numbers imply sequence. Settings sections are not steps. Only the first-run wizard keeps them, because it is a sequence. | kept (wizard only) |
| 6 | A right rail on every page because one page needed one | Rails are a layout answer, not a decoration. Console has no rail; Memory uses one for store facts. | gone |
| 7 | Identical 24px gutters and 32px section spacing everywhere | Uniform spacing is the absence of grouping. Related things should be closer than unrelated things. | fixed |
| 8 | A card around every group, including single rows | Cards are for separable objects. A lone setting is a row, not a card. | fixed |
| 9 | A summary strip at the top with four invented metrics | Dashboards earn metrics; settings pages do not. | gone |
| 10 | A "What's new" banner | Product marketing inside the product. | n/a |
| 11 | Empty states that are a centred illustration + two lines + a CTA | Fine once. On every list it becomes wallpaper. Queue empty state is a single line. | fixed |
| 12 | Page height changes when a scrollbar appears | Reserved gutter or `overflow: hidden` on the shell. v3 locks the document and scrolls one region. | fixed |
| 13 | Content that scrolls when it already fits | A page that scrolls 8px is a bug the user can feel. Memory and first-run measure 0 overflow at 1440×900. | fixed |
| 14 | Sticky headers that duplicate the page title | One title, one place. | gone |
| 15 | Breadcrumbs on a three-page app | Invented depth. | gone |

## 2. Typography

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 16 | Inter (or the current default) for everything | The safest possible choice; says nothing about the product. | gone — IBM Plex Sans/Mono |
| 17 | A display font for headings and a different sans for body | Two personalities, no reason. | gone |
| 18 | Tiny uppercase mono labels with 0.12em tracking above every block | The "technical" costume. It decorates instead of labelling. | mostly gone |
| 19 | Six or more text sizes on one screen | Hierarchy by increments. v3 uses one ramp with a reason for each step. | fixed |
| 20 | `letter-spacing: -0.03em` on every heading | A trend applied as a default. | fixed |
| 21 | Gradient text on the product name or a key number | Decoration competing with content. | gone |
| 22 | Em dashes and "—" as the only punctuation in body copy | A known model tell in prose. The UI uses full stops and commas. | fixed |
| 23 | Title Case In Every Label | Reads like a template. Sentence case for prose, caps only for real tags. | fixed |
| 24 | Placeholder copy that explains the feature ("Search episodes — try 'night light' or 'flights'") | The placeholder becomes documentation. v3: `Search episodes`. | fixed |
| 25 | Body text at 16px/1.8 with 80ch measure on a dense tool | Web-article rhythm in a desktop tool. v3 uses 14px/1.55 and 65–75ch. | fixed |
| 26 | All-caps button labels | Shouting. | gone |
| 27 | Font weights 300/800 for "elegance" | Thin text is unreadable at 12px; heavy text is loud. v3 uses 400/500/600. | fixed |
| 28 | Monospace used for decoration rather than data | Mono means "this is a value": paths, args, durations, keys. | fixed |

## 3. Colour and surface

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 29 | Purple-to-blue gradient as the primary brand | The single most recognisable AI palette. | gone — amber/teal on warm charcoal |
| 30 | A gradient on every button, card, and heading | If everything glows, nothing is emphasised. | gone |
| 31 | Glassmorphism (`backdrop-filter: blur`) on ordinary cards | Expensive-looking, low-contrast, and usually hiding a weak layout. Kept only on the floating chip review panel. | kept (chip only) |
| 32 | Neon glow / box-shadow around "active" elements | Glow is not a state. v3 uses a 2px amber rule and a dot. | fixed |
| 33 | A different accent colour per section | Colour stops meaning anything. Two colours, two meanings. | fixed |
| 34 | Red for anything that is not an error | Destructive is amber and two-step; stopped is neutral. | fixed |
| 35 | Pure black `#000` and pure white `#fff` | Harsh on real displays. Warm charcoal and warm paper. | fixed |
| 36 | Low-contrast grey text as a "muted" style (below 4.5:1) | Looks refined in a mockup, unreadable on a laptop. | fixed |
| 37 | A background grid or dot pattern on every page | A texture used because the layout is empty. v3 has one desk texture outside the app window, not inside it. | kept (desk only) |
| 38 | Radial "spotlight" behind the hero | Decoration standing in for composition. | gone |
| 39 | Rounded corners at 24px+ on everything | The "friendly AI" default. v3 uses 5/8/11/16 and 14 for the composer. | fixed |
| 40 | Pill-shaped every button | Pills are for filters and tags, not primary actions. | fixed |
| 41 | A shadow on every card | Elevation should be rare. One shadow pair for dialogs and the window. | fixed |
| 42 | Gradient borders | A 2025 trend with no semantic value. | gone |
| 43 | Status dots with a coloured halo on every row | Halo = live. Used only for live/working dots. | fixed |
| 44 | Colour as the only carrier of state | Every dot has a text label next to it. | fixed |

## 4. Components

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 45 | Lucide icon in a tinted rounded square, repeated for every feature | The "feature grid" template. Icons here are inline 16px strokes, no containers. | gone |
| 46 | Emoji as interface icons (✨, 🚀, 🔒) | Platform-dependent, unserious, and a known tell. | gone |
| 47 | A sparkle icon on anything AI | Says "magic" instead of saying what happens. | gone |
| 48 | Identical 40px inputs with a 12px radius and a blue focus ring | The default form kit. v3 uses a 36px well with an amber ring. | fixed |
| 49 | Toggles that animate a gradient track | State is the point, not the animation. | fixed |
| 50 | A "Cancel / Confirm" pair on every dialog, including non-destructive ones | Ceremony. Queue removal is one click because it is reversible. | fixed |
| 51 | Destructive actions in red with a trash icon | Colour is not the only warning; the copy names the consequence. | n/a (no delete) |
| 52 | Toast notifications for every action | Toasts hide state. Copy confirms in place; queue count updates in place. | gone |
| 53 | A modal for something that fits inline | Dialogs are for disclosure and detail. | fixed |
| 54 | Fake tabs that all render the same panel | A tab is a promise. Only real sections are tabs. | n/a |
| 55 | A search field with a fake "Search" button | Search is live or it is not search. | fixed |
| 56 | Skeleton shimmer on every load | Motion where a static "loading" line would be honest. | n/a |
| 57 | A progress ring for an unknown-duration task | Invents progress. Running turns say `step 3 of 3` and `started HH:MM:SS`. | fixed |
| 58 | Keyboard hints on every control | Hints are promises. v3 shows only `Enter`, `Esc`, `Ctrl+Space`, all of which work. | fixed |
| 59 | Disabled controls hidden instead of dimmed | The user cannot tell whether the feature exists. v3 dims to 42%. | fixed |
| 60 | Icon-only buttons with no accessible name | A real defect, and common in generated UI. | fixed |
| 61 | A "Copy" button that does not say what it copied | `Copy export` / `Copy path`, with the exact value. | fixed |
| 62 | A settings row whose value is editable but has no save affordance | Ambiguous state. Stored values are shown read-only and labelled `stored · not wired`. | fixed |

## 5. Motion

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 63 | Fade-up on every section as it scrolls into view | Motion as default. v3 animates only the first paint of a turn. | fixed |
| 64 | Hover lift (`translateY(-2px)`) on every card | Suggests clickability that may not exist. | gone |
| 65 | Animated gradient blobs in the background | Pure decoration, expensive, distracting. | gone |
| 66 | A pulsing glow on the primary button | Attention without a reason. | gone |
| 67 | A typewriter effect on assistant text | Delays reading and fakes streaming. | gone |
| 68 | Confetti / success burst | Noise for a routine action. | gone |
| 69 | Motion that ignores `prefers-reduced-motion` | Accessibility defect. v3 disables all of it. | fixed |
| 70 | A spinner for a state that has a name | `running` with a step count is more informative than a spinner alone. | fixed |

## 6. Copy and content

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 71 | "Seamless", "effortless", "supercharge", "unlock" | Adjectives instead of facts. | gone |
| 72 | "Built for the future of work" | Says nothing. | gone |
| 73 | Fake testimonials with invented names and logos | Fabrication. Never in a product surface. | gone |
| 74 | "Trusted by 10,000+ teams" with no source | A number nobody measured. | gone |
| 75 | A stats row (99.9%, 10x, 24/7) | Metrics as decoration. | gone |
| 76 | "AI-powered" as a feature | The product is the feature. | gone |
| 77 | Exclamation marks in system copy | False enthusiasm. | gone |
| 78 | "Oops! Something went wrong" | Hides the cause. v3 names the missing capability and the consequence. | fixed |
| 79 | "Please" in every error | Politeness is not information. | gone |
| 80 | Explaining a control under the control ("This setting controls…") | Restates the label. Keep only consequences the user cannot see. | fixed |
| 81 | A footnote on every section | Footnotes are for exceptions, not for a second paragraph. | fixed |
| 82 | Placeholder data that looks real (a person's name, a company) | Confuses mockup with product. Sample data here is the user's own machine. | fixed |
| 83 | "Coming soon" on shipped surfaces | A promise with no date. Either it exists or it is labelled absent. | gone |
| 84 | Lorem ipsum | Never. | gone |
| 85 | A version number in the hero | `0.4` in the rail is enough. | fixed |

## 7. Chat and agent surfaces (the hard ones)

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 86 | The ChatGPT layout: centred logo, "How can I help you today?", suggestion chips | The most copied screen in software. | gone |
| 87 | SMS bubbles with avatars for both sides | A chat app metaphor pasted onto a tool. v3 is a transcript: `❯` prompt line, output indented under it. | fixed |
| 88 | A bubble tail / asymmetric corner on the last message | Decoration with no information. | gone |
| 89 | Gradient user bubbles | Emphasis by colour instead of position. | gone |
| 90 | A model selector in the header | The user picked a product, not a model. The leg is named where it matters. | gone |
| 91 | "Regenerate" and thumbs up/down under every reply | Feedback theatre. | gone |
| 92 | A token counter / cost meter in the composer | Vanity metric. | gone |
| 93 | "Thera is typing…" dots | Fakes an unknown state. v3 shows the real step and `running`. | gone |
| 94 | A stop button far from the composer | Stop must be where the eye already is: on the running turn and in the dock. | fixed |
| 95 | A queued message rendered as a separate right-hand panel | Agent tools stack queued messages above the composer, in order, where the next message will go. | fixed |
| 96 | A queue with numbered cards and a two-step cancel | Over-ceremony for a reversible action. v3 is a compact stack with one-click `×`. | fixed |
| 97 | "Deferred / FIFO" terminology in the UI | Implementation language. v3 says `Queued 2 · runs after this turn`. | fixed |
| 98 | Hiding the queue when it is empty | Then the user never learns the affordance. v3 hides the block but the composer placeholder says `Queue a goal for after this turn…` while a turn runs. | fixed |
| 99 | A composer that is a bare input with a paper-plane icon | No room for mic state, queue hint, or keyboard contract. | fixed |
| 100 | A composer that grows to half the screen | Cap the auto-grow (132px here) and keep the transcript visible. | fixed |
| 123 | An unbounded list above the composer that can push the transcript off screen | The newest content crowds out the content the user is reading. | fixed — queue caps at three rows, then scrolls |
| 124 | A primary button labelled `Send` while it actually queues | The label lies about what the click does. | fixed — `Queue` while running, `Send` when idle |
| 101 | Full-width assistant prose at 120ch | Unreadable. 65–75ch. | fixed |
| 102 | Every tool call expanded by default | The transcript becomes a log. Collapsed by default, expandable, with a one-line summary. | fixed |
| 103 | Fabricated tool output / fake diffs | Never. Steps here name real tools (`xdg-open`, `xdotool`, `wmctrl`, `gsettings`). | fixed |
| 104 | Elapsed time on a running step | Invented precision. Running says `running`; settled says the real duration. | fixed |
| 105 | A confidence percentage with no calibration | Fabrication. The classifier is labelled `uncalibrated`. | fixed |
| 106 | A "thinking" block that reveals chain-of-thought | Not the user's business and usually invented. | gone |
| 107 | An empty chat with a giant centred logo | Wastes the first screen. | n/a (seeded transcript) |
| 108 | Suggested prompts as pills under the composer | Training wheels that never leave. | gone |

## 8. Mockup / process tells

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 109 | Dashed "spec" annotation blocks inside the product page | Documentation in the artefact. Moved to this README. | gone |
| 110 | A legend explaining the colour system on the product page | The chip review page keeps one because it is the review surface; product pages do not. | kept (chip review) |
| 111 | Every state shown on one page at once | A page is a moment, not a state catalogue. Review states live in the README. | fixed |
| 112 | Sample data that contradicts the runbook | Boot strings and states are copied from merged code. | fixed |
| 113 | A "dark mode" that is just inverted light mode | Warm charcoal is designed separately from warm paper. | fixed |
| 114 | A mobile layout that clips its own top when centred | Fixed: the shell stops centring below 760px. | fixed |

## 9. Credentials and BYOK

| # | Tell | Why it reads as generated | v3 |
|---|---|---|---|
| 115 | `Copy export KEY=` as the only way to add a credential | Asks the user to leave the app, edit a shell profile, and restart. The product cannot be configured from inside the product. | gone — per-leg Connect |
| 116 | A key rendered in full anywhere in the UI | One screenshot or log line leaks it. | fixed — last 4 only |
| 117 | A green `live` badge the moment a key is pasted | No probe ran; the badge is a guess. | fixed — `testing…` → `live` only after a probe |
| 118 | Secrets stored in the same file as preferences | `settings.json` is diffed, backed up, and pasted into issues. | fixed — `keys.json`, mode 0600 |
| 119 | A key dialog that never says where the key goes | Trust theatre. The consequence is the consent. | fixed — path and mode in the dialog |
| 120 | "Connected" with no way to disconnect | A one-way door. | fixed — Replace and two-step Remove |
| 121 | A provider row that cannot say why the leg is down | The user cannot act on it. | fixed — each absent leg names its consequence |
| 122 | A model picker with no capability difference | Choice as decoration. One leg per role here. | n/a |

---

## What v3 actually changed, against the review

1. **Eyebrows** — deleted from all six pages. Page heads are a 56px bar: title, optional
   inline sub, status on the right.
2. **Page scroll** — the document is 900/900 at 1440×900 on every page. The shell is
   flex-centred with padding instead of margins (margin collapse was adding 24px).
   Memory and first-run have 0px of inner overflow; settings scrolls because it is long.
3. **Sidebar active state** — nav rows are full-bleed. Background spans the rail edge to
   edge; a 2px amber bar sits at `left: 0`. Measured: `left: 0, right: 1` (the 1px is
   the rail border).
4. **Explanatory paragraphs** — no page ledes. Section footnotes survive only where they
   state a consequence the user cannot see (env keys, corrupt settings).
5. **Chat** — replaced the bubble layout with a transcript: `❯` prompt line, hairline
   between turns, tool runs indented under the prompt, plain-language result, live
   partial with a caret. Modelled on agent CLIs and Warp-style blocks, not chat apps.
6. **Queue** — no right rail. A compact stack above the composer: `Queued 5 · runs after
   this turn`, one line per goal, one-click `×`. Disappears at zero. Capped at three
   rows so it cannot push the transcript off screen; `Alt+M` interrupts and sends the
   first queued goal.
7. **Composer** — one 14px-radius card: auto-growing textarea, mic toggle with the live
   leg (`nova-3`), and a primary action that follows the run: `Queue` while it runs,
   `Send` when idle.
8. **BYOK** — provider rows are no longer fixed. Each leg has a stored key (`keys.json`,
   mode 0600), a source, a probe time, and `Test` / `Replace` / `Remove`; `Connect`
   opens a dialog that states where the key goes. Absent legs name their consequence,
   and the head, rail, and key count all agree.

## Rules for the next pass

- If a line only restates the heading, delete it.
- If a surface has no state to show, leave it empty. Do not fill it with a card.
- If a colour does not change a decision, it is decoration.
- If a control promises an action, the action must exist in `src/hud/`.
- If a state is unknown, say `running` or `stopped`; never invent a number.
- One idea per page. Everything else is quiet.

## Deliberate exceptions

- **Chip review page** keeps a legend and a state switcher. It is a review harness, not
  a product surface.
- **First-run** keeps numbered steps. It is a sequence.
- **Desk grid + window shadow** are the desktop frame, outside the app surface.
- **`stored · not wired` tags** are ugly on purpose. They are the honest state.

## Sources

- Setproduct, *AI chat interface UI design and the states users never see* — streaming,
  composer anatomy, anti-patterns. https://www.setproduct.com/blog/ai-chat-interface-ui-design
- Onur Solmaz, *Agentic coding tools should give more control over message queueing* —
  FIFO vs boundary-aware queues. https://solmaz.io/agentic-coding-tools-message-queueing
- ProfLead, *OpenAI Codex Agents Dashboard and codex queue* — queue placement and
  session management. https://proflead.dev/posts/openai-codex-agents-dashboard-codex-queue/
- AgentsRoom, *Stack your messages, send them in order* — queued messages above the
  composer. https://agentsroom.dev/features/message-queue
- r/UI_Design, *Do hero eyebrow labels improve clarity, or just distract?* — eyebrow
  fatigue. https://www.reddit.com/r/UI_Design/comments/1vcixtb/
- Paul Bakaus, *AI slop design tells* — gradient, font, and template defaults.
- *Why your AI-generated UI looks like everyone else's* — content as an afterthought.
