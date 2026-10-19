"""Chrome DevTools Protocol rung of the grounding resolver.

Two of ADR-0005's rungs live here:

1. **DOM** — find an element by visible text or accessible name, then read its
   bounding rect. We query the *live* DOM (after JS has run) via
   `Runtime.evaluate`, and pierce open shadow roots while we are at it. If a
   plain `querySelector`/text walk misses, `DOM.getBoxModel` gives us the rect
   for a node id.
2. **AX tree** — `Accessibility.getFullAXTree`, matched on accessible name and
   converted to a rect via the node's `backendDOMNodeId`. This catches elements
   that are not queryable in the DOM (closed shadow roots, `div`-buttons with
   an ARIA role) but still expose an accessible name.

The websocket transport is injectable (`Transport`) so all of this is testable
with no browser running. `FakeCdpTransport` is the test double; the real
`WebSocketTransport` is only constructed when a page target is actually found.

The public entry points return a `CdpPoint`, or `None` on a miss. Connection
problems raise `CdpError` with an actionable message, which the resolver
catches and treats as a rung miss (see `resolver.py`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Protocol


class CdpError(RuntimeError):
    """Any failure talking to Chrome: no browser, bad reply, closed socket."""


@dataclass(frozen=True)
class CdpPoint:
    """A located point, in CSS pixels relative to the page viewport.

    `method` mirrors `GroundingMethod`'s value so the resolver can map it
    without importing back into this module.
    """

    x: int
    y: int
    method: str


class Transport(Protocol):
    """Minimal CDP transport: one method call, one result."""

    def call(self, method: str, params: dict[str, Any]) -> str: ...


# --------------------------------------------------------------------------
# Test double
# --------------------------------------------------------------------------


class FakeCdpTransport:
    """Canned protocol responses for tests.

    `responses` maps a CDP method name to either a JSON string (returned) or a
    `CdpError` (raised). Unknown methods raise `CdpError`, mirroring a real
    protocol error.
    """

    def __init__(self, responses: dict[str, str | CdpError]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, method: str, params: dict[str, Any]) -> str:
        self.calls.append((method, params))
        if method not in self._responses:
            raise CdpError(f"unexpected CDP method {method!r}")
        value = self._responses[method]
        if isinstance(value, CdpError):
            raise value
        return value

    def calls_of(self, method: str) -> list[dict[str, Any]]:
        return [params for name, params in self.calls if name == method]


# --------------------------------------------------------------------------
# Real transport
# --------------------------------------------------------------------------


class WebSocketTransport:
    """Real CDP transport over a websocket.

    Requires the `websocket-client` package; the import is deferred so the
    rest of the module (and its tests) work without it installed.
    """

    def __init__(self, websocket_url: str, *, timeout: float = 5.0) -> None:
        try:
            import websocket  # type: ignore
        except ImportError as exc:  # pragma: no cover - only when really used
            raise CdpError(
                "the EWMH/CDP grounding rung needs the `websocket-client` package; "
                "install it with `pip install websocket-client`"
            ) from exc
        try:
            self._ws = websocket.create_connection(websocket_url, timeout=timeout)
        except Exception as exc:  # pragma: no cover - network path
            raise CdpError(f"could not connect to Chrome at {websocket_url}: {exc}") from exc
        self._next_id = 1

    def call(self, method: str, params: dict[str, Any]) -> str:
        message_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": message_id, "method": method, "params": params})
        try:
            self._ws.send(payload)
        except Exception as exc:  # pragma: no cover - network path
            raise CdpError(f"CDP send failed for {method}: {exc}") from exc

        while True:  # skip interleaved CDP events until our reply arrives
            try:
                raw = self._ws.recv()
            except Exception as exc:  # pragma: no cover - network path
                raise CdpError(f"CDP recv failed for {method}: {exc}") from exc
            try:
                message = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise CdpError(f"CDP sent non-JSON for {method}: {raw!r}") from exc
            if message.get("id") != message_id:
                continue
            if "error" in message:
                raise CdpError(f"CDP error for {method}: {message['error']}")
            return json.dumps(message.get("result", {}))

    def close(self) -> None:  # pragma: no cover - network path
        try:
            self._ws.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Page-target discovery
# --------------------------------------------------------------------------

Opener = Callable[[str], str]


def _default_opener(url: str) -> str:
    """GET `url`, returning the body as text. Raises `CdpError` on failure."""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        raise CdpError(f"could not reach {url}: {exc}") from exc


def discover_page_websocket_url(
    port: int = 9222,
    *,
    opener: Opener | None = None,
    url: str | None = None,
) -> str:
    """Find the first page target's websocket URL via the `/json` listing.

    Chrome exposes `http://127.0.0.1:<port>/json` when started with
    `--remote-debugging-port=<port>`. We pick the first entry of `type: "page"`.

    Raises:
        CdpError: Chrome is unreachable, the listing is malformed, or it
            contains no page targets — with a message naming the fix.
    """
    opener = opener or _default_opener
    target = url or f"http://127.0.0.1:{port}/json"
    try:
        body = opener(target)
    except CdpError:
        raise
    except Exception as exc:
        raise CdpError(
            f"could not reach {target} ({exc}). Is Chrome running with "
            f"`--remote-debugging-port={port}`?"
        ) from exc
    try:
        targets = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CdpError(
            f"{target} did not return JSON (is something else listening on port {port}?)"
        ) from exc

    for entry in targets:
        if entry.get("type") == "page" and entry.get("webSocketDebuggerUrl"):
            return str(entry["webSocketDebuggerUrl"])

    raise CdpError(
        f"no page target on http://127.0.0.1:{port}/json. Is Chrome running with "
        f"`--remote-debugging-port={port}`? (with a display: "
        f"`chromium --remote-debugging-port={port}`; headless: "
        f"`--headless=new --remote-debugging-port={port}`)"
    )


# --------------------------------------------------------------------------
# Expressions
# --------------------------------------------------------------------------

#: Walks the document (including open shadow roots) for an element whose
#: visible text or accessible name matches `needle`, then returns its bounding
#: rect as `{x, y, width, height}` (viewport CSS pixels). The centre is
#: computed in Python so the arithmetic is unit-testable. Returns `null` on no
#: match. The needle is JSON-encoded into the expression so quotes/backslashes
#: cannot break out.
_FIND_BY_TEXT_EXPRESSION = """
(() => {
  const needle = %s;
  const wanted = needle.toLowerCase();
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const accessibleName = (el) =>
    (el.getAttribute('aria-label') ||
     el.getAttribute('title') ||
     el.getAttribute('alt') ||
     (el.labels && el.labels.length ? Array.from(el.labels).map(l => l.textContent).join(' ') : '') ||
     (el.tagName === 'INPUT' && el.value) ||
     '').toLowerCase();
  const textOf = (el) => (el.innerText || el.textContent || '').trim().toLowerCase();

  const candidates = [];
  const collect = (root) => {
    for (const el of root.querySelectorAll('*')) {
      candidates.push(el);
      if (el.shadowRoot) collect(el.shadowRoot);
    }
  };
  collect(document);

  const scored = [];
  for (const el of candidates) {
    if (!visible(el)) continue;
    const text = textOf(el);
    const name = accessibleName(el);
    // Prefer interactive elements and exact matches.
    if (text === wanted || name === wanted) {
      scored.push({el, score: 2});
    } else if (name.includes(wanted) || text.includes(wanted)) {
      scored.push({el, score: 1});
    }
  }
  if (!scored.length) return null;
  // Highest score; for ties, the smallest element (most specific).
  scored.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    const ar = a.el.getBoundingClientRect();
    const br = b.el.getBoundingClientRect();
    return ar.width * ar.height - br.width * br.height;
  });
  const rect = scored[0].el.getBoundingClientRect();
  return {x: rect.left, y: rect.top, width: rect.width, height: rect.height};
})()
"""

#: Deliberately simple shadow-piercing fallback used after the text walk and a
#: plain `querySelector` both miss. Walks open shadow roots with a CSS
#: selector, because `querySelector` cannot cross a shadow boundary.
_SHADOW_PIERCE_EXPRESSION = """
(() => {
  const wanted = %s;
  const matches = (root) => {
    const found = Array.from(root.querySelectorAll('*')).filter((el) => {
      const r = el.getBoundingClientRect();
      if (!(r.width > 0 && r.height > 0)) return false;
      const name = (el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('title')) || '').toLowerCase();
      const text = (el.innerText || el.textContent || '').trim().toLowerCase();
      return name === wanted || text === wanted;
    });
    const out = [];
    for (const el of found) out.push(el);
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) out.push(...matches(el.shadowRoot));
    }
    return out;
  };
  const hits = matches(document);
  if (!hits.length) return null;
  const rect = hits[0].getBoundingClientRect();
  return {x: rect.left, y: rect.top, width: rect.width, height: rect.height};
})()
"""


def _centre_from_box_model(model: dict[str, Any]) -> tuple[int, int] | None:
    content = model.get("content")
    if not content or len(content) < 8:
        return None
    xs = content[0::2]
    ys = content[1::2]
    return int((min(xs) + max(xs)) / 2), int((min(ys) + max(ys)) / 2)


def _centre_from_rect(rect: dict[str, Any]) -> tuple[int, int] | None:
    """Centre of a `{x, y, width, height}` rect, or `None` if malformed."""
    try:
        x = float(rect["x"])
        y = float(rect["y"])
        width = float(rect["width"])
        height = float(rect["height"])
    except (KeyError, TypeError, ValueError):
        return None
    return int(x + width / 2), int(y + height / 2)


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------


class CdpClient:
    """Locate elements over CDP. One instance may be reused across calls."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    # -- DOM rung ---------------------------------------------------------

    def find_element(self, target: str, window_hint: str | None = None) -> CdpPoint | None:
        """Find `target` by visible text or accessible name. `None` on miss.

        Tries, in order: a shadow-piercing text/name walk, a plain
        `querySelector` by id/CSS-ish text, then a shadow-piercing CSS walk.

        `window_hint` is the title substring of the intended window. It is
        threaded into each call under a private key so a transport *may* scope
        to it; the current real transport does not read it (see `connector`
        history — page selection today happens in `discover_page_websocket_url`).
        """
        point = self._evaluate_point(_FIND_BY_TEXT_EXPRESSION % json.dumps(target), window_hint)
        if point is not None:
            return CdpPoint(x=point[0], y=point[1], method="dom")

        # Fallback 1: treat the target as a CSS selector / id.
        node_id = self._query_selector(target, window_hint)
        if node_id:
            rect = self._box_model(node_id, window_hint)
            if rect is not None:
                return CdpPoint(x=rect[0], y=rect[1], method="dom")

        # Fallback 2: shadow-piercing walk for elements the first pass skipped.
        point = self._evaluate_point(_SHADOW_PIERCE_EXPRESSION % json.dumps(target), window_hint)
        if point is not None:
            return CdpPoint(x=point[0], y=point[1], method="dom")

        return None

    # -- AX rung ----------------------------------------------------------

    def find_in_ax_tree(self, target: str, window_hint: str | None = None) -> CdpPoint | None:
        """Find `target` by accessible name in the full AX tree. `None` on miss.

        Only nodes carrying a `backendDOMNodeId` can be turned into a rect;
        purely presentational name matches are skipped.
        """
        raw = self._transport.call(
            "Accessibility.getFullAXTree", self._scoped({}, window_hint)
        )
        try:
            tree = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed AX tree reply: {raw!r}") from exc

        wanted = target.lower()
        for node in tree.get("nodes", []):
            name = (node.get("name") or {}).get("value")
            if not name or name.lower() != wanted:
                continue
            backend_id = node.get("backendDOMNodeId")
            if backend_id is None:
                continue
            rect = self._box_model(backend_id, window_hint)
            if rect is not None:
                return CdpPoint(x=rect[0], y=rect[1], method="ax_tree")
        return None

    # -- internals --------------------------------------------------------

    @staticmethod
    def _scoped(params: dict[str, Any], window_hint: str | None) -> dict[str, Any]:
        """Attach the window hint to a CDP call so a transport *may* scope to it.

        Recorded under a private key the protocol ignores. This is an offered
        hook, not a implemented feature: the current `WebSocketTransport`
        connects to one page chosen in advance (`discover_page_websocket_url`)
        and does not read the hint. A transport that owns several connections
        can act on the hint to pick the right page; with the default transport
        the hint is inert beyond being observable in tests.
        """
        if window_hint is None:
            return params
        return {**params, "_theraWindowHint": window_hint}

    def _evaluate_point(
        self, expression: str, window_hint: str | None = None
    ) -> tuple[int, int] | None:
        """Run an expression returning a rect `{x, y, width, height}` or `null`.

        Returns the centre of the rect, or `None` when the expression produced
        no element.
        """
        raw = self._transport.call(
            "Runtime.evaluate",
            self._scoped(
                {"expression": expression, "returnByValue": True, "awaitPromise": False},
                window_hint,
            ),
        )
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed Runtime.evaluate reply: {raw!r}") from exc

        result = payload.get("result", {})
        value = result.get("value")
        if not isinstance(value, dict):
            return None
        return _centre_from_rect(value)

    def _query_selector(self, selector: str, window_hint: str | None = None) -> int | None:
        """Resolve a node id for `selector`, returning `None` on no match."""
        raw = self._transport.call("DOM.getDocument", self._scoped({"depth": 0}, window_hint))
        try:
            root_id = json.loads(raw)["root"]["nodeId"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise CdpError(f"malformed DOM.getDocument reply: {raw!r}") from exc

        raw = self._transport.call(
            "DOM.querySelector",
            self._scoped({"nodeId": root_id, "selector": selector}, window_hint),
        )
        try:
            node_id = json.loads(raw).get("nodeId", 0)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed DOM.querySelector reply: {raw!r}") from exc
        return node_id or None

    def _box_model(self, node_id: int, window_hint: str | None = None) -> tuple[int, int] | None:
        """Centre of a node's content box via `DOM.getBoxModel`."""
        raw = self._transport.call(
            "DOM.getBoxModel", self._scoped({"nodeId": node_id}, window_hint)
        )
        try:
            model = json.loads(raw).get("model", {})
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed DOM.getBoxModel reply: {raw!r}") from exc
        return _centre_from_box_model(model)
