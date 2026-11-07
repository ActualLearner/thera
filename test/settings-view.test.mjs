import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 26: the Settings page view model. Pure logic only — the DOM wiring is
// covered in settings.test.mjs and the backend frame in test_composition.py.

import {
  BOOT_ONLY_FIELDS,
  DATA_PATHS,
  KEY_LEGS,
  SETTINGS_DEFAULTS,
  STORED_ONLY_FIELDS,
  clockTime,
  corruptSettings,
  dataRow,
  keyRow,
  keysChangeNote,
  keysModeLabel,
  keysSummary,
  keysUnavailable,
  legsUpLabel,
  saveNote,
  settingRow,
  settingsFields,
  settingsSummary,
  shortPath,
  storedLabel,
  storeWarnings,
} from '../src/hud/settings-view.js';

const NOW = 1_700_000_000;

function leg(overrides = {}) {
  return {
    leg: 'stt',
    provider: 'Deepgram',
    env: 'DEEPGRAM_API_KEY',
    present: false,
    masked: null,
    stored: false,
    source: 'absent',
    last_probe: null,
    ...overrides,
  };
}

function keysFrame(overrides = {}) {
  return {
    keys: {
      path: '/home/you/.thera/keys.json',
      store: { status: 'ok', reason: null, mode: '0600' },
      legs: [
        leg({
          leg: 'stt',
          provider: 'Deepgram',
          env: 'DEEPGRAM_API_KEY',
          present: true,
          masked: '••••••••7f2a',
          stored: true,
          source: 'key file',
          last_probe: { status: 'ok', at: NOW, detail: null },
        }),
        leg({
          leg: 'classifier',
          provider: 'Groq',
          env: 'GROQ_API_KEY',
          present: true,
          masked: '••••••••c41d',
          stored: true,
          source: 'key file',
          last_probe: { status: 'ok', at: NOW, detail: null },
        }),
        leg({
          leg: 'planner',
          provider: 'Nebius Token Factory',
          env: 'NEBIUS_API_KEY',
          present: true,
          masked: '••••••••9b02',
          stored: true,
          source: 'key file',
          last_probe: { status: 'ok', at: NOW, detail: null },
        }),
      ],
      count: 3,
      stored: 3,
      ...overrides,
    },
  };
}

function settingsFrame(overrides = {}) {
  return {
    settings: {
      path: '/home/you/.thera/settings.json',
      home: '/home/you',
      values: { ...SETTINGS_DEFAULTS },
      boot_values: { ...SETTINGS_DEFAULTS },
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

// --------------------------------------------------------------------------
// Keys: states, counts, sources
// --------------------------------------------------------------------------

test('an absent leg is absent, not untested, and offers Connect', () => {
  const summary = keysSummary({ keys: { legs: KEY_LEGS.map((id) => leg({ leg: id })) } });
  assert.equal(summary.ok, true);
  assert.equal(summary.legsUp, 0);
  assert.equal(summary.head.label, 'no legs up');
  assert.equal(summary.head.tone, 'attention');
  for (const row of summary.legs) {
    assert.equal(row.state, 'absent');
    assert.equal(row.tag, 'absent');
    assert.equal(row.masked, 'no key');
    assert.equal(row.sourceText, 'not connected');
    assert.equal(row.probeText, '');
    assert.deepEqual(row.actions, ['connect']);
    assert.match(row.detail, /end stopped/);
  }
});

test('a present key with no probe is untested and counts as up, with no green', () => {
  const frame = keysFrame();
  frame.keys.legs[0].last_probe = null;
  const row = keysSummary(frame).legs[0];
  assert.equal(row.state, 'untested');
  assert.equal(row.tag, 'not tested');
  assert.equal(row.tone, 'stop');
  assert.equal(row.up, true);
  assert.match(row.detail, /has not been probed/);
});

test('a successful probe is live, except the classifier which is fallback', () => {
  const summary = keysSummary(keysFrame());
  const [stt, classifier, planner] = summary.legs;
  assert.equal(stt.state, 'live');
  assert.equal(stt.tone, 'ok');
  assert.equal(classifier.state, 'fallback');
  assert.equal(classifier.tone, 'warn');
  assert.equal(classifier.tag, 'fallback');
  assert.match(classifier.detail, /uncalibrated/);
  assert.equal(planner.state, 'live');
  assert.equal(summary.legsUp, 3);
  assert.equal(summary.head.label, '3 legs up');
  assert.equal(summary.head.tone, 'live');
});

test('rejected and unreachable legs are up in presence but not in the count', () => {
  const frame = keysFrame();
  frame.keys.legs[0].last_probe = {
    status: 'rejected',
    at: NOW,
    detail: 'HTTP 401: invalid api key',
  };
  frame.keys.legs[2].last_probe = {
    status: 'unreachable',
    at: NOW,
    detail: 'ConnectError: name resolution failed',
  };
  const summary = keysSummary(frame);
  const [stt, , planner] = summary.legs;
  assert.equal(stt.present, true);
  assert.equal(stt.up, false);
  assert.equal(stt.tag, 'rejected');
  assert.equal(stt.detail, 'HTTP 401: invalid api key');
  assert.equal(planner.tag, 'unreachable');
  assert.equal(planner.up, false);
  assert.equal(summary.legsUp, 1, 'only the classifier is up');
  assert.equal(summary.head.label, '1 leg up');
  assert.equal(summary.head.tone, 'attention');
});

test('an environment key over a stored key is named, never silently shadowed', () => {
  const frame = keysFrame();
  frame.keys.legs[0].source = 'environment';
  frame.keys.legs[0].stored = true;
  const row = keysSummary(frame).legs[0];
  assert.equal(row.shadowed, true);
  assert.equal(row.sourceText, 'environment · overrides stored key');
});

test('stored counts file-backed keys only, distinct from legs up', () => {
  const frame = keysFrame({ stored: 1 });
  frame.keys.legs[1].source = 'environment';
  frame.keys.legs[1].stored = false;
  const summary = keysSummary(frame);
  assert.equal(summary.legsUp, 3);
  assert.equal(summary.stored, 1);
  assert.equal(storedLabel(summary), '1 stored');
});

test('the keys mode line comes from the frame, not the 0600 policy', () => {
  const frame = keysFrame();
  frame.keys.store = { status: 'ok', reason: null, mode: '0644' };
  assert.equal(keysModeLabel(keysSummary(frame)), 'mode 0644');

  const missing = keysFrame();
  missing.keys.store = { status: 'missing', reason: null, mode: null };
  assert.equal(keysModeLabel(keysSummary(missing)), 'not created yet');

  assert.equal(keysModeLabel(null), 'mode …');
  assert.equal(keysModeLabel(keysUnavailable('no bridge')), 'mode unknown');
});

test('a frame missing a leg is unavailable, never three invented absences', () => {
  const summary = keysSummary({ keys: { legs: [leg({ leg: 'stt' })] } });
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /missing leg/);
  assert.deepEqual(summary.legs, []);
});

test('no keys frame at all is unavailable with a named reason', () => {
  assert.equal(keysSummary(null).ok, false);
  assert.match(keysSummary(null).reason, /no keys frame/);
  assert.equal(keysUnavailable('bridge missing').head.label, 'keys unavailable');
});

test('the transient testing state is local and still names no result', () => {
  const summary = keysSummary(keysFrame());
  const raw = summary.legs[0];
  const frame = keysFrame();
  const row = keyRow(frame.keys.legs[0], { testing: true });
  assert.equal(row.tag, 'testing…');
  assert.equal(row.probeText, 'testing…');
  assert.equal(row.state, raw.state);
  assert.match(row.detail, /Probing/);
});

test('probe time is rendered from the real timestamp', () => {
  const time = clockTime(NOW);
  assert.match(time, /^\d\d:\d\d$/);
  const row = keysSummary(keysFrame()).legs[0];
  assert.equal(row.probeText, `probed ${time}`);
});

test('an unrecognised probe status is labelled, never coerced into a real one', () => {
  const frame = keysFrame();
  frame.keys.legs[0].last_probe = { status: 'maybe', at: NOW, detail: null };
  const row = keysSummary(frame).legs[0];
  assert.equal(row.state, 'unknown');
  assert.equal(row.tag, 'unknown result');
  assert.equal(row.tone, 'stop');
  assert.equal(row.up, false);
  assert.match(row.detail, /does not recognise/);
});

test('a stored key change is named, and a refusal keeps its reason', () => {
  const stored = keysSummary(
    keysFrame({ last_change: { leg: 'planner', action: 'set', changed: true, reason: null } }),
  );
  assert.equal(keysChangeNote(stored).tone, 'ok');
  assert.match(keysChangeNote(stored).text, /Nebius Token Factory/);
  assert.match(keysChangeNote(stored).text, /Stored/);

  const refused = keysSummary(
    keysFrame({
      last_change: {
        leg: 'planner',
        action: 'set',
        changed: false,
        reason: 'could not write keys: Permission denied',
      },
    }),
  );
  assert.equal(keysChangeNote(refused).tone, 'warn');
  assert.match(keysChangeNote(refused).text, /No change/);
  assert.match(keysChangeNote(refused).text, /Permission denied/);
  assert.equal(keysChangeNote(keysSummary(keysFrame())), null);
});

test('labels pluralise honestly', () => {
  assert.equal(legsUpLabel(0), 'no legs up');
  assert.equal(legsUpLabel(1), '1 leg up');
  assert.equal(legsUpLabel(2), '2 legs up');
});

// --------------------------------------------------------------------------
// Settings values, boot-only vs stored-only
// --------------------------------------------------------------------------

test('a boot-only switch that differs from the boot snapshot applies next launch', () => {
  const summary = settingsSummary(
    settingsFrame({
      values: { ...SETTINGS_DEFAULTS, voice_capture: true },
      boot_values: { ...SETTINGS_DEFAULTS, voice_capture: false },
    }),
  );
  const row = settingRow(summary, 'voice_capture');
  assert.equal(row.value, true);
  assert.equal(row.kind, 'boot');
  assert.equal(row.pendingRestart, true);
  assert.deepEqual(row.tag, { text: 'applies next launch', tone: 'warn' });
});

test('an unchanged boot-only switch carries no restart tag', () => {
  const summary = settingsSummary(settingsFrame());
  for (const field of BOOT_ONLY_FIELDS) {
    const row = settingRow(summary, field);
    assert.equal(row.pendingRestart, false, field);
    assert.equal(row.tag, null, field);
  }
});

test('a stored-only value always says it is not wired', () => {
  const summary = settingsSummary(settingsFrame());
  for (const field of STORED_ONLY_FIELDS) {
    const row = settingRow(summary, field);
    assert.equal(row.kind, 'stored', field);
    assert.deepEqual(row.tag, { text: 'stored · not wired', tone: 'stop' }, field);
  }
});

test('a value the frame did not carry is null and the switch is disabled', () => {
  const summary = settingsSummary(settingsFrame({ values: {} }));
  const row = settingRow(summary, 'voice_capture');
  assert.equal(row.value, null);
  assert.equal(row.disabled, true);
});

test('a corrupt settings store is unavailable with its real reason', () => {
  const summary = settingsSummary(
    settingsFrame({
      store: {
        status: 'corrupt',
        reason: 'settings file /home/you/.thera/settings.json: setting voice_capture must be a boolean',
        warnings: [],
      },
    }),
  );
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /voice_capture/);
  assert.equal(corruptSettings(summary), true);
  assert.equal(settingRow(summary, 'voice_capture').disabled, true);
});

test('unknown keys survive as warnings, verbatim', () => {
  const summary = settingsSummary(
    settingsFrame({ store: { status: 'ok', reason: null, warnings: ['unknown setting key(s) kept: future_flag'] } }),
  );
  assert.deepEqual(storeWarnings(summary), ['unknown setting key(s) kept: future_flag']);
  assert.equal(corruptSettings(summary), false);
});

test('a failed write is a note with the backend reason', () => {
  const summary = settingsSummary(
    settingsFrame({
      last_save: { field: 'voice_capture', saved: false, at: null, reason: 'could not write settings: Permission denied' },
    }),
  );
  const note = saveNote(summary);
  assert.equal(note.tone, 'warn');
  assert.match(note.text, /Not saved/);
  assert.match(note.text, /Permission denied/);
});

test('a successful write is a note with the real time', () => {
  const summary = settingsSummary(
    settingsFrame({ last_save: { field: 'voice_capture', saved: true, at: NOW, reason: null } }),
  );
  const note = saveNote(summary);
  assert.equal(note.tone, 'ok');
  assert.equal(note.text, `Saved ${clockTime(NOW)}`);
});

test('a refused write for a field tags the row not saved, not applies-next-launch', () => {
  const summary = settingsSummary(
    settingsFrame({
      values: { ...SETTINGS_DEFAULTS, voice_capture: true },
      boot_values: { ...SETTINGS_DEFAULTS, voice_capture: false },
      last_save: {
        field: 'voice_capture',
        saved: false,
        at: null,
        reason: 'refusing to overwrite corrupt settings',
      },
    }),
  );
  const row = settingRow(summary, 'voice_capture');
  assert.equal(row.pendingRestart, false);
  assert.equal(row.saveFailed, true);
  assert.deepEqual(row.tag, { text: 'not saved', tone: 'warn' });
  assert.equal(settingRow(summary, 'prewarm_cdp').saveFailed, false);
});

test('no write attempt means no save note', () => {
  assert.equal(saveNote(settingsSummary(settingsFrame())), null);
});

test('settings fields keep schema order and never invent missing values', () => {
  const summary = settingsSummary(settingsFrame({ values: { voice_capture: true } }));
  const fields = settingsFields(summary);
  assert.deepEqual(fields, [
    { field: 'vision_toggle', value: null },
    { field: 'input_modes', value: null },
    { field: 'vision_needed_popup_toggle', value: null },
    { field: 'voice_verbosity', value: null },
    { field: 'prewarm_cdp', value: null },
    { field: 'native_x11', value: null },
    { field: 'voice_capture', value: true },
  ]);
});

// --------------------------------------------------------------------------
// Paths and Data rows
// --------------------------------------------------------------------------

test('paths shorten to ~ only when the frame home proves it', () => {
  assert.equal(shortPath('/home/you/.thera/keys.json', '/home/you'), '~/.thera/keys.json');
  assert.equal(shortPath('/home/you', '/home/you'), '~');
  assert.equal(shortPath('/srv/thera/keys.json', '/home/you'), '/srv/thera/keys.json');
  assert.equal(shortPath('/home/you/.thera/keys.json', null), '/home/you/.thera/keys.json');
  assert.equal(shortPath('', '/home/you'), '');
});

test('all four Data rows copy the real path, and none is a dead action', () => {
  const summary = settingsSummary(settingsFrame());
  for (const key of DATA_PATHS) {
    const row = dataRow(summary, key);
    assert.equal(row.copyable, true, key);
    assert.match(row.display, /^~\//, key);
    assert.match(row.absolute, /^\//, key);
  }
});

test('a missing path is labelled, not guessed', () => {
  const summary = settingsSummary(settingsFrame({ paths: { keys: '/home/you/.thera/keys.json' } }));
  const row = dataRow(summary, 'profile');
  assert.equal(row.absolute, null);
  assert.equal(row.display, 'path unavailable');
  assert.equal(row.copyable, false);
});

test('no settings frame at all is unavailable', () => {
  const summary = settingsSummary(undefined);
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /no settings frame/);
  assert.equal(settingsSummary({ settings: {} }).ok, false);
});

test('a store status that is neither ok nor missing is unavailable, not clean', () => {
  const summary = settingsSummary(
    settingsFrame({ store: { status: 'weird', reason: null, warnings: [] } }),
  );
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /settings store is weird/);
});
