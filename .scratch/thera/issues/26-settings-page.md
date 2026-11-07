# 26: Settings — the truth, with BYOK

**Status:** in progress — ready for review (ticket-26-settings → integration/hud-v3)
**Blocked by:** 24 (shell + tokens) — done; BYOK key store (27) for the
Connect path — done (`eabbb30`, `keys` frame + hot-swap)
**Source:** approved `docs/design/mockups/settings.html`, README §4 Settings + Keys.

## What to build

- New `settings.html` + `settings.js` in the same shell. Sections: Providers,
  Voice, Vision, Machine risk, Data on this machine. Sticky section index
  ≥1080px.
- Providers: three legs, each naming its env var, state (`live` / `fallback` /
  `absent` / `rejected`), masked key, source, last probe, `Test` / `Replace` /
  `Remove`; `Connect` when absent. Head status, rail block and stored-key count
  driven by the same state.
- Voice: capture switch is the only capture control; input mode and verbosity
  stay `stored · not wired`. Vision: disclosure dialog before enable, preview
  link. Machine risk: two flags off by default with their fallback copy.
- Data: keys path (0600), settings (7 fields, no secrets), profile, episodes,
  with real copy-path actions.
- Settings read/write through the existing backend settings surface; no new
  secrets in `settings.json`.
- Sidebar gains the Settings row.

## Acceptance criteria

- Key states and dialogs covered by node tests (pure view model) + headless
  interaction pass; removing a key updates head, rail and count.
- `backend/thera/contracts.py` 0-line diff; settings schema unchanged.
- Screenshot parity at 1280×860 dark + light.
