# Project Thera — Concept RFC & Architectural Draft

> **Status:** Draft / Thinking Stage  
> **Date:** October 13, 2026  
> **Target Event:** Nebius x NVIDIA Global AI Hackathon (Devpost)  
> **Deadline:** October 30, 2026 @ 8:00 PM GMT+3 (17 Days)  
> **Track:** Personal AI Track  
> **Author:** Abdellah Shafi  

---

## 1. Executive Summary & Vision

**Thera** (from the Greek for *loyal companion / attendant*) is an ambient, voice-driven desktop companion for Linux designed to execute arbitrary user actions across the operating system with **sub-second latency** and **resilient multi-tier model escalation**.

### The Core User Experience:
1. The user turns on their PC. Thera runs quietly in the Linux system tray, consuming minimal RAM.
2. The user speaks naturally:  
   > *"Hey Thera, open up Chrome to YouTube, play my favorite channel, launch Spotify, open a terminal, and run Claude Code continuing the last session."*
3. Within **<500ms**, Thera begins executing the actions.
4. If a step fails (e.g., an app isn't found in `$PATH`), Thera doesn't crash or halt silently—it displays *"Trying again..."* and seamlessly escalates to a deep reasoning model (**Nemotron-Super/Ultra**) to diagnose and self-correct.
5. If the user says *"You know what, leave it"*, Thera intercepts the audio in real time, classifies the intent via a Jev-style discrete model, and immediately aborts execution.

---

## 2. The Core Problem in Current Computer-Use Agents

Modern computer automation exists at two broken extremes:

```
┌────────────────────────────────────────────────────────┐
│           THE SYSTEM-1 VS SYSTEM-2 DILEMMA             │
├──────────────────────────┬─────────────────────────────┤
│   Pure System-1 Tools    │    Pure System-2 Agents     │
│ (Talon, Apple/Win Voice, │   (Anthropic Computer Use,  │
│      Jev prototypes)     │      UI-TARS, UFO, 01)      │
├──────────────────────────┼─────────────────────────────┤
│ ⚡ Fast (50ms – 300ms)    │ 🧠 High reasoning & vision  │
│ ❌ Zero semantic recovery │ 🐌 Painfully slow (3s – 10s)│
│ ❌ Rigid grammars / breaks│ 💸 Token-heavy screenshots  │
│    on unexpected errors  │ ❌ Unusable for daily flow  │
└──────────────────────────┴─────────────────────────────┘
```

**Thera's Solution:** A **two-tier hybrid engine** that routes 90% of requests through a sub-300ms fast-path classifier directly into deterministic OS primitives, and only escalates to a multimodal reasoning model when execution encounters an error.

---

## 3. High-Level System Architecture

```
                                  USER SPEECH
                                       │
                                       ▼
                       Streaming STT (NVIDIA Parakeet)
                                       │
                                       ▼
                    ┌─────────────────────────────────────┐
                    │       Tier 1: Fast Intent Path      │
                    │   (Nemotron-Nano / Fast Classifier) │
                    └──────────────────┬──────────────────┘
                                       │
               ┌───────────────────────┴───────────────────────┐
               ▼                                               ▼
     High Confidence Match                           Uncertain / Ambiguous
               │                                               │
               ▼                                               │
     Deterministic OS Actions                                  │
  (xdg-open / xdotool / bash)                                  │
               │                                               │
      ┌────────┴────────┐                                      │
      ▼                 ▼                                      │
  ✅ Exit 0        ❌ Error (!= 0)                             │
   Complete             │                                      │
                        └─────────────────┬────────────────────┘
                                          │
                                          ▼
                         ┌─────────────────────────────────┐
                         │   Tier 2: Escalation Engine     │
                         │    (Nemotron-Super / Ultra)     │
                         │    Status: "Trying again..."    │
                         └────────────────┬────────────────┘
                                          │
               ┌──────────────────────────┴──────────────────────────┐
               ▼                                                     ▼
     Success on Re-plan                                    User Barge-In Interrupt
     Execute recovered action                              ("Leave it" / "Cancel")
                                                                     │
                                                                     ▼
                                                             Instant Abort Loop
                                                          (Jev-style Classifier)
```

---

## 4. Key Architectural Pillars

### A. Desktop Shell & Frontend: Tauri (Rust)
* **Why not Electron?** Electron bundles a full Chromium browser + Node.js (200MB+ binary, 300MB–500MB idle RAM). A background desktop companion should be invisible and light.
* **Tauri (Rust) advantages:**
  * Uses system WebKitGTK on Linux.
  * Tiny native binary (~10MB–15MB).
  * Extremely low memory footprint (~25MB–30MB idle RAM).
  * Native system tray support, global shortcuts, and clean window lifecycle in Rust.
* **User Interface:**
  * Floating HUD / Chat window that toggles from the tray.
  * Live status indicator: *Listening...*, *Executing...*, *Trying again...*, *Stopped*.
  * Execution log showing chronological history of requests and actions.
  * Configurable output settings: **Silent** (acts without TTS), **Smart** (speaks only on error/question), or **Voice** (full TTS).

### B. Automation & Agent Backend: Python
* Handles the audio capture loop, wake word detection (`openWakeWord`), and HTTP streaming to Nebius Token Factory.
* Communicates with the Tauri frontend via local IPC / WebSocket.
* **Packaging for distribution:** Built into a standalone single-binary sidecar using `PyInstaller`, managed automatically by Tauri.
* **Platform Scope:** **Linux-first** for hackathon submission. Cross-platform abstraction designed via an `OSController` base class (`LinuxController` using `xdotool`/`xdg-open`/bash; `WindowsController` and `MacController` deferred to post-hackathon).

### C. In-Flight Voice Interrupts (Jev-Style Discrete Classification)
During action execution or model escalation, ambient audio is continuously ingested. To prevent accidental cancellation while allowing instant manual control:

1. **Deterministic Fast-Abort (~5ms):** Exact string match on keywords (`"leave it"`, `"cancel"`, `"stop"`, `"never mind"`).
2. **Jev-Style Discrete Classifier (~30ms):**
   * Non-autoregressive classification model running on a single forward pass.
   * Classifies spoken utterances into discrete calibrated choices:
     * `abort` (>0.70 threshold) $\rightarrow$ Instantly kills running worker thread.
     * `steer` (>0.70 threshold) $\rightarrow$ Aborts current step and redirects goal to new instruction.
     * `ignore` (>0.60 threshold) $\rightarrow$ Passes through without interrupting (filters out background speech, room chatter).

### D. System Profiling & Context Awareness
At boot, Thera builds a lightweight local **PC Profile** (~200ms):
* Installed `.desktop` applications (`/usr/share/applications`, `~/.local/share/applications`).
* Active `$PATH` binaries (`which claude`, `which code`, `which spotify`).
* Running processes and open window titles (`wmctrl -l`, `ps`).
* Common directories (`~/Downloads`, `~/projects`).

This profile is passed to the planner, preventing blind guessing of application binary names.

---

## 5. Technology Stack Summary

| Component | Technology | Rationale |
| :--- | :--- | :--- |
| **Desktop Shell** | **Tauri (Rust)** | Native system tray, lightweight (<30MB RAM), fast cold-boot. |
| **Companion UI** | **HTML / Tailwind / TypeScript** | Minimal floating chat interface inside Tauri webview. |
| **Agent Backend** | **Python** | Rapid prototyping of AI/audio libraries, subprocess control. |
| **Wake Word** | **openWakeWord** | Lightweight, open-source, local on-device wake detection. |
| **Speech-to-Text** | **NVIDIA Parakeet (Nebius)** | Required NVIDIA model, fast open-source ASR streaming. |
| **Fast Intent Planner** | **Nemotron-Nano (Nebius)** | Low-latency structured JSON action sequence generation. |
| **Escalation Reasoner** | **Nemotron-Super/Ultra** | Deep reasoning, failure reflection, multi-step error recovery. |
| **Interrupt Triage** | **Jev-style Classifier / NeMo** | Single forward pass (<30ms) for `abort` / `steer` / `ignore`. |
| **Linux Automation** | **`xdotool`, `wmctrl`, `xdg-open`, bash** | Native Linux OS event and process manipulation primitives. |

---

## 6. Prior Art & Competitive Landscape

| Project | Approach | Latency | Why Thera is Different |
| :--- | :--- | :--- | :--- |
| **Talon Voice** | Local Conformer + CFG grammars | 50–150ms | Completely rule-based; zero AI reasoning; steep learning curve. |
| **Andy Gao's `computah`** | Jev + Deepgram on macOS | 250–350ms | Mac-only weekend hack; fails silently with zero escalation or vision fallback. |
| **Open Interpreter (`01`)** | Whisper + Cloud LLM + PyAutoGUI | 4–10s+ | Sluggish latency; terminal-based; high token overhead. |
| **Anthropic Computer Use** | Full-screen screenshots + Claude 3.5 Sonnet | 3–8s / step | Pure System-2; unsuited for fast real-time interactive desktop companion use. |
| **Thera** | **Two-Tier (Nano Fast-Path $\rightarrow$ Super Escalation)** | **<500ms** | Ambient wake-word + native tray HUD + instant barge-in + resilient escalation. |

---

## 7. Open Questions & Explorations (Draft Phase)

1. **Jev vs. Local Classifier for Interrupts:**
   * Determine whether to call TypeSafe AI's hosted Jev API or deploy a local NeMo sequence classification head / SetFit model on CPU for offline 15ms decisions.
2. **Wayland vs. X11 Compatibility:**
   * `xdotool` is native to X11. On Wayland environments (standard on modern Ubuntu/Fedora), we should evaluate whether to provide fallback via `ydotool` or `wtype`.
3. **Session State Memory:**
   * How far should session memory extend? (e.g., remembering window positions, previous terminal commands, user preferences).
4. **Visual Grounding Fallback:**
   * When text-based escalation fails completely, should Thera capture a screenshot and pass it to a Nemotron vision model as Tier 3?

---

*Document saved in: `/home/actual/projects/nxn_hackathon/thera_concept_rfc.md`*
