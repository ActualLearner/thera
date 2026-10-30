/**
 * Thera HUD — Memory page wiring.
 *
 * The page's data comes from one source: the backend's `memory` frame, asked
 * for through the Rust shell (`memory_episodes`) and relayed on
 * `memory-event`. There is no local SQLite read and no second schema. Real
 * mode never fills the log with demo rows: a missing bridge or a rejected
 * query is labelled, and an unreadable store is shown as unavailable rather
 * than as an empty log.
 *
 * Pure logic lives in `memory-view.js` (tested in ../test/memory-view.test.mjs).
 */

import {
  EPISODE_LIMIT,
  dayLabel,
  episodeMeta,
  episodeOutcome,
  episodePlural,
  episodeSteps,
  episodeTime,
  filterEpisodes,
  formatBytes,
  groupEpisodes,
  highlightSegments,
  machineFacts,
  memorySummary,
  quoteOf,
  unavailableState,
} from './memory-view.js';
import { demoMemoryFrame } from './memory-demo.js';

/** The Tauri channel carrying `{"memory": {...}}` frames. */
export const MEMORY_EVENT_NAME = 'memory-event';

/** The last frame summary; null until the page has asked (or been refused). */
let memoryState = null;

let themeWired = false;
let searchWired = false;
let dialogWired = false;

function dom() {
  return {
    status: document.getElementById('memory-status'),
    search: /** @type {HTMLInputElement|null} */ (document.getElementById('ep-search')),
    filterCount: document.getElementById('filter-count'),
    list: document.getElementById('episode-list'),
    empty: document.getElementById('memory-empty'),
    noResults: document.getElementById('no-results'),
    noResultsClear: document.getElementById('no-results-clear'),
    machineFacts: document.getElementById('machine-facts'),
    machineNote: document.getElementById('machine-note'),
    storeTotal: document.getElementById('store-total'),
    storeSize: document.getElementById('store-size'),
    storePath: document.getElementById('store-path'),
    storeNote: document.getElementById('store-note'),
    dialog: /** @type {HTMLDialogElement|null} */ (document.getElementById('episode-dialog')),
    epTime: document.getElementById('ep-time'),
    epTitle: document.getElementById('ep-title'),
    epTag: document.getElementById('ep-tag'),
    epResult: document.getElementById('ep-result'),
    epDetail: document.getElementById('ep-detail'),
    epRationale: document.getElementById('ep-rationale'),
    epSteps: document.getElementById('ep-steps'),
    epConfidence: document.getElementById('ep-confidence'),
    epPath: document.getElementById('ep-path'),
    epClose: document.getElementById('ep-close'),
    themeToggle: document.getElementById('theme-toggle'),
    themeLabel: document.getElementById('theme-label'),
  };
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className !== undefined && className !== null) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** The current query, read from the real input on every render. */
function currentQuery() {
  const input = dom().search;
  return typeof input?.value === 'string' ? input.value : '';
}

function render() {
  const el = dom();
  if (!el.list) return;
  renderHead(el);
  renderStore(el);
  renderMachine(el);
  renderEpisodes(el);
}

function renderHead(el) {
  if (memoryState === null) {
    el.status.textContent = 'reading…';
    el.status.className = 'status';
    return;
  }
  if (!memoryState.ok) {
    el.status.textContent = 'memory unavailable';
    el.status.className = 'status attention';
    return;
  }
  const total = Number.isInteger(memoryState.total)
    ? memoryState.total
    : memoryState.episodes.length;
  el.status.textContent = episodePlural(total);
  el.status.className = 'status';
}

function renderStore(el) {
  if (memoryState === null) {
    el.storeTotal.textContent = '—';
    el.storeSize.textContent = 'reading…';
    el.storePath.textContent = '';
    el.storeNote.textContent = 'Reading the episode log.';
    return;
  }
  const store = memoryState.store;
  if (!memoryState.ok && store?.readable !== true) {
    el.storeTotal.textContent = '—';
    el.storeSize.textContent = store ? 'unreadable' : 'not connected';
    el.storePath.textContent =
      store && typeof store.path === 'string' ? store.path : '';
    el.storeNote.textContent = memoryState.reason;
    return;
  }
  // A readable store shows its real facts even when the page's read of the
  // rows failed: the store is readable, the page is not.
  const count = Number.isInteger(store.count)
    ? store.count
    : Number.isInteger(memoryState.total)
      ? memoryState.total
      : memoryState.episodes.length;
  el.storeTotal.textContent = String(count);
  const size = formatBytes(store.bytes);
  const noun = count === 1 ? 'episode' : 'episodes';
  el.storeSize.textContent = `${noun}${size === null ? ' · size unavailable' : ` · ${size}`}`;
  el.storePath.textContent = typeof store.path === 'string' ? store.path : '';
  if (!memoryState.ok) {
    el.storeNote.textContent = memoryState.reason;
    return;
  }
  let note = 'Written once, never rewritten. There is no delete action yet; the log is the audit trail.';
  if (memoryState.episodes.length > 0 && memoryState.total > memoryState.episodes.length) {
    note += ` Showing the newest ${memoryState.episodes.length}.`;
  }
  const skipped = Number.isInteger(memoryState.skipped) ? memoryState.skipped : 0;
  if (skipped > 0) {
    note += ` ${skipped} stored episode${skipped === 1 ? '' : 's'} could not be read.`;
  }
  el.storeNote.textContent = note;
}

function renderMachine(el) {
  const facts = machineFacts(memoryState?.machine ?? null);
  el.machineFacts.replaceChildren();
  if (memoryState === null) {
    el.machineNote.textContent = 'Reading the boot profile.';
    return;
  }
  if (facts === null) {
    el.machineNote.textContent = memoryState.ok
      ? 'No machine profile was built at boot; the next boot rebuilds it.'
      : 'Machine facts arrive with the memory frame.';
    return;
  }
  for (const fact of facts) {
    const row = element('div', 'fact');
    const value = element('span', 'v', fact.v);
    if (fact.title !== undefined) value.title = fact.title;
    row.append(element('span', 'k', fact.k), value);
    el.machineFacts.append(row);
  }
  el.machineNote.textContent =
    'Sent with every planning request, so Thera can name apps this machine actually has. ' +
    'Rescan is not wired yet — this is the boot profile.';
}

function renderEpisodes(el) {
  const query = currentQuery();

  if (memoryState === null) {
    el.list.replaceChildren();
    el.noResults.hidden = true;
    el.empty.hidden = false;
    el.empty.replaceChildren(element('strong', undefined, 'Reading the episode log…'));
    el.filterCount.textContent = 'reading…';
    return;
  }

  if (!memoryState.ok) {
    el.list.replaceChildren();
    el.noResults.hidden = true;
    el.empty.hidden = false;
    if (
      memoryState.store?.readable === true &&
      Number.isInteger(memoryState.total) &&
      memoryState.total > 0
    ) {
      // A readable store that says it holds episodes but yielded no rows: a
      // partial read, not an empty log and not a generic outage.
      el.empty.replaceChildren(
        element('strong', undefined, 'Some episodes could not be read.'),
        element(
          'span',
          undefined,
          `The store reports ${memoryState.total} episodes, but none could be read.`,
        ),
      );
    } else {
      el.empty.replaceChildren(
        element('strong', undefined, 'Memory is unavailable.'),
        element('span', undefined, memoryState.reason),
      );
    }
    el.filterCount.textContent = 'unavailable';
    return;
  }

  if (memoryState.episodes.length === 0) {
    el.list.replaceChildren();
    el.noResults.hidden = true;
    el.empty.hidden = false;
    if (memoryState.total === 0) {
      el.empty.replaceChildren(
        element('strong', undefined, 'Turns appear here after the first goal.'),
        element('span', undefined, 'No episodes have been written yet.'),
      );
    } else {
      // Defence in depth: an ok state with a non-zero total and no rows is
      // the same partial read, labelled the same way.
      el.empty.replaceChildren(
        element('strong', undefined, 'Some episodes could not be read.'),
        element(
          'span',
          undefined,
          `The store reports ${memoryState.total} episodes, but none could be read.`,
        ),
      );
    }
    el.filterCount.textContent = episodePlural(memoryState.total);
    return;
  }

  const filtered = filterEpisodes(memoryState.episodes, query);
  if (query.trim() !== '') {
    el.filterCount.textContent = `${filtered.length} matching`;
  } else if (memoryState.total > memoryState.episodes.length) {
    el.filterCount.textContent = `${memoryState.episodes.length} of ${episodePlural(
      memoryState.total,
    )}`;
  } else {
    el.filterCount.textContent = episodePlural(memoryState.total);
  }

  if (filtered.length === 0) {
    el.list.replaceChildren();
    el.empty.hidden = true;
    el.noResults.hidden = false;
    return;
  }

  el.noResults.hidden = true;
  el.empty.hidden = true;

  const now = Date.now() / 1000;
  const groups = groupEpisodes(filtered, now);
  const sections = groups.map((group) => {
    const section = element('section', 'day');
    section.append(element('h2', undefined, group.label));
    for (const episode of group.episodes) {
      section.append(episodeRow(episode, query));
    }
    return section;
  });
  el.list.replaceChildren(...sections);
}

/** The mockup's 14px stroked arrow for the row affordance. */
function arrowSvg() {
  const doc = document;
  const create =
    typeof doc.createElementNS === 'function'
      ? (tag) => doc.createElementNS('http://www.w3.org/2000/svg', tag)
      : (tag) => doc.createElement(tag);
  const svg = create('svg');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.4');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  const path = create('path');
  path.setAttribute('d', 'M6 3.5 10.5 8 6 12.5');
  svg.append(path);
  return svg;
}

function episodeRow(episode, query) {
  const outcome = episodeOutcome(episode);
  const row = element('button', outcome.tone === 'stop' ? 'episode is-stopped' : 'episode');
  row.type = 'button';

  row.append(element('span', 'time', episodeTime(episode.timestamp)));

  const quote = element('span', 'q');
  const text = typeof episode.transcript === 'string' ? episode.transcript : '';
  if (text.length === 0) {
    quote.append('“(no transcript recorded)”');
  } else {
    quote.append('“');
    for (const part of highlightSegments(text, query)) {
      if (part.match) quote.append(element('mark', undefined, part.text));
      else quote.append(part.text);
    }
    quote.append('”');
  }
  row.append(quote);

  row.append(element('span', 'meta', `${outcome.tag} · ${episodeMeta(episode)}`));

  const go = element('span', 'go');
  go.setAttribute('aria-hidden', 'true');
  go.append(arrowSvg());
  row.append(go);

  row.addEventListener('click', () => openDialog(episode));
  return row;
}

function openDialog(episode) {
  const el = dom();
  if (!el.dialog) return;
  const outcome = episodeOutcome(episode);
  const store = memoryState?.store ?? null;
  const now = Date.now() / 1000;

  el.epTime.textContent = `${dayLabel(episode.timestamp, now)} · ${episodeTime(episode.timestamp)}`;
  el.epTitle.textContent = quoteOf(episode.transcript);
  el.epTag.textContent = outcome.tag;
  el.epTag.className = `tag ${outcome.tone}`;
  el.epResult.textContent = episodeMeta(episode);
  el.epDetail.textContent = outcome.detail;
  el.epRationale.textContent =
    typeof episode.rationale === 'string' && episode.rationale.length > 0
      ? `Planned because: ${episode.rationale}`
      : 'No plan rationale was recorded.';

  const rows = episodeSteps(episode);
  el.epSteps.replaceChildren();
  if (rows.length === 0) {
    el.epSteps.append(element('li', undefined, 'No actions were recorded.'));
  } else {
    for (const step of rows) {
      const head = [`${step.index}.`, step.tool, step.args].filter(Boolean).join(' ');
      el.epSteps.append(element('li', undefined, `${head} — ${step.outcome}`));
    }
  }

  el.epConfidence.textContent = Number.isFinite(episode.confidence)
    ? `Stored confidence ${episode.confidence.toFixed(2)}. `
    : 'No confidence was recorded. ';
  el.epPath.textContent =
    store && typeof store.path === 'string' && store.path.length > 0
      ? store.path
      : 'unknown store path';

  if (typeof el.dialog.showModal === 'function') el.dialog.showModal();
}

/** One relayed `{"memory": {...}}` frame. */
export function ingestMemory(payload) {
  clearFrameTimer();
  memoryState = memorySummary(payload);
  render();
}

/** A labelled failure (missing bridge, rejected query) with no invented rows. */
export function setUnavailable(reason) {
  clearFrameTimer();
  memoryState = unavailableState(reason);
  render();
}

/**
 * The boot guard: if the Agent Backend answers but no frame arrives, the page
 * says so instead of sitting on "reading…" forever. Cleared by any state
 * change (a frame, a labelled failure, a reset).
 */
let frameTimer = null;

function clearFrameTimer() {
  if (frameTimer !== null) {
    clearTimeout(frameTimer);
    frameTimer = null;
  }
}

function armFrameTimer() {
  clearFrameTimer();
  frameTimer = setTimeout(() => {
    frameTimer = null;
    if (memoryState === null) {
      setUnavailable('the Agent Backend did not send a memory frame within 10s');
    }
  }, 10_000);
  // Tests (and shutdown) must not be held open by the guard.
  if (typeof frameTimer.unref === 'function') frameTimer.unref();
}

/** Test seam: return the page to its pre-frame state and re-render it. */
export function reset() {
  memoryState = null;
  // Every wiring flag is dropped with the state: an isolated test (or a
  // re-imported document) re-wires from scratch instead of depending on a
  // previous test having called start().
  themeWired = false;
  searchWired = false;
  dialogWired = false;
  clearFrameTimer();
  if (typeof document === 'undefined') return;
  render();
}

function wireSearch() {
  if (searchWired) return;
  const el = dom();
  if (el.search) {
    searchWired = true;
    el.search.addEventListener('input', render);
  }
  if (el.noResultsClear && el.search) {
    el.noResultsClear.addEventListener('click', () => {
      el.search.value = '';
      render();
      if (typeof el.search.focus === 'function') el.search.focus();
    });
  }
}

function wireDialog() {
  if (dialogWired) return;
  const el = dom();
  if (el.epClose && el.dialog) {
    dialogWired = true;
    el.epClose.addEventListener('click', () => {
      if (typeof el.dialog.close === 'function') el.dialog.close();
    });
  }
}

function currentTheme() {
  const root = document.documentElement;
  return root?.dataset?.theme === 'light' ? 'light' : 'dark';
}

function applyTheme(theme) {
  const next = theme === 'light' ? 'light' : 'dark';
  if (document.documentElement) document.documentElement.dataset.theme = next;
  const label = document.getElementById('theme-label');
  if (label) label.textContent = next === 'dark' ? 'Light' : 'Dark';
  return next;
}

function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  try {
    localStorage.setItem('thera-theme', next);
  } catch {
    // Storage can be unavailable: the theme still applies for this session.
  }
}

function wireTheme() {
  if (themeWired) return;
  const button = document.getElementById('theme-toggle');
  if (!button) return;
  themeWired = true;
  button.addEventListener('click', toggleTheme);
  applyTheme(currentTheme());
}

/**
 * Parse `?demo=…` from the location: `?demo=1` (or any other value, like
 * `2.5`) enables the canned frame; `?demo=0` and `?demo=false` disable it and
 * the page takes the real shell path. Absent disables (real mode).
 */
export function demoConfig(search = location.search) {
  const params = new URLSearchParams(search);
  const raw = params.get('demo');
  if (raw === null) return { enabled: false };
  const value = raw.trim().toLowerCase();
  return { enabled: value !== '0' && value !== 'false' };
}

/** Boot: render the shell, then wire demo or the real shell bridge. */
export async function start() {
  render();
  wireSearch();
  wireDialog();
  wireTheme();

  const { enabled } = demoConfig();
  if (enabled) {
    // `?q=` is a demo-only review hook (like `?theme`): it prefills the
    // search so a screenshot can show the filtered or no-results state.
    // Real mode never reads it.
    const query = new URLSearchParams(location.search).get('q');
    const input = dom().search;
    if (query !== null && input) input.value = query;
    ingestMemory(demoMemoryFrame(Date.now() / 1000));
    return;
  }

  const tauri = /** @type {any} */ (globalThis).__TAURI__;
  if (!tauri?.event?.listen || !tauri?.core?.invoke) {
    console.error(
      '[thera-memory] no Desktop Shell bridge (window.__TAURI__ missing); Memory cannot read episodes',
    );
    setUnavailable(
      'no Desktop Shell bridge — the Memory page cannot read episodes. Restart Thera.',
    );
    return;
  }

  try {
    await tauri.event.listen(MEMORY_EVENT_NAME, (event) => ingestMemory(event.payload));
  } catch (err) {
    console.error('[thera-memory] subscribe failed', err);
    const message = err instanceof Error ? err.message : String(err);
    setUnavailable(`the Desktop Shell could not subscribe to memory frames: ${message}`);
    return;
  }
  try {
    await tauri.core.invoke('memory_episodes', { limit: EPISODE_LIMIT });
  } catch (err) {
    console.error('[thera-memory] memory_episodes failed', err);
    const message = err instanceof Error ? err.message : String(err);
    setUnavailable(`the Agent Backend did not answer the memory query: ${message}`);
    return;
  }
  armFrameTimer();
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('episode-list')) {
  start();
}
