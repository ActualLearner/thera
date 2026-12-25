import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 25: the Memory page's pure view model. Everything here is a function
// of the real backend frame (`memory_frame` in composition.py) and the clock —
// no DOM, no invented rows, no verdict the store never recorded.

const view = await import('../src/hud/memory-view.js');

const NOW = new Date('2026-10-30T12:00:00').getTime() / 1000;

function episode(overrides = {}) {
  return {
    timestamp: NOW - 60,
    transcript: 'open firefox and search for flights',
    confidence: 0.9,
    rationale: 'the user asked for flights',
    steps: [
      { tool: 'xdg-open', args: { target: 'firefox' } },
      { tool: 'xdotool', args: { command: 'type flights' } },
    ],
    results: [
      { tool: 'xdg-open', args: { target: 'firefox' }, exit_code: 0, reason: null, ok: true },
      { tool: 'xdotool', args: { command: 'type flights' }, exit_code: 0, reason: null, ok: true },
    ],
    ...overrides,
  };
}

function frame(episodes, overrides = {}) {
  return {
    memory: {
      store: {
        path: '/home/you/.thera/memory/episodes.db',
        bytes: 151552,
        count: episodes.length,
        readable: true,
        reason: null,
      },
      episodes,
      total: episodes.length,
      machine: {
        session: 'x11',
        apps: 214,
        flatpak: 3,
        path_binaries: 1204,
        common_dirs: ['/home/you/projects'],
        generated_at: NOW,
      },
      ...overrides,
    },
  };
}

// ---------------------------------------------------------------------------
// Time and day grouping
// ---------------------------------------------------------------------------

test('episodeTime is a deterministic local HH:MM clock', () => {
  assert.equal(view.episodeTime(new Date(2026, 9, 30, 9, 47).getTime() / 1000), '09:47');
  assert.equal(view.episodeTime(new Date(2026, 9, 30, 0, 5).getTime() / 1000), '00:05');
  assert.equal(view.episodeTime(null), '--:--');
  assert.equal(view.episodeTime(Number.NaN), '--:--');
});

test('dayLabel names today, yesterday, the recent weekday, then the date', () => {
  assert.equal(view.dayLabel(NOW, NOW), 'Today');
  assert.equal(view.dayLabel(NOW - 86400, NOW), 'Yesterday');
  // 2026-10-27 is a Tuesday, three days back.
  assert.equal(view.dayLabel(new Date(2026, 9, 27, 10, 0).getTime() / 1000, NOW), 'Tuesday');
  assert.equal(view.dayLabel(new Date(2026, 8, 1, 10, 0).getTime() / 1000, NOW), 'Sep 1');
  assert.equal(view.dayLabel(new Date(2025, 8, 1, 10, 0).getTime() / 1000, NOW), 'Sep 1, 2025');
});

test('groupEpisodes keeps newest-first order and hides nothing by itself', () => {
  const rows = [
    episode({ timestamp: NOW - 60, transcript: 'today a' }),
    episode({ timestamp: NOW - 120, transcript: 'today b' }),
    episode({ timestamp: NOW - 86400, transcript: 'yesterday' }),
  ];
  const groups = view.groupEpisodes(rows, NOW);
  assert.deepEqual(
    groups.map((g) => g.label),
    ['Today', 'Yesterday'],
  );
  assert.deepEqual(
    groups[0].episodes.map((e) => e.transcript),
    ['today a', 'today b'],
  );
  assert.equal(groups[1].episodes[0].transcript, 'yesterday');
});

test('a row with an unusable timestamp is kept under an honest label', () => {
  const groups = view.groupEpisodes(
    [episode({ timestamp: null, transcript: 'clockless' })],
    NOW,
  );
  assert.equal(groups.length, 1);
  assert.equal(groups[0].label, 'Unknown day');
  assert.equal(groups[0].episodes[0].transcript, 'clockless');
});

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

test('filterEpisodes is a case-insensitive transcript substring search', () => {
  const rows = [
    episode({ transcript: 'Open Firefox and search for flights' }),
    episode({ transcript: 'turn on night light' }),
  ];
  assert.equal(view.filterEpisodes(rows, 'FLIGHTS').length, 1);
  assert.equal(view.filterEpisodes(rows, 'night').length, 1);
  assert.equal(view.filterEpisodes(rows, 'zzz').length, 0);
  assert.equal(view.filterEpisodes(rows, '   ').length, 2, 'a blank query keeps every row');
});

test('highlightSegments marks every case-insensitive match without regex', () => {
  const parts = view.highlightSegments('Open Firefox and fire up flights', 'fire');
  assert.deepEqual(
    parts.map((p) => [p.text, p.match]),
    [
      ['Open ', false],
      ['Fire', true],
      ['fox and ', false],
      ['fire', true],
      [' up flights', false],
    ],
  );
  assert.deepEqual(view.highlightSegments('no match here', 'zzz'), [
    { text: 'no match here', match: false },
  ]);
  assert.deepEqual(view.highlightSegments('', 'x'), []);
  // Regex metacharacters are literal text, never a pattern.
  assert.deepEqual(view.highlightSegments('a.b.c', '.'), [
    { text: 'a', match: false },
    { text: '.', match: true },
    { text: 'b', match: false },
    { text: '.', match: true },
    { text: 'c', match: false },
  ]);
});

test('quoteOf wraps the stored transcript and never invents one', () => {
  assert.equal(view.quoteOf('open firefox'), '“open firefox”');
  assert.equal(view.quoteOf(''), '“(no transcript recorded)”');
  assert.equal(view.quoteOf(null), '“(no transcript recorded)”');
});

// ---------------------------------------------------------------------------
// Outcome derived from the recorded results only
// ---------------------------------------------------------------------------

test('every recorded step exiting zero is labelled all ok', () => {
  const outcome = view.episodeOutcome(episode());
  assert.equal(outcome.tag, 'all ok');
  assert.equal(outcome.tone, 'ok');
  assert.match(outcome.detail, /Every recorded step exited zero/);
});

test('a failing step names the recorded reason, never a fabricated verdict', () => {
  const failing = episode({
    results: [
      { tool: 'xdg-open', args: { target: 'firefox' }, exit_code: 0, reason: null, ok: true },
      { tool: 'xdotool', args: { command: 'type flights' }, exit_code: 1, reason: null, ok: false },
    ],
  });
  const outcome = view.episodeOutcome(failing);
  assert.equal(outcome.tag, 'exit 1');
  assert.equal(outcome.tone, 'warn');
  assert.match(outcome.detail, /xdotool/);
  assert.match(outcome.detail, /exit 1/);

  const reasoned = episode({
    results: [
      { tool: 'wmctrl', args: { target: 'Chrome' }, exit_code: 0, reason: 'target not found', ok: false },
    ],
  });
  const reasonedOutcome = view.episodeOutcome(reasoned);
  assert.equal(reasonedOutcome.tag, 'failed', 'exit 0 with a reason is not "exit 0"');
  assert.equal(reasonedOutcome.tone, 'warn');
  assert.match(reasonedOutcome.detail, /target not found/);
});

test('an ok:false result with no usable exit code is failed', () => {
  const noExit = episode({
    steps: [{ tool: 'wmctrl', args: { target: 'Chrome' } }],
    results: [{ tool: 'wmctrl', args: { target: 'Chrome' }, exit_code: null, reason: null, ok: false }],
  });
  const outcome = view.episodeOutcome(noExit);
  assert.equal(outcome.tag, 'failed');
  assert.equal(outcome.tone, 'warn');
  assert.match(outcome.detail, /no reason recorded/);
});

test('a plan with fewer results is partial, not a success', () => {
  const partial = episode({
    steps: [
      { tool: 'a', args: {} },
      { tool: 'b', args: {} },
      { tool: 'c', args: {} },
      { tool: 'd', args: {} },
    ],
    results: [
      { tool: 'a', args: {}, exit_code: 0, reason: null, ok: true },
      { tool: 'b', args: {}, exit_code: 0, reason: null, ok: true },
    ],
  });
  const outcome = view.episodeOutcome(partial);
  assert.equal(outcome.tag, 'partial');
  assert.equal(outcome.tone, 'warn');
  assert.match(outcome.detail, /2 of 4/);
});

test('a plan with no results is not run; a turn with no plan has no actions', () => {
  const notRun = episode({ results: [] });
  assert.equal(view.episodeOutcome(notRun).tag, 'not run');
  assert.equal(view.episodeOutcome(notRun).tone, 'stop');

  const noActions = episode({ steps: [], results: [] });
  assert.equal(view.episodeOutcome(noActions).tag, 'no actions');
  assert.equal(view.episodeOutcome(noActions).tone, 'stop');
});

test('episodeMeta counts planned steps and never claims elapsed time', () => {
  assert.equal(view.episodeMeta(episode()), '2 steps');
  assert.equal(
    view.episodeMeta(
      episode({
        steps: [{ tool: 'a', args: {} }],
        results: [{ tool: 'a', args: {}, exit_code: 0, reason: null, ok: true }],
      }),
    ),
    '1 step',
  );
  assert.equal(view.episodeMeta(episode({ steps: [], results: [] })), 'no steps');
  const partial = episode({
    steps: [{ tool: 'a', args: {} }, { tool: 'b', args: {} }],
    results: [{ tool: 'a', args: {}, exit_code: 0, reason: null, ok: true }],
  });
  assert.equal(view.episodeMeta(partial), '1 of 2 steps');
});

test('episodeMeta counts results that exceed or replace the plan', () => {
  assert.equal(
    view.episodeMeta({ steps: [], results: [{}, {}] }),
    '2 steps',
    'results with no plan are still real steps',
  );
  assert.equal(
    view.episodeMeta(episode({
      steps: [{ tool: 'a', args: {} }],
      results: [
        { tool: 'a', args: {}, exit_code: 0, reason: null, ok: true },
        { tool: 'b', args: {}, exit_code: 0, reason: null, ok: true },
      ],
    })),
    '2 steps',
    'more results than planned steps are never hidden',
  );
});

test('episodeSteps lists every planned step and marks unexecuted ones not run', () => {
  const partial = episode({
    steps: [
      { tool: 'a', args: { command: 'one' } },
      { tool: 'b', args: { command: 'two' } },
    ],
    results: [
      { tool: 'a', args: { command: 'one' }, exit_code: 0, reason: null, ok: true },
    ],
  });
  const rows = view.episodeSteps(partial);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0], { index: 1, tool: 'a', args: 'one', outcome: 'ok', ok: true });
  assert.deepEqual(rows[1], { index: 2, tool: 'b', args: 'two', outcome: 'not run', ok: null });
});

test('episodeSteps keeps a result that has no matching plan step, labelled honestly', () => {
  const extra = episode({
    steps: [{ tool: 'a', args: {} }],
    results: [
      { tool: 'a', args: {}, exit_code: 0, reason: null, ok: true },
      { tool: 'surprise', args: { command: 'x' }, exit_code: 0, reason: null, ok: true },
    ],
  });
  const rows = view.episodeSteps(extra);
  assert.equal(rows.length, 2);
  assert.equal(rows[1].tool, 'surprise');
  assert.equal(rows[1].outcome, 'ok');
});

// ---------------------------------------------------------------------------
// Frame summary: readable-empty vs unreadable are different states
// ---------------------------------------------------------------------------

test('a readable empty store is ok with zero rows', () => {
  const summary = view.memorySummary(frame([], { total: 0 }));
  assert.equal(summary.ok, true);
  assert.equal(summary.total, 0);
  assert.deepEqual(summary.episodes, []);
  assert.equal(summary.reason, null);
  assert.equal(summary.store.readable, true);
});

test('an unreadable store is labelled, never shown as empty', () => {
  const summary = view.memorySummary(
    frame([], {
      store: {
        path: '/home/you/.thera/memory/episodes.db',
        bytes: null,
        count: null,
        readable: false,
        reason: 'episode store unreadable at /home/you/.thera/memory/episodes.db',
      },
      total: 0,
    }),
  );
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /unreadable/);
  assert.equal(summary.total, null, 'the count is unknown, not zero');
  assert.deepEqual(summary.episodes, []);
  assert.equal(summary.store.readable, false);
});

test('a readable store whose rows cannot be read is labelled with the count', () => {
  const summary = view.memorySummary(frame([], { total: 1, skipped: 1 }));
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /the episode store reports 1 episode\(s\), but none could be read/);
  assert.equal(summary.total, 1);
  assert.deepEqual(summary.episodes, []);
  assert.equal(summary.store.readable, true, 'the store is readable; the page is not');
  assert.equal(summary.skipped, 1);
});

test('no frame at all names the missing backend', () => {
  const summary = view.memorySummary(null);
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /Agent Backend/);
  assert.deepEqual(summary.episodes, []);
  assert.equal(summary.store, null);
});

test('a frame with no store facts is unavailable, not empty', () => {
  const summary = view.memorySummary({ memory: { episodes: [], total: 0 } });
  assert.equal(summary.ok, false);
  assert.match(summary.reason, /store/);
});

test('a readable frame keeps the real rows and the full store total', () => {
  const rows = [episode({ transcript: 'a' }), episode({ transcript: 'b' })];
  const summary = view.memorySummary(frame(rows, { total: 9 }));
  assert.equal(summary.ok, true);
  assert.equal(summary.total, 9, 'total is the store count, not the page length');
  assert.equal(summary.episodes.length, 2);
  assert.equal(summary.store.path, '/home/you/.thera/memory/episodes.db');
  assert.equal(summary.skipped, 0, 'every fetched row decoded');
});

// ---------------------------------------------------------------------------
// Machine facts and byte formatting
// ---------------------------------------------------------------------------

test('machineFacts reports only the counts the profile carries', () => {
  const facts = view.machineFacts({
    session: 'x11',
    apps: 214,
    flatpak: 3,
    path_binaries: 1204,
    common_dirs: ['/home/you/projects'],
    home: '/home/you',
  });
  assert.deepEqual(
    facts.map((f) => [f.k, f.v]),
    [
      ['Session', 'x11'],
      ['Apps', '214 .desktop'],
      ['PATH binaries', '1,204'],
      ['Projects', '~/projects'],
    ],
  );
  assert.equal(facts[3].title, '/home/you/projects');
});

test('projects shorten only under the real home and never invent a ~', () => {
  const facts = view.machineFacts({
    session: 'x11',
    apps: 1,
    path_binaries: 1,
    common_dirs: ['/home/you/projects', '/opt/data/foo', '/home/you'],
    home: '/home/you',
  });
  assert.equal(facts[3].v, '~/projects, /opt/data/foo, ~');
  assert.equal(facts[3].title, '/home/you/projects, /opt/data/foo, /home/you');

  const outside = view.machineFacts({
    session: 'x11',
    apps: 1,
    path_binaries: 1,
    common_dirs: ['/home/youxxx/project'],
    home: '/home/you',
  });
  assert.equal(outside[3].v, '/home/youxxx/project', 'a sibling prefix is not under home');

  const noHome = view.machineFacts({
    session: 'x11',
    apps: 1,
    path_binaries: 1,
    common_dirs: ['/home/you/projects'],
  });
  assert.equal(noHome[3].v, '/home/you/projects', 'no home: the real path, never a guessed ~');
});

test('a missing machine profile is null, and missing counts say unavailable', () => {
  assert.equal(view.machineFacts(null), null);
  const facts = view.machineFacts({ session: 'unknown' });
  assert.equal(facts[1].v, 'unavailable');
  assert.equal(facts[2].v, 'unavailable');
  assert.equal(facts[3].v, 'none found');
});

test('formatBytes is human-readable and never guesses a missing size', () => {
  assert.equal(view.formatBytes(0), '0 B');
  assert.equal(view.formatBytes(512), '512 B');
  assert.equal(view.formatBytes(151552), '148 KB');
  assert.equal(view.formatBytes(2 * 1024 * 1024), '2.0 MB');
  assert.equal(view.formatBytes(1023.6), '1 KB', 'rounds after unit selection');
  assert.equal(view.formatBytes(1048575), '1.0 MB', '1023.999 KB is 1.0 MB, not 1024 KB');
  assert.equal(view.formatBytes(null), null);
  assert.equal(view.formatBytes(-1), null);
});

test('episodePlural keeps the count label honest', () => {
  assert.equal(view.episodePlural(0), '0 episodes');
  assert.equal(view.episodePlural(1), '1 episode');
  assert.equal(view.episodePlural(6), '6 episodes');
});

test('dayLabel says Yesterday across a DST-shortened 23-hour day', () => {
  // Scan the year for a local day whose start-to-start gap is not 24h; in a
  // zone without DST there is nothing to prove here.
  for (let i = 0; i < 366; i += 1) {
    const day = new Date(2026, 0, 1 + i);
    const next = new Date(2026, 0, 2 + i);
    if (next.getTime() - day.getTime() === 86_400_000) continue;
    assert.equal(
      view.dayLabel(day.getTime() / 1000, next.getTime() / 1000),
      'Yesterday',
      `a ${Math.round((next - day) / 3_600_000)}-hour day is still yesterday`,
    );
    return;
  }
});
