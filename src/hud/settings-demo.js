/**
 * Thera HUD — Settings page demo frames.
 *
 * `?demo=1` on settings.html renders these canned frames so the page can be
 * reviewed with no Agent Backend. Confined to demo mode: real mode never
 * substitutes them for a store it could not read. Shapes match `keys_frame`
 * and `settings_frame` in backend/thera/composition.py.
 *
 * Review hooks (like the mockups): `?keys=absent` / `?keys=rejected`.
 */

function at(now, offset) {
  return now - offset;
}

function demoLeg({
  leg,
  provider,
  env,
  present,
  masked,
  source = 'key file',
  stored = present,
  probe = null,
}) {
  return {
    leg,
    provider,
    env,
    present,
    masked,
    stored,
    source,
    last_probe: probe,
  };
}

/**
 * @param {'ok'|'absent'|'rejected'} mode
 * @param {number} now seconds since the epoch
 */
export function demoKeysFrame(mode = 'ok', now = Date.now() / 1000) {
  const live = (offset = 0) => ({ status: 'ok', at: at(now, offset), detail: null });
  const legs =
    mode === 'absent'
      ? [
          demoLeg({
            leg: 'stt',
            provider: 'Deepgram',
            env: 'DEEPGRAM_API_KEY',
            present: false,
            masked: null,
            source: 'absent',
            stored: false,
          }),
          demoLeg({
            leg: 'classifier',
            provider: 'Groq',
            env: 'GROQ_API_KEY',
            present: false,
            masked: null,
            source: 'absent',
            stored: false,
          }),
          demoLeg({
            leg: 'planner',
            provider: 'Nebius Token Factory',
            env: 'NEBIUS_API_KEY',
            present: false,
            masked: null,
            source: 'absent',
            stored: false,
          }),
        ]
      : [
          demoLeg({
            leg: 'stt',
            provider: 'Deepgram',
            env: 'DEEPGRAM_API_KEY',
            present: true,
            masked: '••••••••7f2a',
            probe: live(120),
          }),
          demoLeg({
            leg: 'classifier',
            provider: 'Groq',
            env: 'GROQ_API_KEY',
            present: true,
            masked: '••••••••c41d',
            probe: live(120),
          }),
          demoLeg({
            leg: 'planner',
            provider: 'Nebius Token Factory',
            env: 'NEBIUS_API_KEY',
            present: true,
            masked: '••••••••9b02',
            probe:
              mode === 'rejected'
                ? {
                    status: 'rejected',
                    at: at(now, 120),
                    detail: 'HTTP 401: invalid api key',
                  }
                : live(300),
          }),
        ];
  const up = legs.filter(
    (leg) => leg.present && (leg.last_probe === null || leg.last_probe.status === 'ok'),
  ).length;
  return {
    keys: {
      path: '/home/you/.thera/keys.json',
      store: { status: 'ok', reason: null, mode: '0600' },
      legs,
      count: up,
      stored: legs.filter((leg) => leg.stored).length,
      last_change: null,
    },
  };
}

/** The seven values the approved mockup shows, with paths under a real home. */
export function demoSettingsFrame(now = Date.now() / 1000) {
  const values = {
    vision_toggle: false,
    input_modes: 'hold-to-talk',
    vision_needed_popup_toggle: true,
    voice_verbosity: 'smart-on-error',
    prewarm_cdp: false,
    native_x11: false,
    voice_capture: true,
  };
  return {
    settings: {
      path: '/home/you/.thera/settings.json',
      home: '/home/you',
      values,
      boot_values: { ...values },
      store: { status: 'ok', reason: null, warnings: [] },
      last_save: null,
      paths: {
        keys: '/home/you/.thera/keys.json',
        settings: '/home/you/.thera/settings.json',
        profile: '/home/you/.thera/pc_profile.json',
        episodes: '/home/you/.thera/memory/episodes.db',
      },
      generated_at: now,
    },
  };
}
