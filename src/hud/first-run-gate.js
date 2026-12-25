/**
 * Thera HUD — the first-run routing gate (ticket 28).
 *
 * The console page asks the Desktop Shell whether the first-run marker exists
 * (`first_run_status`, owned by the shell — never by the settings store). The
 * pure decision lives here; `app.js` calls [`shouldOpenFirstRun`] with the
 * answer and redirects to `first-run.html` only on an honest
 * "marker is missing".
 *
 * Honesty rules:
 *   - the marker is presence-based: anything the shell can read means the run
 *     completed, so `completed:true` stays on the console;
 *   - a status the page failed to obtain is never read as either "completed"
 *     or "first run": it fails OPEN to the console with the reason named;
 *   - the decision is pure and node-testable, the wrapper is one Tauri call.
 */

/** The address a rerouted landing goes to, relative to the HUD root. */
export const FIRST_RUN_HREF = './first-run.html';

/**
 * The routing decision over one `first_run_status` answer.
 * `open:false` ALWAYS consumes the reason: an unclear status must be logged,
 * never silently treated as either outcome.
 * @param {unknown} status the shell's `{completed, path, reason}` answer
 * @returns {{open: boolean, redirect: string|null, reason: string|null}}
 */
export function shouldOpenFirstRun(status) {
  const completed =
    status && typeof status === 'object' && !Array.isArray(status)
      ? status.completed
      : null;
  if (completed === false) {
    if (typeof status.reason === 'string' && status.reason.length > 0) {
      // A read failure reported by the shell: not the missing-marker case.
      return { open: false, redirect: null, reason: status.reason };
    }
    return { open: true, redirect: FIRST_RUN_HREF, reason: null };
  }
  if (completed === true) return { open: false, redirect: null, reason: null };
  return {
    open: false,
    redirect: null,
    reason: 'the first-run marker could not be read; continuing to the console',
  };
}

/**
 * One Tauri call for `first_run_status`. Throws so the caller can distinguish
 * "no bridge / failed call" from a real `{completed}` answer.
 */
export async function firstRunStatus() {
  const tauri = /** @type {any} */ (globalThis).__TAURI__;
  if (!tauri?.core?.invoke) throw new Error('no Desktop Shell bridge');
  return tauri.core.invoke('first_run_status');
}
