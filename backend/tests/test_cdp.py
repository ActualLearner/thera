"""CDP client rung: locate elements by text / accessible name, bounding rects,
shadow-DOM piercing.

The transport is injectable, so these tests run with no browser running.
"""

from __future__ import annotations

import json

import pytest

from thera.grounding.cdp import (
    CdpClient,
    CdpError,
    FakeCdpTransport,
    discover_page_websocket_url,
)


# --------------------------------------------------------------------------
# Fake transport
# --------------------------------------------------------------------------


def test_fake_transport_records_calls_and_returns_canned_results():
    transport = FakeCdpTransport(
        {
            "DOM.querySelector": json.dumps({"nodeId": 7}),
        }
    )
    result = transport.call("DOM.querySelector", {"nodeId": 1, "selector": "#save"})
    assert json.loads(result)["nodeId"] == 7
    assert transport.calls == [("DOM.querySelector", {"nodeId": 1, "selector": "#save"})]


def test_fake_transport_unknown_method_raises_protocol_error():
    transport = FakeCdpTransport({})
    with pytest.raises(CdpError):
        transport.call("DOM.notARealThing", {})


def test_fake_transport_can_register_error_for_method():
    transport = FakeCdpTransport({"DOM.querySelector": CdpError("Node not found")})
    with pytest.raises(CdpError, match="Node not found"):
        transport.call("DOM.querySelector", {})


# --------------------------------------------------------------------------
# Element lookup by text via Runtime.evaluate (the primary query path)
# --------------------------------------------------------------------------


def _rect_response(x, y, width, height):
    """A canned Runtime.evaluate result wrapping a getBoundingClientRect."""
    payload = {"x": x, "y": y, "width": width, "height": height}
    return json.dumps(
        {"result": {"type": "object", "value": payload}}
    )


def test_find_by_text_returns_centre_of_bounding_rect():
    transport = FakeCdpTransport(
        {"Runtime.evaluate": _rect_response(100, 200, 80, 40)}
    )
    client = CdpClient(transport)
    point = client.find_element("Save")
    assert point is not None
    assert (point.x, point.y) == (140, 220)
    assert point.method == "dom"


def test_find_by_text_passes_needle_into_evaluated_expression():
    transport = FakeCdpTransport({"Runtime.evaluate": _rect_response(0, 0, 10, 10)})
    client = CdpClient(transport)
    client.find_element("Save")
    method, params = transport.calls[0]
    assert method == "Runtime.evaluate"
    assert "Save" in params["expression"]


def test_find_by_text_returns_none_when_expression_yields_null():
    # A full clean miss: the text walk, the selector query, and the
    # shadow-piercing walk all come up empty.
    transport = FakeCdpTransport(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "object", "subtype": "null", "value": None}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 0}),
        }
    )
    client = CdpClient(transport)
    assert client.find_element("Nope") is None


def test_find_by_text_falls_back_to_dom_queryselector_when_evaluate_misses():
    # Runtime.evaluate finds nothing (closed shadow DOM / non-standard node),
    # then DOM.getDocument + querySelector locates a match.
    transport = FakeCdpTransport(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 9}),
            "DOM.getBoxModel": json.dumps(
                {
                    "model": {
                        "content": [10, 20, 50, 20, 50, 60, 10, 60],
                    }
                }
            ),
        }
    )
    client = CdpClient(transport)
    point = client.find_element("Save")
    assert point is not None
    assert (point.x, point.y) == (30, 40)
    assert point.method == "dom"


def test_shadow_piercing_query_is_used_when_plain_selector_misses():
    transport = FakeCdpTransport(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 0}),
        }
    )
    client = CdpClient(transport)
    assert client.find_element("Save") is None
    # The piercing expression must have been attempted after the plain miss.
    expressions = [
        params.get("expression", "")
        for method, params in transport.calls
        if method == "Runtime.evaluate"
    ]
    assert any("shadowRoot" in e for e in expressions)


# --------------------------------------------------------------------------
# AX tree rung
# --------------------------------------------------------------------------


def test_find_in_ax_tree_matches_by_accessible_name():
    ax_tree = json.dumps(
        {
            "nodes": [
                {"nodeId": "1", "role": {"value": "RootWebArea"}, "name": {"value": "Doc"}},
                {
                    "nodeId": "2",
                    "role": {"value": "button"},
                    "name": {"value": "Save"},
                    "backendDOMNodeId": 42,
                },
            ]
        }
    )
    transport = FakeCdpTransport(
        {
            "Accessibility.getFullAXTree": ax_tree,
            # Then the client turns the backend node id into a box model.
            "DOM.getBoxModel": json.dumps(
                {"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}
            ),
        }
    )
    client = CdpClient(transport)
    point = client.find_in_ax_tree("Save")
    assert point is not None
    assert (point.x, point.y) == (50, 25)
    assert point.method == "ax_tree"


def test_find_in_ax_tree_returns_none_on_no_name_match():
    ax_tree = json.dumps(
        {
            "nodes": [
                {"nodeId": "2", "role": {"value": "button"}, "name": {"value": "Cancel"}},
            ]
        }
    )
    transport = FakeCdpTransport({"Accessibility.getFullAXTree": ax_tree})
    client = CdpClient(transport)
    assert client.find_in_ax_tree("Save") is None


def test_ax_match_without_backend_node_id_is_skipped():
    ax_tree = json.dumps(
        {
            "nodes": [
                {"nodeId": "3", "role": {"value": "StaticText"}, "name": {"value": "Save"}},
            ]
        }
    )
    transport = FakeCdpTransport({"Accessibility.getFullAXTree": ax_tree})
    client = CdpClient(transport)
    assert client.find_in_ax_tree("Save") is None


# --------------------------------------------------------------------------
# Port discovery
# --------------------------------------------------------------------------


def test_discover_page_websocket_url_reads_json_listing():
    listing = json.dumps(
        [
            {"type": "page", "url": "about:blank", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/AAA"},
            {"type": "service_worker", "url": "x", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/BBB"},
        ]
    )
    opener = lambda url: listing  # noqa: E731
    url = discover_page_websocket_url(port=9222, opener=opener)
    assert url == "ws://127.0.0.1:9222/devtools/page/AAA"


def test_discover_page_websocket_url_raises_actionable_error_when_no_chrome():
    def opener(url):
        raise ConnectionRefusedError("nothing listening")

    with pytest.raises(CdpError) as excinfo:
        discover_page_websocket_url(port=9222, opener=opener)
    message = str(excinfo.value)
    assert "9222" in message
    assert "--remote-debugging-port" in message
