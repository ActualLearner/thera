# Architecture

```mermaid
flowchart LR
    subgraph shell ["Shell (Rust, src-tauri)"]
        keeper[backend.rs]
    end
    subgraph windows ["Windows (Preact, src)"]
        main[main window]
        chip
    end
    subgraph backend ["Backend (Python, backend/thera)"]
        service --> engine
        service --> voice
        engine --> planner & policy & history
        engine --> desktop
    end
    windows <-- "commands, events" --> shell
    keeper <-- "JSON lines on stdin and stdout" --> service
    planner --> Groq
    voice --> speech[Deepgram or Groq]
    desktop --> X11
```

## One goal, from start to end

```text
submit "put my browser on the left"                      service.py → engine.py
  snapshot: installed apps, open windows, folders        desktop/session.py
  earlier turns that are recent or share words           history.py
  ask the model for a plan                               planner.py
    [place_window_left w2]                               plan.py
  admit every step, or stop before the first one         policy.admit → moves.py
  collect the questions and ask them together            policy.question
  carry out move by move                                 desktop/session.py, x11.py
    ask again if the window in front is a surprise       policy.question
    a step failed: one new plan for the rest
  save the turn                                          history.py
```

Everything runs on one asyncio loop, and a goal is one task. Stop cancels the task, which ends
whatever it is waiting for.

## The rules that hold it together

- **The model proposes, the policy decides.** A plan is data from outside: the model has read
  window titles, which any web page can set. `policy.py` is the only way from a step to a move,
  and only moves reach the desktop. See [ADR-0012](adr/0012-one-policy.md).
- **The backend owns all state.** The windows show the events they get and send commands. They
  can be closed, reloaded or started late: `hello` brings a window up to date.
- **One protocol.** `backend/thera/protocol.py` defines every message. `scripts/protocol` writes
  `src/protocol.ts` from it, and `scripts/check lint` fails when they differ. The shell passes
  messages through and reads only the shortcut.
- **The backend ends when its stdin closes**, so it never outlives the shell. If it crashes, the
  shell starts it again, and after four failures in a row the window says so.
- **Problems are sentences.** A failure that a user can meet is a `TheraError` with a message
  that names the cause and the way out. Anything else is a bug: it goes to the log, and the turn
  ends as failed.

## Where things are

```text
backend/thera/
├── plan.py, planner.py       what a plan is, and asking for one
├── policy.py, moves.py       what may happen, and what it is called
├── engine.py                 one goal at a time, the queue, stopping
├── hearing.py                what a sentence means while Thera is busy
├── voice.py, microphone.py, speech.py     listening, recording, transcribing
├── history.py, settings.py, login.py      files in ~/.thera, and start on login
├── protocol.py, service.py, __main__.py   messages in, messages out
└── desktop/                  apps, windows, keys and commands
backend/tests/                world.py has the fakes, pretend.py a server and apps
src/                          the windows; demo.ts plays every state in a browser
test/                         the windows' tests; pretend.ts plays the backend
src-tauri/src/                the shell
```

## Files on the user's machine

All in `~/.thera`, or in `THERA_HOME`:

| File | Content |
|---|---|
| `settings.json` | Choices made in Settings. A value that no longer fits falls back to its default |
| `keys.json` | Keys, readable only by the user. A planner key is sent only to the server it was entered for |
| `history.db` | Finished turns (SQLite), with a word index for search |
| `log.txt` | What failed, without goals, titles or keys. At most 1 MB |

Start on login is an entry in `~/.config/autostart`.
