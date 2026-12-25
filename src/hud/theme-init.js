/*
 * Set the saved theme before first paint.
 *
 * A classic (non-module) script in <head> so the attribute lands before the
 * stylesheet paints; self-hosted because the Tauri CSP forbids inline script.
 * `?theme=light|dark` is a demo-only review hook: it is honoured only when
 * `?demo` is also present, and it wins over the saved choice so a screenshot
 * never depends on the machine's storage. Real mode always uses the saved
 * choice (or the dark default).
 */
try {
  var params = new URLSearchParams(location.search);
  var isDemo = params.get('demo') !== null;
  var query = isDemo ? params.get('theme') : null;
  var saved = localStorage.getItem('thera-theme');
  var theme = query === 'light' || query === 'dark' ? query : saved;
  if (theme === 'light' || theme === 'dark') {
    document.documentElement.dataset.theme = theme;
  }
} catch (e) {
  /* storage or URL parsing unavailable: keep the dark default */
}
