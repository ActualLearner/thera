# 27: BYOK — per-leg key store, precedence, probe

**Status:** backlog — parallel with 26
**Blocked by:** none
**Source:** approved BYOK design in `docs/design/README.md` § Keys.

## What to build

Backend, additive:

- `~/.thera/keys.json`, mode 0600, atomic write (temp + rename), three fields:
  `stt`, `classifier`, `planner`. Never in `settings.json`, never logged.
- Resolution order: explicit argument → shell env (`DEEPGRAM_API_KEY`,
  `GROQ_API_KEY`, `NEBIUS_API_KEY`) → key file → absent. The resolved source
  is reported (`environment` / `key file` / `absent`) for the UI.
- `compose()` already accepts explicit keys; wire the resolver without changing
  `contracts.py`.
- STT selection (`StreamingSTT.from_env()`) gains an explicit key parameter.
- Probe command: one real, minimal request per leg; returns `ok` / `rejected`
  (provider error verbatim) / `unreachable` with a timestamp. No cached green.
- Shell commands: `keys_status`, `keys_set`, `keys_remove`, `keys_probe`.
  No key material in any response beyond the last 4.

## Acceptance criteria

- pytest: resolver precedence, 0600 mode, atomic write, corrupt file is
  ignored (not crashed on), no key in logs, probe mapping.
- `contracts.py` 0-line diff; mypy clean.
- Live probes only with real keys; keyless tests use a local stub.
- UI wiring lands with 26.
