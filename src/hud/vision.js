/**
 * Thera HUD — 👁 Vision indicator + optional Vision-Needed popup (ticket 14).
 *
 * Render-only: the backend's Vision Gate decides whether vision may run and
 * publishes a `vision` chat record; this module displays the newest record. It
 * never decides that vision is needed, never infers a reason, and never
 * invents a state when the stream has none.
 *
 * Kept in its own file (plus `vision.css`) so the queue/chat panels can evolve
 * without touching this surface.
 */

/** The chat-record discriminator, mirroring `RecordKind.VISION` in chatlog.py. */
export const VISION_KIND = 'vision';

/**
 * @typedef {object} VisionState
 * @property {boolean} active
 * @property {string|null} reason     Structured degradation tag (backend-owned).
 * @property {string|null} message    Honest user-facing line.
 * @property {string|null} app
 * @property {boolean} popup          Backend's popup opt-in.
 * @property {string|null} target
 */

/** @returns {VisionState} */
export function initialVision() {
  return {
    active: false,
    reason: null,
    message: null,
    app: null,
    popup: false,
    target: null,
  };
}

function optionalString(value) {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

/**
 * The newest usable vision record in the chat stream, or the inactive initial
 * state. A record whose `active` is not a boolean is not a state change and is
 * skipped (the chat panel still shows it with an explicit placeholder).
 *
 * @param {Array<object>} records
 * @returns {VisionState}
 */
export function latestVision(records) {
  if (!Array.isArray(records)) return initialVision();
  for (let index = records.length - 1; index >= 0; index -= 1) {
    const record = records[index];
    if (
      record !== null &&
      typeof record === 'object' &&
      record.kind === VISION_KIND &&
      typeof record.active === 'boolean'
    ) {
      return {
        active: record.active,
        reason: optionalString(record.reason),
        message: optionalString(record.message),
        app: optionalString(record.app),
        popup: record.popup === true,
        target: optionalString(record.target),
      };
    }
  }
  return initialVision();
}

/**
 * The popup is a rendering question, not a gate decision: only the backend's
 * opt-in plus an inactive `vision_disabled` state can raise it.
 *
 * @param {VisionState} state
 * @returns {boolean}
 */
export function shouldShowPopup(state) {
  return Boolean(
    state &&
      state.active === false &&
      state.reason === 'vision_disabled' &&
      state.popup === true,
  );
}

/** @type {{doc: Document, indicator: HTMLElement, popup: HTMLElement, message: HTMLElement} | null} */
let mounted = null;
/** The popup key the user dismissed; a new backend message raises it again. */
let dismissedKey = null;

function popupKey(state) {
  return `${state.reason ?? ''}|${state.message ?? ''}|${state.target ?? ''}`;
}

function ensureMounted(doc) {
  if (mounted && mounted.doc === doc) return mounted;
  const hud = doc.getElementById('hud');
  if (!hud) return null;

  const indicator = doc.createElement('div');
  indicator.id = 'vision-indicator';
  indicator.className = 'hud__vision';
  indicator.hidden = true;
  indicator.setAttribute('role', 'status');
  indicator.setAttribute('aria-live', 'polite');
  indicator.textContent = '👁 Vision';

  const header = hud.querySelector('.hud__header');
  if (header && typeof header.insertAdjacentElement === 'function') {
    header.insertAdjacentElement('afterend', indicator);
  } else {
    hud.prepend(indicator);
  }

  const popup = doc.createElement('aside');
  popup.id = 'vision-popup';
  popup.className = 'hud__vision-popup';
  popup.hidden = true;
  popup.setAttribute('role', 'alertdialog');
  popup.setAttribute('aria-label', 'Vision needed');

  const message = doc.createElement('p');
  message.className = 'hud__vision-message';

  const dismiss = doc.createElement('button');
  dismiss.type = 'button';
  dismiss.className = 'hud__vision-dismiss';
  dismiss.textContent = 'Not now';
  dismiss.addEventListener('click', () => {
    dismissedKey = popup.dataset.key ?? null;
    popup.hidden = true;
  });

  popup.append(message, dismiss);
  const footer = hud.querySelector('.hud__footer');
  if (footer && typeof footer.insertAdjacentElement === 'function') {
    footer.insertAdjacentElement('beforebegin', popup);
  } else {
    hud.append(popup);
  }

  mounted = { doc, indicator, popup, message };
  return mounted;
}

/**
 * Render one vision state into the HUD. Returns false when there is no DOM
 * (the tests import this module headlessly).
 *
 * @param {VisionState} state
 * @param {Document} [doc]
 * @returns {boolean}
 */
export function renderVision(state, doc = globalThis.document) {
  if (!doc || typeof doc.getElementById !== 'function') return false;
  const view = ensureMounted(doc);
  if (view === null) return false;

  view.indicator.hidden = !state.active;
  view.indicator.dataset.active = String(state.active);

  const key = popupKey(state);
  const show = shouldShowPopup(state) && dismissedKey !== key;
  view.popup.hidden = !show;
  view.popup.dataset.key = key;
  view.message.textContent = state.message ?? '';
  return true;
}

/** Test seam: reset the module's UI-only state between renders. */
export function resetVisionUi() {
  mounted = null;
  dismissedKey = null;
}
