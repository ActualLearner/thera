# 27: BYOK — per-leg key store, precedence, probe

**Status:** merged `eabbb30` (squash of `2bccca5`) — see What shipped below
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

## What shipped

- `backend/thera/keys.py`: `KeyStore` (`~/.thera/keys.json`, atomic 0600,
  corrupt/unreadable claims nothing), `resolve_key` (explicit → env → key
  file → absent, source reported), `probe_key` (one real minimal GET per leg:
  `ok` / `rejected` with provider text / `unreachable`, no cached green).
- Boot resolves all three legs through the store; `StreamingSTT.from_env`
  gained the explicit key override; the classifier fallback and planner take
  key-file keys.
- Sidecar commands `keys_status` / `keys_set` / `keys_remove` / `keys_probe`
  → a `keys` frame (`keys-event`) carrying path, store state and per-leg
  source + mask + last probe. Key material never appears beyond the mask; the
  Rust `SecretKey` newtype redacts `Debug` so `send_command`'s failure log is
  safe; the stdin loop never logs raw lines and the parser never echoes a key.
- Hot-swap: a successful set/remove reconfigures the live STT, planner,
  endpointing accelerator and barge-in classifier through the same builders
  boot used, so the next turn (voice or typed) uses the new key with no
  restart. A failed write or no-op remove swaps nothing. Replacing/removing a
  key clears that leg's cached probe, and a probe that finishes after the key
  changed is discarded, so an old `ok` can never vouch for a new key.
- `KeysChanged.changed` is False for a refused write or a no-op remove.

Live probes remain unverified against Deepgram/Groq/Nebius without real keys.
