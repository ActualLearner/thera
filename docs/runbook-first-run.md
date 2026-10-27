# First-Run Runbook (ticket 19)

The once-only manual steps, then the try-it checklist. Every "expected
result" line below is **merged-code wording**, pulled from what the landed
code actually prints — not aspiration. To keep this honest with itself:

- **[code-verified]** — reproduced headlessly (stderr/stdout captured from
  `scripts/thera_backend.py`, or a hermetic test drives the real path).
- **[live-only]** — needs a real desktop session (X11, real microphone,
  real GPU window); may not be reproducible headlessly. The result column
  filled in during the run is the acceptance record, per the ticket.

Every result you write down in a **Result** row is the HITL tail of this
ticket. Do not pre-fill it.

---

## 1. Prerequisites

You need all of this on one Linux (X11) machine:

| Requirement            | Why | Check |
|------------------------|-----|-------|
| Rust stable toolchain  | Tauri shell | `cargo --version` |
| Node 22+               | HUD/tooling | `node --version` |
| Python 3.11+           | the backend is a Python sidecar | `python3 --version` |
| `libportaudio2`        | the `sounddevice` extra opens the mic via PortAudio — without *only* the mic path degrades | `ldconfig -p \| grep portaudio` |
| `npm install` deps     | Tauri CLI in `devDependencies` | `npm install` from the repo root |

Backend install (the venv path `backend/.venv` is load-bearing: the dev
stand-in sidecar at `src-tauri/binaries/thera-backend-*` prefers
`backend/.venv/bin/python` and falls back to `python3` only if it is missing):

```bash
python -m venv backend/.venv
source backend/.venv/bin/activate
pip install -e 'backend[dev,audio]'   # [audio] = sounddevice + webrtcvad-wheels (ticket 19)
npm install                           # from the repo root
```

> If you skip the `audio` extra on purpose (B8: it's optional), everything
> still boots and the typed path works; voice capture degrades with one
> labelled line (see checklist step 8). A missing native PortAudio library
> does the same — the label plus the raw PortAudio text name it exactly.

## 2. Keys you provide (env, not files)

The backend reads `os.environ` directly — there is **no `.env` auto-loader**
in the Python side (`.env.example` is documentation, not a loader). Export
keys in the shell that launches the app, or prefix the launch command.

| Key                | Feeds | Absent → what you see |
|--------------------|-------|------------------------|
| `NEBIUS_API_KEY`   | Tier-1/2 planning (Nebius Token Factory) | Every typed goal ends `stopped` with `NEBIUS_API_KEY is not set; cannot call Nebius Token Factory` — never a fabricated plan [code-verified] |
| `TYPESAFE_API_KEY` | interrupt/completeness classifier — the calibrated *primary* (Jev/TypeSafe; early-access waitlist) | With `GROQ_API_KEY` set, ticket-23 selection promotes that fallback leg (see next row); with *neither* key: `classifier: DEGRADED — no TYPESAFE_API_KEY; interrupt labels agree with the VAD floor (accelerator-only), no fabricated confidence` at boot [code-verified] |
| `GROQ_API_KEY`     | the free fallback classifier leg (Groq, `openai/gpt-oss-20b`, one strict-schema POST for both verdicts) — the *actual* interrupt/completeness labels while the TypeSafe waitlist stays closed | Without it (and without a TypeSafe key) the same `classifier: DEGRADED — no TYPESAFE_API_KEY; …` floor line prints [byte-identical, code-verified]. With it, one boot line names the leg openly: `classifier: Groq fallback — no TYPESAFE_API_KEY; the free Groq leg is active (openai/gpt-oss-20b); interrupt labels agree with the VAD floor on degradation (accelerator-only); confidence is uncalibrated and latency unverified until probed` [code-verified]. Its confidence is *uncalibrated* (generator self-report — none is claimed); measure the leg once the key exists: `GROQ_API_KEY=… backend/.venv/bin/python backend/scripts/classifier_probe.py --provider groq` |
| `DEEPGRAM_API_KEY` | real streaming STT (Deepgram, ticket 22): the transport streams partials over the wire, and the voice turn acts on the committed final — key from console.deepgram.com (free, no card, credit does not expire) | Boot note `stt: no streaming STT key — set DEEPGRAM_API_KEY … or NEBIUS_API_KEY`; a voice turn ends `stopped` with the labelled reason naming both missing legs — never a fabricated transcript [code-verified] |

Optional overrides (all env, all optional): `NEBIUS_BASE_URL`,
`NEBIUS_TIER1_MODEL`, `NEBIUS_STT_MODEL`, `DEEPGRAM_STT_MODEL` (default
`nova-3`), `DEEPGRAM_STT_URL` (default
`wss://api.deepgram.com/v1/listen`), `TYPESAFE_MODEL`, `TYPESAFE_URL`,
`GROQ_CLASSIFIER_MODEL`, `GROQ_CLASSIFIER_URL`,
`THERA_SETTINGS_PATH` (settings file location).

> Note for step 6 of the checklist: with no `NEBIUS_API_KEY` you can still
> verify the full wire shape (goals flow, chat records land, HUD states
> flip) — you just see the labelled honest failure instead of an executed
> action. The key-less path is accepted as a pass for the degraded branch
> and marked **[live-only with keys]** for the executed branch.

## 3. Launch

```bash
PORT=5173 npm run serve &        # HUD static server — tauri.conf devUrl expects :5173 (serve.mjs defaults to 5179)
npm run tauri dev                # the shell; spawns the sidecar via the dev stand-in
```

- The sidecar is `src-tauri/binaries/thera-backend-x86_64-unknown-linux-gnu`,
  a dev stand-in shell script that runs the **real** composition root
  (`backend/scripts/thera_backend.py`); `tauri build` later swaps in the
  packed binary. The shell actually spawns the *copied* stand-in from
  `src-tauri/target/debug/thera-backend`, so the script locates the repo by
  walking up from its own directory (no fixed placement assumed). Its stderr
  (the honest boot notes) goes to the shell log only, not the HUD.
- First run seeds `~/.thera/settings.json` with the seven conservative
  defaults (all machine-risk flags off, `voice_capture` off) [code-verified].
- **Headless alternative** (good for the degraded branches; no shell needed):

```bash
source backend/.venv/bin/activate
python backend/scripts/thera_backend.py            # stdin JSON lines, stdout JSON frames
# or with a dev goal run once at boot (repeatable, FIFO):
python backend/scripts/thera_backend.py --goal "open the browser"
```

Observed boot transcript — flag ON (this exact machine, PortAudio absent —
the degradation path doing its job) **[code-verified]**; the flag-OFF line is
shown separately below (also [code-verified]):

```
voice capture: no-device: PortAudio library not found
[thera-backend] voice capture: DEGRADED — no-device: PortAudio library not found; the typed path is fully functional
[thera-backend] classifier: DEGRADED — no TYPESAFE_API_KEY; interrupt labels agree with the VAD floor (accelerator-only), no fabricated confidence
[thera-backend] tier-1: no NEBIUS_API_KEY; typed goals fail honestly per turn (STOPPED + verdict record), never fabricated plans
[thera-backend] machine-risk flags: prewarm_cdp=off native_x11=off (spawn fallback stays exact when off)
[thera-backend] real backend up — serving sidecar protocol (stdin: HUD cancels, typed-goal invoke, utterance barge-in)
```

Flag OFF instead prints this line (verified separately), and none of the
`voice capture` lines above:

```
[thera-backend] voice capture: off (settings flag voice_capture=false; enable it in ~/.thera/settings.json plus the [audio] extra)
```

When the mic arrives and the flag is on with the extra installed, the
boot note instead reads `voice capture: enabled; mic capture loop started on
its own thread (endpointing decides turn ends)` [code-verified wording,
live-only run].

## 4. Try-it checklist

One line per step. Fill in **Result/Notes** by actually running each —
each is labelled where the desktop matters.

| # | Do this | Expected result (landed wording) | Result/Notes |
|---|---------|----------------------------------|--------------|
| 1 | **Type a goal.** Headless: send `{"type":"invoke","goal":"<your goal>"}` on stdin (Tauri: more room once built). With keys: the HUD `listening` state, then grounded plan + executed action. | `{"state":"listening","transcript":…}` → executes (=success) or `stopped` with the exact planning failure. | — |
| 2 | Check the **chat log shows transcript → plan → verdict.** | A `transcript` chat record lands per goal, then `verdict` records (`succeeded:false, detail:"NEBIUS_API_KEY is not set…"` without keys) — full chain with keys [live-only]. | — |
| 3 | **Queue a second goal mid-sequence** — invoke again while step 1's turn is in flight. | `TypedGoalQueued`: "a turn is in flight; goal joined the deferred FIFO (auto-drains after it)"; the in-flight turn's drain runs it FIFO, HUD-visible [code-verified: join+drain path; live-timing live-only]. | — |
| 4 | **Barge-in "stop".** Headless: `{"type":"utterance","transcript":"stop"}`. | **With** `TYPESAFE_API_KEY`: mid-flight the turn ends as `{"state":"stopped","detail":"aborted by user"}` plus a verdict record; the `AbortToken`'s kill is `controller.kill_current_step` (composition root, ticket 18). **Without** the key (classifier degraded): the stop is absorbed as `Ignore` labelled degraded — logged at the classifier's stderr stage line, zero wire frames; the ASR-acknowledged exception, not silence-by-bug. Steer variant ("actually open `<x>` instead") same split: interrupt→replan with keys; labeled no-op without [code-verified: the degraded path; the real audio-keyboard umb UX is live-only]. | — |
| 5 | **Speak a goal with the mic.** Requires the `audio` extra, `libportaudio2`, and `voice_capture: true`. | Boot note `voice capture: enabled; mic capture loop started…`; at speech onset the turn runs endpointing (decides turn end), then the pipeline hits the **STT stub** and emits `stopped` with the Parakeet-not-implemented detail. **Streaming Parakeet STT is NOT implemented** — the voice path never invents a transcript; step-by-step: endpointing runs live, transcript does not until the transport swap [code-verified wording; live-only hardware]. | — |
| 6 | **Toggle vision off and hit a canvas app** (the canvas + no-a11y case). | The Vision-Gate record carries the exact message: ``The app '<app>' is a canvas app and doesn't support accessibility. Please turn on vision for actions on it.`` — and enabling vision shows the cost disclosure [code-verified wording; live-only see-it-on-screen]. | — |
| 7 | **Corrupt `~/.thera/settings.json`** (e.g. `"voice_capture": 5`). | Boot keeps running on defaults with one labelled line: `settings: settings file <path>: setting 'voice_capture' must be a boolean, got int; using defaults` — corrupt data claims nothing. Fix = move/replace the file, then restart the backend (the sidecar reads settings once at boot). **[code-verified]** | — |
| 8 | **Deny the mic path deliberately:** remove the `audio` extra (`pip uninstall sounddevice webrtcvad-wheels`) or make the device unreachable. | One labelled line per attempt and nothing else: `voice capture: DEGRADED — audio-extra-missing: …; the typed path is fully functional` / `no-device` / `device-busy` / `permission-denied` / `open-failed`; app stays up [device cases are live-only]. | — |
| 9 | `Ctrl-C` / exit the shell. | Sidecar detects stdin EOF: `stdin EOF — shell is gone; sidecar exiting` [code-verified]. | — |

`Result/Notes` rows stay blank until the checker writes their own result —
that's the human acceptance gate of this ticket.

---

## 5. Honest pending (verified against this branch's code)

- **Streaming STT is real when `DEEPGRAM_API_KEY` is set** (ticket 22: the
  Deepgram streaming transport behind the frozen `STTTransport` seam — the
  probe leg is `backend/scripts/stt_probe.py`): the transport streams
  partials over the wire, and the voice turn acts on the committed final;
  no key stays exactly as
  before, labelled `stopped` never invented transcripts. Step 5's full
  "goal spoken and executed" additionally needs the Tier-1 key for planning;
  no other code (capture, endpointing, chain) changes hands. The
  Parakeet-via-Nebius transport remains the stub (design intent, below).
- Endpointing/barge-in latency numbers are **design targets, not measured**
  (A5) until measured live with real keys and hardware.
- HUD rendering of the new frames/notes (chat verdicts, queued goals,
  degraded states) is live-only; headless wires show the same frames
  verbatim on stdout.
- Success-noise cases for the labelled degradations (`device-busy`,
  `permission-denied`, plus the extra-missing case) are message-classified
  by synthetic tests per B3 — the real PortAudio message wording is
  hardware/live-only to confirm.
