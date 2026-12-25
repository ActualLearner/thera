/**
 * Thera HUD — Memory page demo frame.
 *
 * `?demo=1` on memory.html renders this canned frame so the page can be
 * reviewed in a browser with no Agent Backend. It is deliberately confined to
 * demo mode: real mode never substitutes this for a store it could not read.
 * The shape matches `memory_frame` in `backend/thera/composition.py`.
 */

/**
 * @param {number} now seconds since the epoch
 * @returns {{memory: object}}
 */
export function demoMemoryFrame(now = Date.now() / 1000) {
  const steps = (tools) => tools.map(([tool, args]) => ({ tool, args }));
  const result = (tool, args, exitCode = 0, reason = null) => ({
    tool,
    args,
    exit_code: exitCode,
    reason,
    ok: exitCode === 0 && reason === null,
  });

  const openFlights = steps([
    ['xdg-open', { target: 'firefox' }],
    ['xdotool', { command: 'type "flights Addis to Nairobi"' }],
    ['xdotool', { command: 'key Return' }],
  ]);

  const nightLight = steps([
    ['bash', { command: 'gsettings set org.gnome.settings-daemon.plugins.color night-light-enabled true' }],
    ['bash', { command: 'gsettings set org.gnome.settings-daemon.plugins.color night-light-schedule-automatic false' }],
    ['bash', { command: 'gsettings set org.gnome.settings-daemon.plugins.color night-light-schedule-from 20.0' }],
    ['bash', { command: 'gsettings set org.gnome.settings-daemon.plugins.color night-light-schedule-to 7.0' }],
  ]);

  const devServer = steps([
    ['bash', { command: 'pgrep -f "npm run serve"' }],
    ['xdg-open', { target: 'http://127.0.0.1:5173' }],
    ['wmctrl', { target: 'Firefox' }],
  ]);

  const article = steps([
    ['memory_search', { query: 'article open in chrome' }],
    ['wmctrl', { target: 'Chrome' }],
    ['screenshot', { target: 'active window' }],
  ]);

  const episodes = [
    {
      timestamp: now - 300,
      transcript: 'open firefox and search for flights from Addis to Nairobi',
      confidence: 0.91,
      rationale: 'Open the browser, type the search, then press Return.',
      steps: openFlights,
      results: openFlights.map((step) => result(step.tool, step.args)),
    },
    {
      timestamp: now - 2400,
      transcript: 'turn on night light',
      confidence: 0.84,
      rationale: 'Enable the night-light switch, then pin its schedule.',
      steps: nightLight,
      results: nightLight.slice(0, 2).map((step) => result(step.tool, step.args)),
    },
    {
      timestamp: now - 86400 - 3600,
      transcript: 'email the tickets to Sara',
      confidence: 0.42,
      rationale: 'No installed app or binary can send mail, so the plan was refused.',
      steps: [],
      results: [],
    },
    {
      timestamp: now - 86400 - 10800,
      transcript: 'open my project and start the dev server',
      confidence: 0.88,
      rationale: 'Check whether the dev server is already listening, then focus it.',
      steps: devServer,
      results: [
        result(devServer[0].tool, devServer[0].args, 1, null),
        result(devServer[1].tool, devServer[1].args),
        result(devServer[2].tool, devServer[2].args),
      ],
    },
    {
      timestamp: now - 2 * 86400,
      transcript: 'summarise the article open in Chrome',
      confidence: 0.77,
      rationale: 'Recall the article, focus Chrome, then read the active window.',
      steps: article,
      results: article.map((step) => result(step.tool, step.args)),
    },
  ];

  return {
    memory: {
      store: {
        path: '~/.thera/memory/episodes.db',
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
        home: '/home/you',
        generated_at: now,
      },
    },
  };
}
