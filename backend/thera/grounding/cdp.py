"""Chrome DevTools Protocol rung of the grounding resolver.

Two of ADR-0005's rungs live here:

1. **DOM** — find an element by visible text or accessible name, then read its
   bounding rect. We query the *live* DOM (after JS has run) via
   `Runtime.evaluate`; that walk already recurses into open shadow roots. If the
   target looks like an explicit CSS selector (`#id`, `.class`, `[attr=value]`)
   we additionally resolve it with `DOM.querySelector` + `DOM.getBoxModel`.
2. **AX tree** — `Accessibility.getFullAXTree`, matched on accessible name and
   converted to a rect via the node's `backendDOMNodeId`. This catches elements
   that are not queryable in the DOM (closed shadow roots, `div`-buttons with
   an ARIA role) but still expose an accessible name.

Both rungs read CSS-pixel geometry (viewport coordinates) and return *screen*
coordinates: see `_screen_point` for the composed conversion and its caveats.

The websocket transport is injectable (`Transport`) so all of this is testable
with no browser running. `FakeCdpTransport` is the test double; the real
`WebSocketTransport` is only constructed when a page target is actually found.

The public entry points return a `CdpPoint` (screen pixels), or `None` on a
miss. Connection problems raise `CdpError` with an actionable message, which the
resolver catches and treats as a rung miss (see `resolver.py`). Every malformed
protocol reply is normalised to `CdpError` at the parse site, so a wrong-shaped
`json.loads` result can never surface as an `AttributeError`/`TypeError`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Protocol


class CdpError(RuntimeError):
    """Any failure talking to Chrome: no browser, bad reply, closed socket."""


@dataclass(frozen=True)
class CdpPoint:
    """A located point, in *screen* pixels.

    The rungs read viewport CSS pixels and convert to screen pixels internally
    (see `_screen_point`), so callers always receive one coordinate space and
    the EWMH rung's screen pixels compose uniformly.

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

    Because `Runtime.evaluate` is used both for element lookup and for viewport
    metrics, `evaluate` optionally maps a *substring of the evaluated
    expression* to a response, consulted first. This lets a test answer the
    metrics call (whose expression carries the `thera:viewport-metrics` marker)
    separately from the element walk — and lets tests assert the exact params of
    any call via `calls` / `calls_of`.
    """

    def __init__(
        self,
        responses: dict[str, str | CdpError],
        *,
        evaluate: dict[str, str | CdpError] | None = None,
    ) -> None:
        self._responses = responses
        self._evaluate = dict(evaluate or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, method: str, params: dict[str, Any]) -> str:
        self.calls.append((method, params))
        if method == "Runtime.evaluate":
            expression = params.get("expression", "")
            for needle, value in self._evaluate.items():
                if needle in expression:
                    return self._value(value)
        if method not in self._responses:
            raise CdpError(f"unexpected CDP method {method!r}")
        return self._value(self._responses[method])

    @staticmethod
    def _value(value: str | CdpError) -> str:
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

    Requires the `websocket-client` package (declared in `pyproject.toml`); the
    import is deferred so the rest of the module (and its tests) work without
    it installed. When it is genuinely missing the constructor raises
    `CdpError`, which `build_default_resolver` turns into an EWMH-only resolver
    plus a logged warning — never a silent degradation.
    """

    def __init__(self, websocket_url: str, *, timeout: float = 5.0) -> None:
        try:
            import websocket  # type: ignore
        except ImportError as exc:  # pragma: no cover - only when really used
            raise CdpError(
                "the CDP grounding rung needs the `websocket-client` package; "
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
            if not isinstance(message, dict):
                raise CdpError(f"CDP sent a non-object message for {method}: {raw!r}")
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
        CdpError: Chrome is unreachable, the listing is malformed (not a JSON
            list of objects — e.g. a foreign listener answered), or it contains
            no page targets — with a message naming the fix.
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
    if not isinstance(targets, list):
        raise CdpError(
            f"{target} returned {type(targets).__name__}, not a JSON list "
            f"(is something else listening on port {port}?)"
        )

    for entry in targets:
        if not isinstance(entry, dict):
            continue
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
#:
#: This is the *only* text/name walk: it already recurses into open shadow
#: roots (`if (el.shadowRoot) collect(el.shadowRoot)`), so no second
#: "shadow-piercing" pass is needed.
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

#: Window/viewport metrics used to convert viewport CSS pixels into screen
#: pixels (see `_screen_point`). The `thera:viewport-metrics` marker is what
#: lets a fake transport answer this call separately from the element walk.
_VIEWPORT_METRICS_EXPRESSION = """
(() => {
  /* thera:viewport-metrics */
  return {
    screenX: window.screenX,
    screenY: window.screenY,
    outerW: window.outerWidth,
    outerH: window.outerHeight,
    innerW: window.innerWidth,
    innerH: window.innerHeight,
    dpr: window.devicePixelRatio
  };
})()
"""

#: A target is treated as an explicit CSS selector only when it clearly looks
#: like one: `#id`, `.class`, or a single limited `[attr=value]` predicate.
#: Natural-language targets ("Save", "the minimize button") must *not* be fed to
#: `DOM.querySelector`, or the bare word `button` would ground to the first
#: `<button>` on the page regardless of its text — a false positive. Those
#: targets are handled by the text/name walk (which also pierces open shadow
#: roots) and, failing that, by the AX rung.
_SELECTOR_PATTERN = re.compile(
    r"""^\[[A-Za-z_][\w-]*\s*=\s*("[^"]*"|'[^']*'|[^\]\s]+)\]$"""
)


def _looks_like_selector(target: str) -> bool:
    """Whether `target` is an explicit CSS-selector-shaped string.

    Deliberately narrow (documented carve-out): `#id`, `.class`, or
    `[attr=value]`. Everything else — including bare tag names — is treated as
    natural language and left to the text/name and AX walks.
    """
    stripped = target.strip()
    if not stripped:
        return False
    if stripped[0] in "#.":
        return True
    return _SELECTOR_PATTERN.match(stripped) is not None


def _centre_from_box_model(model: Any) -> tuple[int, int] | None:
    if not isinstance(model, dict):
        return None
    content = model.get("content")
    if not isinstance(content, list) or len(content) < 8:
        return None
    try:
        xs = content[0::2]
        ys = content[1::2]
        return int((min(xs) + max(xs)) / 2), int((min(ys) + max(ys)) / 2)
    except (TypeError, ValueError):
        return None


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

        Tries, in order: a shadow-piercing text/name walk, then — only for
        selector-shaped targets (`#id`, `.class`, `[attr=value]`; see
        `_looks_like_selector`) — a plain `querySelector`. A natural-language
        target never reaches `querySelector`: the word `button` must not select
        the first `<button>` on the page when its text says otherwise.

        `window_hint` is the title substring of the intended window. It is
        forwarded into each call under a private key so a transport *may* scope
        to it; the current real transport does not read it (see `connector`
        history — page selection today happens in `discover_page_websocket_url`).
        """
        point = self._evaluate_point(_FIND_BY_TEXT_EXPRESSION % json.dumps(target), window_hint)
        if point is not None:
            return self._screen_point(point, "dom", window_hint)

        # Explicit selector: resolve it by node id, then read its box model.
        if _looks_like_selector(target):
            node_id = self._query_selector(target, window_hint)
            if node_id:
                rect = self._box_model(node_id, window_hint=window_hint)
                if rect is not None:
                    return self._screen_point(rect, "dom", window_hint)

        return None

    # -- AX rung ----------------------------------------------------------

    def find_in_ax_tree(self, target: str, window_hint: str | None = None) -> CdpPoint | None:
        """Find `target` by accessible name in the full AX tree. `None` on miss.

        Only nodes carrying a `backendDOMNodeId` can be turned into a rect;
        purely presentational name matches are skipped. The backend node id is
        a `DOM.BackendNodeId`, so it is passed to `DOM.getBoxModel` as
        `backendNodeId` — *not* as `nodeId` (which is a different id space).
        """
        raw = self._transport.call(
            "Accessibility.getFullAXTree", self._scoped({}, window_hint)
        )
        try:
            tree = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed AX tree reply: {raw!r}") from exc
        if not isinstance(tree, dict):
            raise CdpError(f"malformed AX tree reply: {raw!r}")
        nodes = tree.get("nodes")
        if not isinstance(nodes, list):
            raise CdpError(f"malformed AX tree reply (no nodes list): {raw!r}")

        wanted = target.lower()
        for node in nodes:
            if not isinstance(node, dict):
                continue
            name = node.get("name")
            if not isinstance(name, dict):
                continue
            value = name.get("value")
            if not isinstance(value, str) or value.lower() != wanted:
                continue
            backend_id = node.get("backendDOMNodeId")
            if not isinstance(backend_id, int):
                continue
            rect = self._box_model(window_hint=window_hint, backend_node_id=backend_id)
            if rect is not None:
                return self._screen_point(rect, "ax_tree", window_hint)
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

    def _evaluate_value(self, expression: str, window_hint: str | None = None) -> Any:
        """Run `expression` by value, returning the JSON value or raising CdpError.

        A wrong-shaped envelope (`payload` or `result` not an object) is
        normalised to `CdpError`; an expression that legitimately evaluates to
        `null`/`undefined` returns `None`.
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
        if not isinstance(payload, dict):
            raise CdpError(f"malformed Runtime.evaluate reply: {raw!r}")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise CdpError(f"malformed Runtime.evaluate reply: {raw!r}")
        return result.get("value")

    def _evaluate_point(
        self, expression: str, window_hint: str | None = None
    ) -> tuple[int, int] | None:
        """Run an expression returning a rect `{x, y, width, height}` or `null`.

        Returns the centre of the rect (viewport CSS pixels), or `None` when the
        expression produced no element.
        """
        value = self._evaluate_value(expression, window_hint)
        if not isinstance(value, dict):
            return None
        return _centre_from_rect(value)

    def _viewport_metrics(self, window_hint: str | None = None) -> dict[str, float]:
        """Read window metrics needed to convert viewport CSS px -> screen px.

        Returns `screenX, screenY, outerW, outerH, innerW, innerH, dpr`.
        Raises `CdpError` when the reply is not a usable metrics object, so a
        missing metrics rung becomes a rung miss rather than a fabricated point.
        """
        value = self._evaluate_value(_VIEWPORT_METRICS_EXPRESSION, window_hint)
        if not isinstance(value, dict):
            raise CdpError(f"viewport metrics evaluation produced {value!r}, not an object")
        keys = ("screenX", "screenY", "outerW", "outerH", "innerW", "innerH", "dpr")
        try:
            metrics = {key: float(value[key]) for key in keys}
        except (KeyError, TypeError, ValueError) as exc:
            raise CdpError(f"malformed viewport metrics: {value!r}") from exc
        if metrics["dpr"] <= 0:
            raise CdpError(f"malformed viewport metrics (dpr={metrics['dpr']}): {value!r}")
        return metrics

    def _screen_point(
        self, css_point: tuple[int, int], method: str, window_hint: str | None = None
    ) -> CdpPoint:
        """Convert a viewport-CSS-pixel centre to *device* (screen) pixels.

        CSSOM View reports `window.screenX/screenY` and `outerWidth/Height`/
        `innerWidth/Height` in CSS pixels, while `xdotool` addresses device
        (framebuffer) pixels. So the *entire* screen-space sum is scaled by the
        device-pixel ratio::

            screen_x = (screenX + (outerW - innerW) + css_x) * dpr
            screen_y = (screenY + (outerH - innerH) + css_y) * dpr

        `screenX/screenY` is the outer window's top-left on screen and the
        `outer - inner` term is the browser chrome (the strip above/left of the
        viewport); both are CSS pixels, hence inside the scale. `dpr` folds
        device scale *and* page zoom into one scalar. Strictly, page zoom scales
        only the in-page offset (`css_x`), while device scale scales the whole
        sum; separating the two would need CDP `Browser.getWindowBounds`
        (window left/top in device pixels) in the same session. We accept the
        approximation: at zoom != 100% the point lands nearby but slightly
        off (never the gross viewport/device origin error), which is fine for a
        button-sized target. `outerWidth - innerWidth` also lumps left and right
        chrome together instead of giving the left chrome exactly. Applied
        identically to the DOM and AX rungs.
        """
        metrics = self._viewport_metrics(window_hint)
        left_chrome = metrics["outerW"] - metrics["innerW"]
        top_chrome = metrics["outerH"] - metrics["innerH"]
        x = int((metrics["screenX"] + left_chrome + css_point[0]) * metrics["dpr"])
        y = int((metrics["screenY"] + top_chrome + css_point[1]) * metrics["dpr"])
        return CdpPoint(x=x, y=y, method=method)

    def _query_selector(self, selector: str, window_hint: str | None = None) -> int | None:
        """Resolve a node id for `selector`, returning `None` on no match."""
        raw = self._transport.call("DOM.getDocument", self._scoped({"depth": 0}, window_hint))
        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed DOM.getDocument reply: {raw!r}") from exc
        if not isinstance(document, dict):
            raise CdpError(f"malformed DOM.getDocument reply: {raw!r}")
        root = document.get("root")
        if not isinstance(root, dict) or not isinstance(root.get("nodeId"), int):
            raise CdpError(f"malformed DOM.getDocument reply: {raw!r}")
        root_id = root["nodeId"]

        raw = self._transport.call(
            "DOM.querySelector",
            self._scoped({"nodeId": root_id, "selector": selector}, window_hint),
        )
        try:
            reply = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed DOM.querySelector reply: {raw!r}") from exc
        if not isinstance(reply, dict):
            raise CdpError(f"malformed DOM.querySelector reply: {raw!r}")
        node_id = reply.get("nodeId", 0)
        if not isinstance(node_id, int):
            raise CdpError(f"malformed DOM.querySelector reply: {raw!r}")
        return node_id or None

    def _box_model(
        self,
        node_id: int | None = None,
        window_hint: str | None = None,
        *,
        backend_node_id: int | None = None,
    ) -> tuple[int, int] | None:
        """Centre of a node's content box via `DOM.getBoxModel` (viewport CSS px).

        Exactly one of `node_id` (a `DOM.NodeId`, from `DOM.querySelector`) or
        `backend_node_id` (a `DOM.BackendNodeId`, from `AXNode.backendDOMNodeId`)
        must be given: they are different id spaces, and `DOM.getBoxModel`
        exposes them as the separate `nodeId` / `backendNodeId` parameters.
        """
        if (node_id is None) == (backend_node_id is None):
            raise ValueError(
                "exactly one of node_id or backend_node_id must be given to _box_model"
            )
        params = (
            {"backendNodeId": backend_node_id}
            if backend_node_id is not None
            else {"nodeId": node_id}
        )
        raw = self._transport.call("DOM.getBoxModel", self._scoped(params, window_hint))
        try:
            reply = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CdpError(f"malformed DOM.getBoxModel reply: {raw!r}") from exc
        if not isinstance(reply, dict):
            raise CdpError(f"malformed DOM.getBoxModel reply: {raw!r}")
        return _centre_from_box_model(reply.get("model"))
