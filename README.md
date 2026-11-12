# Thera

**Your desktop, on voice.**

Thera turns spoken and typed goals into actions on your Linux desktop. Follow
each step in the console, interrupt a running turn, or queue the next goal.
A small companion chip keeps Thera within reach while you work.

## What works today

- **Desktop planning:** Groq turns a goal into validated, ordered actions.
- **Console:** real transcripts, expandable run cards, outcomes, Stop, and a
  queue whose primary action switches between Send and Queue.
- **Voice:** Deepgram streaming transcription with microphone capture enabled
  at launch. The classifier handles interrupt and endpointing decisions.
- **Memory:** a local episode log, search, and a freshly scanned machine profile.
- **Settings:** per-leg keys, live probes, provider failures, and persistent settings.
- **First run and companion chip:** setup routing and `Ctrl+Space` where the
  desktop grants the global shortcut.

The source build is usable for typed goals. Live microphone controls, automatic
recovery/vision, and standalone release packaging are being completed. Input
mode and voice verbosity settings are labelled where they are stored-only.
The **under-one-second voice-to-action latency is a design target**, not yet a
measured release guarantee.

## Run from source

Requires Linux, Python 3.11+, Node 22+, a current Rust toolchain, and
[Tauri's Linux prerequisites](https://v2.tauri.app/start/prerequisites/#linux).
Desktop automation currently targets X11.

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -e './backend[dev,audio]'
npm install
```

Add `GROQ_API_KEY` to the checkout-root `.env` to enable typed planning. Add
`DEEPGRAM_API_KEY` for streaming voice. You can also connect per-leg keys in
Settings. Exported variables override `.env`; stored keys are the next fallback.
See [`.env.example`](.env.example) for model and path options. Keep keys private;
`.env` is ignored by git.

Start the frontend server and desktop shell in separate terminals:

```bash
PORT=5173 npm run serve
npm run tauri dev
```

The first-run page opens automatically. Configure voice and providers there,
then open the console. `Ctrl+Space` opens the companion chip when the shortcut
is available on your desktop.

For a browser preview with labelled sample data, run `npm run serve` and open
`http://localhost:5179/?demo=1`.

## Providers and local data

| Leg | Current provider | Configuration |
|---|---|---|
| Planner | Groq (`openai/gpt-oss-20b`) | `GROQ_API_KEY`, or planner key in Settings |
| Speech-to-text | Deepgram (`nova-3`) | `DEEPGRAM_API_KEY`, or speech key in Settings |
| Classifier | TypeSafe/Jev, with historical Groq fallback | TypeSafe variables in `.env.example`, or classifier key in Settings |

A dedicated free Jev-like classifier is being evaluated. Provider access and
allowances belong to each account: Groq offers a free plan; Deepgram's signup
credit is finite. A missing key produces a named failure rather than a fake
successful turn.

Settings, keys and memory live under `~/.thera/`. Keys are stored separately
in an atomic `0600` file and are never included in transcript records. Provider
requests send the information needed for the goal, including the machine
profile used by the planner. This is a hosted-provider application with local
memory, rather than an offline assistant.

## Development

```bash
npm test
cd backend
.venv/bin/python -m pytest -q
.venv/bin/python -m mypy
```

Rust checks run from `src-tauri/`: `cargo check --all-targets` and `cargo test`.

Domain language and decisions: [`CONTEXT.md`](CONTEXT.md), [`docs/adr/`](docs/adr/).
Architecture: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
Runbook: [`docs/runbook-first-run.md`](docs/runbook-first-run.md).
Local tickets and implementation history: [`.scratch/thera/`](.scratch/thera/).

## License

Thera is proprietary. Commercial use, hosting, or resale requires a paid
license. See [`LICENSE`](LICENSE). Contact: hello@thera.sh.
