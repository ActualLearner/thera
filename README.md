# Thera — Your PC, on voice.

> **Ambient desktop companion for Linux.** Speak naturally, Thera acts in <500ms — and fixes itself when things break.

[![Personal AI Track](https://img.shields.io/badge/Track-Personal%20AI-614EFA)](https://nebiusglobalaihackathon.devpost.com)
[![Nebius x NVIDIA](https://img.shields.io/badge/Built%20on-Nebius%20Token%20Factory%20%2B%20NVIDIA%20Nemotron-76B900)](https://nebius.com)
[![License: Proprietary](https://img.shields.io/badge/License-Proprietary-black)](LICENSE)
[![Linux](https://img.shields.io/badge/Platform-Linux%20(X11)-FCC624?logo=linux&logoColor=black)](https://github.com/ActualLearner/thera)

**Product:** Private beta · Linux-first · [thera.sh](https://thera.sh) · Contact: hello@thera.sh
**Hackathon:** Nebius x NVIDIA Global AI Hackathon — Personal AI Track — Deadline Oct 30, 2026

---

### The problem

You do the same 10 clicks every morning: open browser → YouTube → Spotify → terminal → `claude --continue`.

Existing tools give you two bad choices:
- **Fast but dumb** (Talon, Jev prototypes) — 50–300ms, but zero recovery on error.
- **Smart but slow** (Computer Use agents) — 3–10s per step, bloated and token-heavy.

### The solution

**Thera lives in your tray.** One utterance, full sequence, <500ms to first action.

```
You: "Open Chrome to YouTube, play my favorite channel, launch Spotify,
      open a terminal and resume Claude Code."

Thera: Listening → Executing (2/5) → Done.
       (or: "Trying again..." → fixes itself via Tier 2, no manual recovery)
```

While Thera works, just talk:
- **"Stop"** — aborts instantly
- **"Actually use Firefox"** — steers mid-flight
- **"When you're done, open Obsidian"** — enqueues for after

Your data stays on your machine.

---

## ✨ Features

| Feature | Detail |
|---|---|
| **Sub-second start** | Tier 1 (Nemotron-Nano) → OS primitives in <500ms for ~90% of tasks |
| **Resilient escalation** | Tier 2 (Nemotron-Super/Ultra) auto-diagnoses and replans on failure |
| **Barge-in voice** | Jev-style classifier (~30ms) — abort / steer / enqueue while executing |
| **Private memory** | Three-layer: PC Memory + Live Window + Long-Term Store (`~/.thera/memory/`) |
| **PC-aware** | Knows your installed apps, PATH binaries, open windows — never hallucinates `which` |
| **Tray-native** | Tauri (Rust) — ~10MB binary, ~25MB idle RAM, not Electron |
| **FIFO queue** | HUD shows queued goals, cancellable by voice or click |

## 🏗 Architecture

```
Mic 🎙 → Parakeet (STT, Nebius) → Tier 1 Nano (ActionSequence JSON)
                                     │
                    ┌────────────────┴────────────────┐
              success (90%)                   failure / low confidence
                    │                                │
              Executor (xdg-open/xdotool/wmctrl/bash)  →  Tier 2 Super/Ultra ("Trying again...")
                    │                                │
              ┌─────┴─────┐                  Barge-in audio → Interrupt Classifier
           Done       Deferred Queue (FIFO, HUD-visible, auto-drain)
```

- **Desktop Shell** — Tauri + WebKitGTK, system tray + floating HUD
- **Agent Backend** — Python sidecar (audio, wake word `openWakeWord`, planning, memory)
- **Memory** — `PC Memory` (always sent) + `Compact Summary` + `Live Window` (flushed at 50% context) + `Long-Term Store` (SQLite+vector, `memory_search` only)
- **Stack** — NVIDIA Parakeet + Nemotron-Nano/Super/Ultra via Nebius Token Factory + Tavily

> Full language and decisions: [`CONTEXT.md`](CONTEXT.md) · [`docs/adr/`](docs/adr/) · [PRD](.scratch/thera/spec.md)

## 🚀 Quick start (private beta)

```bash
# prerequisites: Rust, Node, Python 3.11+, Linux (X11)
git clone https://github.com/ActualLearner/thera.git && cd thera

# backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# desktop shell
npm install
npm run tauri dev
```

> **Nebius setup:** Set `NEBIUS_API_KEY` and `TAVILY_API_KEY` in `.env`. See [`.env.example`](.env.example).

## 💼 Commercial

Thera is **proprietary**. No open-source license is granted. Commercial use, hosting, or resale requires a paid license. For evaluation during the hackathon review period, access is granted to reviewers on request. Contact **hello@thera.sh** for beta and licensing.

Roadmap: paid desktop license → team/org plan → optional cloud sync. Pricing TBA after private beta.

## 📄 License

Proprietary — see [LICENSE](LICENSE). All rights reserved.
