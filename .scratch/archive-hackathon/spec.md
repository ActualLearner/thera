# Spec — Thera: Ambient Voice Companion for Linux (Personal AI Track)

## Problem Statement

Linux desktop users perform the same multi-step sequences repeatedly — opening browsers to specific pages, starting music, opening terminals and resuming sessions, arranging windows — through manual clicks and typing. Existing solutions are either fast but brittle (rule-based voice tools with no error recovery) or smart but too slow and token-heavy (screenshot-based Computer Use agents taking 3–10s per step). Users also lack a private, persistent assistant that remembers personal context (apps, preferences, past work) without sending data to closed clouds, and that can be interrupted mid-execution to correct, redirect, or defer work naturally by voice.

## Solution

Thera is an ambient, voice-driven companion that lives in the Linux system tray. The user speaks a goal and Thera starts acting in <500ms via deterministic OS primitives (Tier 1 — Nemotron-Nano on Nebius Token Factory). If a step fails, Thera shows "Trying again..." and escalates to a reasoning step (Tier 2 — Nemotron-Super/Ultra) to diagnose and repair the plan. While Thera executes, continuous barge-in audio is classified locally in ~30ms (Interrupt Classifier, Jev-style) into `Abort` / `Steer` / `Enqueue` / `Ignore` — Steer is the single label for any mid-flight correction, whether the user replaces the goal or patches how it is done — so the user can stop, redirect, tweak, or defer work without restarting. The Deferred Queue is FIFO, HUD-visible, and cancellable by voice and by HUD; it drains automatically after the current ActionSequence. Memory is three-layer: structured PC Memory (always sent), Compact Summary + Live Window (O(1) per turn), and Long-Term Store (SQLite + vector, accessed only via `memory_search`). Thera runs on Nebius Token Factory (Parakeet STT + Nemotron models) and uses `OSController`/`Executor` for Linux automation. It targets the Nebius x NVIDIA Personal AI Track (deadline Oct 30, 2026).

## User Stories

1. As a Linux user, I want Thera to live in the system tray and start with my session, so that it is always available without opening a separate app.
2. As a user, I want to activate Thera by wake word, so that I can speak hands-free.
3. As a user, I want to see Thera's status (Listening, Executing, Trying again, Stopped) in the HUD, so that I always know its current state.
4. As a user, I want to speak a multi-step goal ("open Chrome to YouTube, play my favorite channel, launch Spotify, open a terminal and resume Claude Code"), so that Thera executes the whole sequence without step-by-step prompting.
5. As a user, I want Thera to start acting within 500ms of my utterance, so that it feels ambient and not laggy.
6. As a user, I want Thera to use my PC Profile (installed apps, PATH binaries, common dirs) when planning, so that it does not hallucinate app names.
7. As a user, I want to see a chronological execution log in the Companion UI, so that I can audit what Thera did.
8. As a user, I want to see the Deferred Queue (queued goals) in the HUD alongside the execution log, and cancel any queued item by click, so that deferred work is visible and controllable.
9. As a user, I want to choose output verbosity (Silent / Smart-on-error / Full Voice TTS), so that Thera matches my preference and context.
10. As a user, I want Tier 1 to handle ~90% of requests via fast structured ActionSequences, so that common tasks stay fast and cheap.
11. As a user, I want Tier 2 to automatically retry with diagnosis when Tier 1 fails, so that I do not manually recover from errors.
12. As a user, I want Thera to remember my preferences (e.g., favorite channel, default browser) across reboots, so that I do not repeat them.
13. As a user, I want Thera to recall work from days ago ("the assignment from Thursday for the database course") via memory_search, so that long-term recall works beyond the Live Window.
14. As a user, I want the Compact Summary to give Thera a rolling sense of my recent work without growing context, so that per-turn cost stays O(1).
15. As a user, I want the Live Window to be flushed to the Long-Term Store only when it exceeds 50% of the context window, so that "new conversation on boot" is not an arbitrary time reset.
16. As a user, I want data to stay private and local-first (SQLite + vector on disk, optional Nebius sync only if consented), so that the Personal AI privacy promise holds.
17. As a user, I want to say "stop" / "leave it" / "never mind" while Thera is working and have it abort instantly (<30ms), so that I retain control, leaving partial state as-is without automatic undo.
18. As a user, I want to say "actually do X instead" or "use Firefox instead" / "do it in a new terminal" mid-execution and have Thera treat it as a single Steer (abort the current step and create a new ActionSequence, whether it replaces the goal or patches it), so that any correction is one concept and I do not learn two voice distinctions.
19. As a user, I want to say "when you're done, do X" and have Thera enqueue that goal to run automatically after the current sequence finishes (Enqueue), so that I can queue follow-ups naturally.
20. As a user, I want Enqueue to support multiple queued goals in FIFO order (max 5 for the hackathon, in-memory, drained automatically) and to degrade to immediate Invoke if Thera was idle, so that I can line up several tasks.
21. As a user, I want to cancel a queued goal by voice ("forget the queued one" / "cancel the last queued task") and by HUD click, so that I can change my mind about deferred work.
22. As a user, I want Thera to ignore background chatter while executing, so that it does not false-abort.
23. As a user, I want to ask "what are you doing?" while Thera executes and get a live answer without pausing execution, so that status queries are read-only over executor_state.
24. As a user, I want Thera to capture and transcribe speech via NVIDIA Parakeet streaming, so that STT is fast and open.
25. As a user, I want Tavily-backed retrieval when local/memory search is insufficient, so that docs/web context can complete a task and we qualify for the bonus prize.
26. As a judge, I want a 3-minute YouTube demo showing Thera working on Nebius Token Factory + Nemotron and the Linux actions actually occurring, so that scoring on Technological Implementation and Design is clear.
27. As a builder, I want the repo to be public with an open-source license, a README with setup/run instructions, and a highlight of NVIDIA + Nebius usage, so that submission requirements are met.

## Implementation Decisions

- **Track choice:** Personal AI Track. Private, always-on assistant with persistent memory, skills, and cross-workflow tasking. Personal AI explicitly invites NemoClaw/OpenShell/Hermes Agent + Nebius Serverless patterns.
- **Modules:**
  - Desktop Shell (Tauri/Rust): tray lifecycle, HUD window (Listening/Executing/Trying again/Stopped), execution log + Deferred Queue panel with cancel, verbosity setting, IPC to Agent Backend, sidecar supervision.
  - Agent Backend (Python): audio capture + openWakeWord loop, Parakeet streaming STT, Tier-1 planner, Tier-2 escalator, Interrupt Classifier loop, Executor (single-threaded), memory store I/O, PC profiling at boot.
  - OSController: interface with `execute(step: Step) -> StepResult {exitCode, stdout, stderr, reason}` — reconciled 2026-10-17 to the typed contract frozen in ticket 0 (`backend/thera/contracts.py`): `Step` carries `{tool, args}`, and `StepResult` adds `reason` (grounding-failure class) to the spec's original `{exitCode, stdout, stderr}`. The earlier `execute(tool, args)` wording is superseded; LinuxController impl via `xdg-open`, `xdotool`, `wmctrl`, `bash`. WindowsController/MacController deferred. Decision behind an ADR (portability traded for Linux-first speed).
  - Executor: sequential runner over an ActionSequence; on any non-zero exitCode, yields to Tier 2 with error context; supports `abort` (kill current step, stop sequence, no undo, HUD → Stopped), `steer` (abort + new ActionSequence, single label for replace-or-patch), `enqueue` (push to Deferred Queue).
  - Memory subsystem: PC Memory (structured JSON, always loaded), Live Window (in-memory ring buffer), Compact Summary (rolling, async refreshed), Long-Term Store (SQLite + vector `episodes.db` at `~/.thera/memory/`), `memory_search` tool adapter.
  - Interrupt subsystem: continuous barge-in audio tap, Jev-style discrete classifier, action map (Abort/Steer/Enqueue/Ignore), thread/interrupt signaling, Deferred Queue (FIFO, max 5, in-memory for hackathon, HUD-visible, voice- and click-cancellable, auto-drain on completion; `enqueue` while idle → `Invoke`).
- **Interfaces / contracts:**
  - Tier 1/2 produce `ActionSequence: Array<{tool: "xdg-open"|"xdotool"|"wmctrl"|"bash"|"memory_search", args: object}>` as validated JSON. Tools are allowlisted; freeform shell is bounded by OSController policy.
  - PC Memory schema: `{pc_profile: {desktop_apps[], path_binaries[], common_dirs[]}, system_state: {open_windows[], processes[]}, user_profile: {preferences{}, consented_sources[]}}`.
  - Episode record: `{timestamp, transcript, actionSequence, executorResults[], embedding}`. ActionSequence + results are stored together so recall can replay what was actually done.
  - Tier 1 prompt is O(1): `PC Memory + Compact Summary + Live Window (last 6–10 turns) + (0–2 retrieved episodes if memory_search was used) + current transcript`. Never full history.
  - Flush protocol: when `token_count(Live Window) > 0.5 * context_window`, Tier-1 Nano summarizes Live Window -> append to Long-Term Store -> clear window -> schedule async Compact Summary refresh. No user-visible session reset.
  - Interrupt status queries: Companion UI reads `executor_state` directly for `Listening/Executing/Trying again/Stopped`; voice query "what are you doing?" is a read-only lookup over that same state that does not pause or interrupt the Executor.
  - Nebius integration: all LLM calls go through Nebius Token Factory; Parakeet via Nebius; Nemotron-Nano for Tier 1 + summarization, Super/Ultra for Tier 2. Serverless Endpoint for inference; Serverless Jobs not required for Personal AI but available for nightly summary/batch embeddings if needed.
  - Tavily: optional tool branch when local/memory_search misses and task benefits from web/docs retrieval (bonus prize path). Used as a standard tool, not a memory layer.
- **Architectural decisions:**
  - Two-tier hybrid runtime accepted (ADR-0001). Tier 2 is recovery-only; success-on-first-try stays on Tier 1.
  - Three-layer memory accepted (ADR-0002). Time-based recall is a Tier-1 `memory_search` decision, not a separate retrieval classifier.
  - Barge-in interrupt accepted with unified Steer and FIFO Deferred Queue (ADR-0003). Classifier is `abort / steer / enqueue / ignore`; `amend` is subsumed; Executor is single-threaded for the hackathon.
- **Schema / storage:** Single `episodes.db` (SQLite + vector extension or sidecar embeddings). No separate stores per turn. PC Memory is JSON files alongside `~/.thera/memory/` so it can be inspected and diffed. Deferred Queue is in-memory for the hackathon; persistence across reboot is deferred.
- **Non-goals for hackathon:** Windows/Mac support, full vision-grounding Tier 3 (screenshot -> VLM), per-message LoRA training (deferred as post-hackathon Compact Summary replacement), multi-user or cloud-only memory, parallel multi-Executor / sub-agent execution (focus contention makes it unsafe; backgroundable `bash` jobs may run concurrent with a foreground wait as a narrow exception, but not a second OSController sequence).

## Testing Decisions

- **What makes a good test for Thera:** Assert externally observable behavior, not prompt text. E.g., given a transcript and PC Memory, assert the produced ActionSequence tool list; given an episode DB, assert `memory_search` recall for date-scoped queries; given a running Executor, assert that an `abort` barge-in kills the thread within budget and no further OS calls fire; given a `steer` utterance that patches args vs replaces the goal, assert the resulting ActionSequence reflects the new transcript; given multiple enqueues, assert FIFO drain and voice/HUD cancel. Do not snapshot LLM strings.
- **Seam to test at:** OSController boundary (fake LinuxController) and the memory store (temp directory + in-memory DB) are the highest useful seams. Tier 1/2 can be exercised through a stubbed Token Factory interface that replays fixed ActionSequences. Interrupt Classifier can be exercised through a fake audio-classifier returning canned labels. One to two seams cover most user stories.
- **Modules to test:** ActionSequence schema validation and tool allowlist; PC Memory scanner (fixture `.desktop` dirs, fixture PATH); Executor sequencing + escalation trigger on non-zero exit; 50% flush rule and Compact Summary rolling; Interrupt Classifier label map (Abort/Steer/Enqueue/Ignore) including `Ignore` for background chatter and unified Steer coverage; `memory_search` date parsing ("Thursday" -> concrete date); Deferred Queue FIFO/max/cancel and auto-drain.
- **Prior art in repo:** Greenfield — no existing harness to mimic. New tests use the project's chosen runner (TBD at implementation start) with fixtures for `~/.thera/memory/` and a fake `LinuxController`.

## Out of Scope

- WindowsController / MacController and Wayland-specific automation fallbacks (`ydotool`/`wtype`) beyond a documented limitation.
- Vision Tier 3 (screenshot capture -> Nemotron vision) — may be a follow-up if Tier 2 text recovery proves insufficient.
- Per-message/per-project LoRA fine-tuning (weights as memory) — deferred; the 50% flush + rolling summary is the shipped memory promise.
- Multi-device sync, cloud account system, or marketplace of skills.
- Parallel multi-Executor / sub-agent execution of queued or background goals (tracked as post-hackathon exploration; only narrow exception is a background `bash` job concurrent with a foreground wait).

## Further Notes

- Concept source: `thera_concept_rfc.md` (Oct 13, 2026). Ubiquitous language is `CONTEXT.md`; decisions are `docs/adr/0001`–`0004`.
- Submission must satisfy Devpost checklist: working project on Token Factory or AI Cloud using at least one NVIDIA open-source model, track selection, description, public repo with open-source license + README, <3-min YouTube demo showing it working, and feedback section on Token Factory/AI Cloud/NVIDIA tech.
- Open questions are tracked in `.scratch/thera/open-questions.md`.
