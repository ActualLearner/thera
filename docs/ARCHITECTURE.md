# Thera — Architecture

> Ambient voice companion for Linux. Speaks your goal, acts in <500ms, fixes itself when things break, and keeps your data on your machine.

Personal AI Track — Nebius x NVIDIA Global AI Hackathon.

---

## 1. The 30-second version

You speak. A fast model turns your words into a list of concrete actions. The machine does them. If one fails, a smarter model figures out why and tries again. If you change your mind mid-flight, a tiny local classifier hears you and reacts in 30ms. Everything Thera remembers lives on your disk.

---

## 2. The pieces

```
┌──────────────────────────────────────────────────────────────┐
│  YOUR PC                                                       │
│                                                              │
│  🎤 Mic ──► wake word ──► STT ──► ┌──────────────────────┐   │
│                                      │  Tier 1  (Nano)     │   │
│                                      │  "what should I do?" │   │
│                                      └──────────┬───────────┘   │
│                                                 │ ActionSequence│
│                                                 ▼               │
│                                        ┌─────────────────┐      │
│                                        │    Executor     │      │
│                                        │ runs the steps  │      │
│                                        └────┬────────┬───┘      │
│                                        ok    │        │ fail    │
│                                             ▼        ▼          │
│                                          Done    ┌─────────────┐ │
│                                                   │ Tier 2      │ │
│                     Barge-in audio ──► classifier │ (Super/     │ │
│                     (always listening)           │  Ultra)     │ │
│                                                   └──────┬──────┘ │
│                                                          │        │
│  ┌───────────────────────────────────────────────────────┴───┐   │
│  │  MEMORY (all local, on disk)                             │   │
│  │  PC Memory · Compact Summary · Live Window · Long-Term    │   │
│  └───────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────┘
```

**Everything runs on Nebius + NVIDIA open models.** Parakeet for speech, Nemotron for thinking.

---

## 3. What happens when you speak

| Step | What | Model | Time |
|---|---|---|---|
| 1 | Wake word detected | openWakeWord (local) | ~0ms |
| 2 | Speech → text | **NVIDIA Parakeet** via Nebius | ~100ms |
| 3 | Text → action plan | **Nemotron-Nano** via Nebius | ~200ms |
| 4 | Actions run | `xdg-open`, `xdotool`, `bash` | ~50ms/step |

**Total to first action: ~350-500ms.** 90% of requests finish here.

### The action plan

Tier 1 returns strict JSON — a list of concrete steps, not prose:

```json
[
  {"tool": "xdg-open", "args": {"target": "https://youtube.com/@mychannel"}},
  {"tool": "bash",      "args": {"command": "spotify"}},
  {"tool": "bash",      "args": {"command": "x-terminal-emulator -e claude --continue"}}
]
```

Only whitelisted tools. No freeform shell from the model.

---

## 4. When things break

If a step fails (`spotify` isn't in PATH), the Executor stops and hands the error to **Tier 2**:

```
Executor: bash "spotify" → exit code 127, "command not found"

Tier 2 (Super/Ultra) thinks:
  "spotify isn't installed, but flatpak is. Let me check and retry."

→ new ActionSequence → runs → success
```

The HUD says **"Trying again..."** for those 1-4 seconds. You don't have to intervene.

**Tier 2 is also where recovery gets *smarter*:** it can search your memory, check the web (Tavily), or look at the screen.

---

## 5. Clicking things (without slow screenshots)

"Click the Save button" — how does Thera find it fast?

**Four fast paths, tried in order:**

| # | Method | Time | Handles |
|---|---|---|---|
| 1 | **Browser DOM** (Chrome DevTools Protocol) | ~50ms | ~90% of web — query the element, get exact coordinates |
| 2 | **Chrome accessibility tree** | ~100ms | Odd shadow-DOM / div-buttons |
| 3 | **Linux accessibility** (AT-SPI2) | ~100ms | Desktop apps — GTK, Qt, Electron |
| 4 | **Window manager** (wmctrl/EWMH) | ~50ms | Minimize, maximize, move, close — always works on X11 |

Only if **all four** fail (canvas apps like Figma, games, video surfaces) does Thera take a screenshot — and even then only Tier 2 can, as its very last option.

---

## 6. Memory (three layers + your PC)

The problem: sending full history every turn gets expensive and slow. Thera never does that.

| Layer | What it holds | Sent to the model? |
|---|---|---|
| **PC Memory** | Installed apps, PATH binaries, open windows, your preferences | Always (small, structured) |
| **Compact Summary** | Rolling 200-300 token summary of everything so far | Always |
| **Live Window** | Last 6-10 turns verbatim | Always |
| **Long-Term Store** | Every turn ever, on disk, searchable | **Only when asked** |

**The 50% rule:** when the Live Window fills halfway, Thera summarizes it into the Long-Term Store and clears the window. You never notice. Cost stays flat forever.

**"Bring up the assignment from Thursday"** — Tier 1 sees a time reference, calls `memory_search`, the store returns the relevant episode, and Thera opens it. No time-based reset, no lost history.

All of it lives at `~/.thera/memory/`. Private by default.

---

## 7. Interrupting Thera

Thera listens to you **while it's working**. A tiny local classifier (~30ms, runs on CPU) sorts what you say into one of four things:

| You say | Label | What happens |
|---|---|---|
| "stop" / "leave it" | **Abort** | Kills the current step. Partial state stays. |
| "actually use Firefox" | **Steer** | Aborts, makes a new plan from what you just said |
| "when you're done, open Obsidian" | **Enqueue** | Queues it; runs automatically when the current plan finishes |
| *background chatter* | **Ignore** | Does nothing |

**One label handles all corrections.** Whether you're changing *what* it does or *how* it does it — same thing: abort and replan. You don't have to learn two different voice phrases.

**The queue** is FIFO, max 5, visible in the HUD, cancellable by click or voice.

**"What are you doing?"** — answered live from executor state, without pausing anything.

---

## 8. Models & infrastructure

| Job | Model | Runs on |
|---|---|---|
| Speech → text | **NVIDIA Parakeet** | Nebius Token Factory |
| Fast planning (Tier 1) | **Nemotron-Nano** | Nebius Token Factory |
| Recovery/reasoning (Tier 2) | **Nemotron-Super / Ultra** | Nebius Token Factory |
| Interrupt classification | Jev-style classifier | Local CPU (~30ms) |
| Web/docs search | Tavily | API |

**Desktop shell:** Tauri (Rust) — ~10MB binary, ~25MB idle RAM. Not Electron.
**Backend:** Python sidecar — audio, wake word, planning, memory.

---

## 9. What's deliberately not built

* **Vision-first clicking** — too slow for the core experience (built last, only as fallback)
* **Undo on abort** — Linux side effects are hard to reverse reliably; Thera stops and tells you where it stopped
* **Parallel sub-agents** — window focus contention makes it unsafe on one desktop
* **Windows/Mac** — Linux-only for now
* **Cloud sync** — local-first unless you opt in

---

## 10. Design decisions

| Decision | Why | ADR |
|---|---|---|
| Two-tier runtime (fast → recovery) | 90% of requests are simple; don't pay reasoning cost for them | [0001](adr/0001-two-tier-hybrid-runtime.md) |
| Three-layer memory + 50% flush | Constant cost, persistent memory, no arbitrary resets | [0002](adr/0002-three-layer-memory-model.md) |
| One `Steer` label | Simpler for users, more training data for the classifier | [0003](adr/0003-barge-in-interrupt-architecture.md) |
| Grounding before vision | 90-95% of clicks need no screenshot at all | [0005](adr/0005-gui-grounding-and-vision-tool.md) |

---

*Documents: [CONTEXT.md](../CONTEXT.md) (glossary) · [PRD](../.scratch/thera/spec.md) · [Open questions](../.scratch/thera/open-questions.md)*