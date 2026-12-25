# CONTEXT.md — Thera (Nebius x NVIDIA — Personal AI Track)

Single-context repo. This is the ubiquitous language for all specs, tickets, and ADRs.

## Glossary

| Term | Definition | Not |
|---|---|---|
| **Thera** | Ambient voice-driven desktop companion for Linux. Lives in system tray, acts via OS primitives. | Not a chatbot, not a coding agent |
| **Desktop Shell** | Tauri (Rust) process that owns the tray icon, HUD window, idle memory budget, and sidecar lifecycle. | Not "frontend", not "electron" |
| **Companion UI / HUD** | Floating window inside Desktop Shell's WebView. Shows `Listening`, `Executing`, `Trying again`, `Stopped`, execution log, and the deferred queue (queued goals + cancel). | Not "chat UI" |
| **Agent Backend** | Python sidecar process. Owns audio capture, wake word, STT streaming, Tier-1/Tier-2 planning, and OSController dispatch. | Not "server" |
| **OSController** | Abstraction over OS primitives. `LinuxController` is the only impl for the hackathon (`xdg-open`, `xdotool`, `wmctrl`, `bash`). `WindowsController`/`MacController` are deferred. | Not "executor" |
| **Tier 1 — Fast Intent Path** | Nemotron-Nano via Nebius Token Factory. Produces a structured JSON `ActionSequence`. Target <500ms start. Covers ~90% of requests without escalation. | Not "small model", not "classifier" (classifier is separate) |
| **Tier 2 — Escalation Engine** | Nemotron-Super/Ultra via Nebius Token Factory. Triggered only on Tier 1 failure or low confidence. Performs diagnosis, replanning, and recovery. HUD shows "Trying again..." | Not "fallback LLM" |
| **Interrupt Classifier** | Jev-style discrete, non-autoregressive classifier. Single forward pass (~30ms) while execution is in flight. Outputs `abort` / `steer` / `enqueue` / `ignore`. Local-first. `steer` covers any mid-flight redirect or tweak (former `amend`). | Not Tier 1, not Tier 2, not voice activity detection |
| **PC Memory** | Structured, on-disk snapshot of the machine: `pc_profile` (installed .desktop apps, PATH binaries, common dirs), `system_state` (open windows, running processes), `user_profile` (prefs, favorite channels, consented data). Rebuilt in ~200ms at boot, diffed thereafter. Always sent to Tier 1. | Not long-term memory |
| **Long-Term Store** | SQLite + vector `episodes.db` on disk (`~/.thera/memory/`). Append-only log of every turn: `{timestamp, transcript, actions, result, embedding}`. Never sent raw to LLM. Accessed only via `memory_search`. | Not PC Memory, not context window |
| **Live Window** | In-memory ordered list of the most recent turns (transcript + actions + results). The only conversational history sent to Tier 1/2 (~last 6–10 turns, ~3k tokens). Flushed to Long-Term Store when >50% of context window. | Not Long-Term Store, not a full chat history |
| **Compact Summary** | 200–300 token rolling summary of Long-Term Store + flushed Live Windows. Sent every turn alongside Live Window. Updated async after each flush by Nemotron-Nano. | Not Live Window |
| **ActionSequence** | Tier 1/2 output: ordered list of deterministic steps (`{tool, args}` where tool ∈ `xdg-open | xdotool | wmctrl | bash | memory_search | gui_click`; Tier 2 additionally may use `screenshot`). Executed by OSController. | Not freeform text |
| **Grounding Resolver** | Ordered lookup that turns a GUI target ("click Save") into `(x, y)`: DOM via CDP → Chrome AX Tree → AT-SPI2 → EWMH/computed frame → (Tier 2 only) vision. Returns `no_grounding` when all fast paths miss. | Not vision; the fast path that defers vision |
| **Vision Tool (`screenshot`)** | Tier-2-only last-resort tool. Captures a frame → multimodal Nemotron-Super/Ultra via Nebius → `(x, y)` → `xdotool`. Not available to Tier 1. HUD shows "👁 Vision" while active. Deferred to late build. | Not the default grounding path |
| **Executor** | Loop inside Agent Backend that runs a single ActionSequence step-by-step, collecting `ExitCode` + stdout/stderr. Single-threaded for hackathon scope. On any non-zero exit, yields to Escalation Engine. Supports `abort` (kill), `steer` (abort + new sequence, continues or patches current goal), and `enqueue` (push to Deferred Queue). | Not OSController |
| **Deferred Queue** | FIFO queue of goals awaiting execution after the current ActionSequence completes. Backed by the HUD (visible list + cancel). In-memory for hackathon; optional persistence deferred. Drained automatically on Executor completion. | Not Live Window |
| **Invoke** | User intent: start a new goal while Thera is idle (`"do this"`). Creates a new ActionSequence. | — |
| **Abort** | User intent: cancel in-flight execution immediately (`"stop"`, `"leave it"`, `"never mind"`). Kills Executor step, stops the sequence, leaves partial state as-is. | Not undo |
| **Steer** | User intent: redirect mid-flight, whether by replacing the goal or patching how the current goal is done. Interrupts the Executor, aborts the current step, and creates a new ActionSequence. If the new goal is unrelated to the in-flight one, the old one is abandoned; if it patches the current one, the new sequence continues it with corrected args. | Subsumes former `amend` |
| **Enqueue (Defer)** | User intent: queue a goal to run after the current ActionSequence completes (`"when you're done, do X"` / `"after that, do Y"`). Stored in Deferred Queue, auto-executed in order. Cancellable via voice (`"forget the queued one"`) and via HUD. | — |
| **Barge-in** | The acoustic event of the user speaking while Executor or Tier 2 is active. Barge-in audio is routed to the Interrupt Classifier, not to STT→Tier 1 directly. | Not an intent; the transport |
| **Parakeet** | NVIDIA Parakeet STT model via Nebius. Streaming speech-to-text for initial request capture. | — |
| **Nebius Token Factory** | Nebius inference + fine-tuning API. Serves Parakeet, Nemotron-Nano/Super/Ultra, and any per-session adapters. | — |
| **Nebius Serverless Endpoint / Job** | Nebius deployment primitives. Endpoints serve inference, Jobs run async simulation/batch work. | — |
| **Tavily** | Search API. Used as a `memory_search`-adjacent tool for docs/web retrieval when PC/episode search is insufficient. Bonus prize eligibility. | — |

## Notes

- **Memory model:** `PC Memory` (structured, always sent) + `Compact Summary` (rolling, always sent) + `Live Window` (recent turns, always sent) + `Long-Term Store` (selective via `memory_search` tool). Boot does NOT clear Live Window; only the 50% flush does.
  - Addendum (2026-10-25): the shipped `Long-Term Store` is SQLite FTS5 +
    keyword/`LIKE` retrieval only — there is no `embedding` column and no
    embedding model (B8: not added). The "vector `episodes.db`" wording in
    the glossary is the design intent; true vector recall is a named
    follow-up (milestone-2 backlog), not a silent claim.
- **Shipped STT transport vs design intent.** The `Parakeet` glossary row above names the design-intent model; the transport actually selected today is Deepgram.
  - Addendum (2026-10-26, ticket 22): the *shipped* streaming STT transport
    today is Deepgram streaming (`STTTransport` seam,
    `DEEPGRAM_API_KEY`; research doc
    `docs/research/free-provider-options-2026-10-26.md` Q2). Parakeet-via-
    Nebius stays design intent until that key arrives — no stickers claimed.
- **Interrupt ≠ Tier 1 tool choice.** The Interrupt Classifier (`abort/steer/enqueue/ignore`) runs *during* execution on streaming audio. Tier 1's `memory_search` tool choice runs *at planning time* on transcribed text.
- The four user intents recognized via voice are: `Invoke`, `Abort`, `Steer`, `Enqueue`. `Steer` is the single label for any mid-flight correction (whether `actually do X instead` or `use Firefox instead`). The Interrupt Classifier detects them; Tier 1 never reclassifies a barge-in.
- **Executor is single-threaded** for the hackathon. Parallel ActionSequences / sub-agents are out of scope and tracked as a post-hackathon exploration (focus contention via `xdotool`/`wmctrl` makes true parallelism unsafe on a single desktop).
