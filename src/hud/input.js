/**
 * Thera HUD — typed-goal input state (ticket 21).
 *
 * Pure, dependency-free state machine for the HUD input row, in the style of
 * reduce.js/queue.js so `node --test` can import it headlessly. The row may
 * send a typed goal only when BOTH are true:
 *   - a Desktop Shell bridge exists (`window.__TAURI__` was injected), and
 *   - the shell reported a live Agent Backend sidecar (the `sidecar_status`
 *     command, refreshed whenever a HUD frame arrives — frames prove the
 *     bridge, the query proves the sidecar).
 *
 * One accepted send is exactly one `hud_invoke` shell call; the backend
 * parses it (`{"type":"invoke","goal":"…"}`, owned by
 * `src-tauri/src/ipc.rs` / `backend/thera/queue/deferred.py`). Blank input
 * sends nothing — the HUD never fabricates frames (A3).
 */

/**
 * @typedef {object} InputState
 * @property {boolean} bridge  The shell bridge was found at boot.
 * @property {boolean} live    The shell last reported a live sidecar.
 */

/**
 * @typedef {'bridge-found'|'sidecar-running'|'sidecar-down'} InputEvent
 */

/** @returns {InputState} */
export function initialInput() {
  return { bridge: false, live: false };
}

/**
 * Reduce one input event. Pure: closed event set — an unknown event is an
 * internal logic error and crashes loudly (B5), never a silent state.
 *
 * @param {InputState} state
 * @param {InputEvent} event
 * @returns {InputState}
 */
export function reduceInput(state, event) {
  switch (event) {
    case 'bridge-found':
      return { ...state, bridge: true };
    case 'sidecar-running':
      // A liveness report is only meaningful over a bridge; without one the
      // row stays inert regardless of what any command would claim.
      return state.bridge ? { ...state, live: true } : state;
    case 'sidecar-down':
      return { ...state, live: false };
    default:
      throw new TypeError(`unknown input event: ${JSON.stringify(event)}`);
  }
}

/**
 * Whether the row may send a goal right now.
 * @param {InputState} state
 * @returns {boolean}
 */
export function canSend(state) {
  return state.bridge && state.live;
}

/**
 * The typed goal to send, or null when the input is not sendable.
 * Empty/whitespace-only input is never a send (no fake frames); a usable
 * goal is trimmed exactly once, here, before it leaves the HUD.
 *
 * @param {unknown} text
 * @returns {string|null}
 */
export function normalizeGoal(text) {
  if (typeof text !== 'string') return null;
  const trimmed = text.trim();
  return trimmed.length > 0 ? trimmed : null;
}
