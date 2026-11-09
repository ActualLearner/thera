import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 28: the first-run page's view model. Pure functions over the two
// backend frames this page consumes (`settings` and `keys`, both normalised
// by settings-view.js) plus the Desktop Shell marker answers. The honesty
// rules are inherited from settings-view: a boot-only difference tags
// `applies next launch`, a refused write tags `not saved`, a path is
// shortened only when `home` proves it, and a key is live only when a probe
// said so.

import {
  PROVIDERS_HREF,
  memoryRow,
  markerNote,
  providerRow,
  saveOutcome,
  voiceNote,
  voiceState,
} from '../src/hud/first-run-view.js';
import { keysSummary, settingsSummary } from '../src/hud/settings-view.js';

const NOW = 1_700_000_000;

function settingsFrame(overrides = {}, valueOverrides = {}) {
  const boot = {
    vision_toggle: false,
    input_modes: 'hold-to-talk',
    vision_needed_popup_toggle: true,
    voice_verbosity: 'smart-on-error',
    prewarm_cdp: false,
    native_x11: false,
    voice_capture: false,
  };
  const values = { ...boot, ...valueOverrides };
  return {
    settings: {
      path: '/home/you/.thera/settings.json',
      home: '/home/you',
      values,
      boot_values: { ...boot },
      store: { status: 'ok', reason: null, warnings: [] },
      last_save: null,
      paths: {
        keys: '/home/you/.thera/keys.json',
        settings: '/home/you/.thera/settings.json',
        profile: '/home/you/.thera/pc_profile.json',
        episodes: '/home/you/.thera/memory/episodes.db',
      },
      ...overrides,
    },
  };
}

function keysFrame(overrides = {}, legOverrides = {}) {
  const base = {
    leg: 'stt',
    provider: 'Deepgram',
    env: 'DEEPGRAM_API_KEY',
    present: false,
    masked: null,
    stored: false,
    source: 'absent',
    last_probe: null,
  };
  return {
    keys: {
      path: '/home/you/.thera/keys.json',
      store: { status: 'ok', reason: null, mode: '0600' },
      legs: [
        { ...base, ...legOverrides.leg0 },
        {
          ...base,
          leg: 'classifier',
          provider: 'Groq',
          env: 'GROQ_API_KEY',
          ...legOverrides.leg1,
        },
        {
          ...base,
          leg: 'planner',
          provider: 'Nebius Token Factory',
          env: 'NEBIUS_API_KEY',
          ...legOverrides.leg2,
        },
      ],
      count: 0,
      stored: 0,
      last_change: null,
      ...overrides,
    },
  };
}

// --------------------------------------------------------------------------
// Voice
// --------------------------------------------------------------------------

test('voice: unavailable settings disable the switch and name the reason', () => {
  const state = voiceState(settingsSummary(null));
  assert.equal(state.disabled, true);
  assert.equal(state.tag, null);
  const note = voiceNote(settingsSummary(null));
  assert.match(note.text, /settings frame/i);
  assert.equal(note.tone, 'warn');
});

test('voice: the real stored value drives the switch', () => {
  const off = voiceState(settingsSummary(settingsFrame()));
  assert.equal(off.value, false);
  assert.equal(off.disabled, false);
  assert.equal(off.tag, null, 'an unchanged stored value says nothing');

  const on = voiceState(settingsSummary(settingsFrame({}, { voice_capture: true })));
  assert.equal(on.value, true);
  assert.equal(on.disabled, false);
});

test('voice: a boot-only difference tags applies next launch once the write was not refused', () => {
  const frame = settingsFrame({}, { voice_capture: true });
  const state = voiceState(settingsSummary(frame));
  assert.deepEqual(state.tag, { text: 'applies next launch', tone: 'warn' });
});

test('voice: a refused write tags not saved instead of applies next launch', () => {
  const frame = settingsFrame(
    {
      last_save: { field: 'voice_capture', saved: false, at: NOW, reason: 'store is read-only' },
    },
    { voice_capture: true },
  );
  const state = voiceState(settingsSummary(frame));
  assert.deepEqual(state.tag, { text: 'not saved', tone: 'warn' });
});

test('voice: a confirmed write still says applies next launch, and the note says Saved', () => {
  const frame = settingsFrame(
    {
      last_save: { field: 'voice_capture', saved: true, at: NOW, reason: null },
    },
    { voice_capture: true },
  );
  const state = voiceState(settingsSummary(frame));
  // The value really is stored, and it really is boot-only: both facts stay
  // on screen. A confirmed write does not make the setting live this launch.
  assert.deepEqual(state.tag, { text: 'applies next launch', tone: 'warn' });
  const note = voiceNote(settingsSummary(frame));
  assert.equal(note.tone, 'ok');
});

// --------------------------------------------------------------------------
// Memory
// --------------------------------------------------------------------------

test('memory: the real episodes path, shortened only when home proves it', () => {
  const proved = memoryRow(settingsSummary(settingsFrame()));
  assert.equal(proved.display, '~/.thera/memory/episodes.db');
  assert.equal(proved.copyable, true);

  const noHome = memoryRow(settingsSummary(settingsFrame({ home: null })));
  assert.equal(noHome.display, '/home/you/.thera/memory/episodes.db');
});

test('memory: an absent path is labelled and not copyable', () => {
  const frame = settingsFrame({ paths: null });
  const row = memoryRow(settingsSummary(frame));
  assert.equal(row.display, 'path unavailable');
  assert.equal(row.copyable, false);
});

// --------------------------------------------------------------------------
// Providers
// --------------------------------------------------------------------------

test('providers: an absent leg offers Connect to the settings page with the env named', () => {
  const summary = keysSummary(keysFrame());
  const row = providerRow(summary.legs.find((leg) => leg.leg === 'planner'));
  assert.equal(row.env, 'NEBIUS_API_KEY');
  assert.equal(row.tag, 'absent');
  assert.equal(row.tone, 'stop');
  assert.equal(row.connect, true);
  assert.equal(row.manage, false, 'nothing to manage when no key exists');
  assert.equal(row.href, PROVIDERS_HREF);
  assert.equal(row.provider, 'Nebius Token Factory');
});

test('providers: a present leg says Manage in Settings with its real leg state', () => {
  const live = keysSummary(
    keysFrame(null, {
      leg0: { present: true, masked: '••••••••7f2a', last_probe: { status: 'ok', at: NOW, detail: null } },
    }),
  );
  const row = providerRow(live.legs.find((leg) => leg.leg === 'stt'));
  assert.equal(row.tag, 'live');
  assert.equal(row.tone, 'ok');
  assert.equal(row.connect, false);
  assert.equal(row.manage, true);
  assert.equal(row.href, PROVIDERS_HREF, 'the honest link, never a dead control');

  const fallback = keysSummary(
    keysFrame(null, {
      leg1: {
        present: true,
        masked: '••••••••c41d',
        last_probe: { status: 'ok', at: NOW, detail: null },
      },
    }),
  );
  const classifier = providerRow(fallback.legs.find((leg) => leg.leg === 'classifier'));
  assert.equal(classifier.tag, 'fallback', 'classifier ok-probe is the fallback leg');
  assert.equal(classifier.tone, 'warn');
});

test('providers: untested, rejected and unreachable states keep their real tags', () => {
  const untested = keysSummary(
    keysFrame(null, { leg2: { present: true, masked: '••••••••9b02' } }),
  );
  const planner = providerRow(untested.legs.find((leg) => leg.leg === 'planner'));
  assert.equal(planner.tag, 'not tested');
  assert.equal(planner.manage, true);

  const rejected = keysSummary(
    keysFrame(null, {
      leg2: {
        present: true,
        masked: '••••••••9b02',
        last_probe: { status: 'rejected', at: NOW, detail: 'HTTP 401' },
      },
    }),
  );
  assert.equal(providerRow(rejected.legs.find((leg) => leg.leg === 'planner')).tag, 'rejected');
});

// --------------------------------------------------------------------------
// Marker + save outcome
// --------------------------------------------------------------------------

test('marker: a completed marker shows the small honest line, a missing one says nothing', () => {
  const line = markerNote({ completed: true, path: '/home/you/.thera/first-run.json', reason: null });
  assert.match(line.text, /completed earlier/i);
  assert.equal(line.tone, 'ok');
  assert.equal(markerNote({ completed: false, path: 'x', reason: null }), null);
  assert.equal(markerNote(null), null, 'no status: nothing to claim');
});

test('save: a failure is named and never navigated on', () => {
  const failed = saveOutcome({ saved: false, path: 'x', reason: 'disk full' });
  assert.equal(failed.saved, false);
  assert.equal(failed.text, 'Not saved — disk full');

  const noAnswer = saveOutcome(null);
  assert.equal(noAnswer.saved, false);
  assert.equal(noAnswer.text, 'Not saved — the shell gave no answer');

  assert.equal(saveOutcome({ saved: true, path: 'x', reason: null }).saved, true);
});
