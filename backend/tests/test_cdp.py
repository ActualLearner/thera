"""CDP client rung: locate elements by text / accessible name, bounding rects,
shadow-DOM piercing, viewport -> screen conversion.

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

#: Marker carried by the viewport-metrics expression; lets a fake answer the
#: metrics `Runtime.evaluate` separately from the element walk.
METRICS_MARKER = "thera:viewport-metrics"


def _metrics(
    screenX=0, screenY=0, outerW=800, outerH=600, innerW=800, innerH=600, dpr=1
):
    """A canned viewport-metrics Runtime.evaluate result."""
    return json.dumps(
        {
            "result": {
                "type": "object",
                "value": {
                    "screenX": screenX,
                    "screenY": screenY,
                    "outerW": outerW,
                    "outerH": outerH,
                    "innerW": innerW,
                    "innerH": innerH,
                    "dpr": dpr,
                },
            }
        }
    )


#: Identity metrics: no window offset, no chrome, dpr 1 — so screen == viewport
#: CSS pixels and the older coordinate expectations stay valid.
IDENTITY_METRICS = _metrics()


def _fake(responses, *, metrics=IDENTITY_METRICS, evaluate=None):
    mapping = {METRICS_MARKER: metrics}
    if evaluate:
        mapping.update(evaluate)
    return FakeCdpTransport(responses, evaluate=mapping)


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
    assert transport.calls_of("DOM.querySelector") == [{"nodeId": 1, "selector": "#save"}]


def test_fake_transport_unknown_method_raises_protocol_error():
    transport = FakeCdpTransport({})
    with pytest.raises(CdpError):
        transport.call("DOM.notARealThing", {})


def test_fake_transport_can_register_error_for_method():
    transport = FakeCdpTransport({"DOM.querySelector": CdpError("Node not found")})
    with pytest.raises(CdpError, match="Node not found"):
        transport.call("DOM.querySelector", {})


def test_fake_transport_dispatches_evaluate_by_expression_marker():
    transport = _fake({"Runtime.evaluate": json.dumps({"result": {"value": None}})})
    # Element expression (no marker) -> the method response.
    assert json.loads(transport.call("Runtime.evaluate", {"expression": "el()"})) == {
        "result": {"value": None}
    }
    # Metrics expression (marker) -> the metrics response.
    metrics = transport.call("Runtime.evaluate", {"expression": f"/* {METRICS_MARKER} */"})
    assert json.loads(metrics)["result"]["value"]["screenX"] == 0


# --------------------------------------------------------------------------
# Element lookup by text via Runtime.evaluate (the primary query path)
# --------------------------------------------------------------------------


def _rect_response(x, y, width, height):
    """A canned Runtime.evaluate result wrapping a getBoundingClientRect."""
    payload = {"x": x, "y": y, "width": width, "height": height}
    return json.dumps({"result": {"type": "object", "value": payload}})


def test_find_by_text_returns_centre_of_bounding_rect():
    transport = _fake({"Runtime.evaluate": _rect_response(100, 200, 80, 40)})
    client = CdpClient(transport)
    point = client.find_element("Save")
    assert point is not None
    assert (point.x, point.y) == (140, 220)
    assert point.method == "dom"


def test_screen_point_at_origin_scales_the_css_offset_by_dpr():
    # Independent derivation (CSSOM: screenX=0, no chrome): device offset is
    # simply css * dpr. css centre of rect(0,0,40,20) is (20, 10); dpr 2 -> (40, 20).
    transport = _fake(
        {"Runtime.evaluate": _rect_response(0, 0, 40, 20)},
        metrics=_metrics(
            screenX=0, screenY=0, outerW=800, outerH=600, innerW=800, innerH=600, dpr=2
        ),
    )
    client = CdpClient(transport)
    point = client.find_element("Save")
    assert point is not None
    assert (point.x, point.y) == (40, 20)


def test_screen_point_scales_the_whole_css_sum_not_just_the_offset():
    # Independent derivation from the CSSOM rule (screenX=100, chrome=1000-900=100,
    # css_x=30, dpr=1.5): (100 + 100 + 30) * 1.5 = 345.
    # Vertical: (50 + (800-700) + 30) * 1.5 = 270.
    # The earlier buggy formula (screenX + chrome + css*dpr) gives (245, 195);
    # a naive identity conversion gives (30, 30).
    transport = _fake(
        {"Runtime.evaluate": _rect_response(10, 20, 40, 20)},
        metrics=_metrics(
            screenX=100, screenY=50, outerW=1000, outerH=800, innerW=900, innerH=700, dpr=1.5
        ),
    )
    client = CdpClient(transport)
    point = client.find_element("Save")
    assert point is not None
    assert (point.x, point.y) == (345, 270)


def test_find_by_text_passes_needle_into_evaluated_expression():
    transport = _fake({"Runtime.evaluate": _rect_response(0, 0, 10, 10)})
    client = CdpClient(transport)
    client.find_element("Save")
    method, params = transport.calls[0]
    assert method == "Runtime.evaluate"
    assert "Save" in params["expression"]


def test_find_by_text_returns_none_when_expression_yields_null():
    # A clean miss for a natural-language target: the shadow-piercing text walk
    # is the only evaluate call, and no selector query is attempted.
    transport = _fake({"Runtime.evaluate": json.dumps({"result": {"type": "undefined"}})})
    client = CdpClient(transport)
    assert client.find_element("Nope") is None
    assert [m for m, _ in transport.calls] == ["Runtime.evaluate"]


def test_find_by_text_falls_back_to_dom_queryselector_for_selector_target():
    # An explicit selector-shaped target: the text walk misses, then
    # DOM.getDocument + querySelector locates a node and its box model.
    transport = _fake(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 9}),
            "DOM.getBoxModel": json.dumps({"model": {"content": [10, 20, 50, 20, 50, 60, 10, 60]}}),
        }
    )
    client = CdpClient(transport)
    point = client.find_element("#save")
    assert point is not None
    assert (point.x, point.y) == (30, 40)
    assert point.method == "dom"


def test_dom_selector_rung_sends_node_id_param_not_backend_node_id():
    # Review H1: the DOM rung's box model is addressed by `nodeId`.
    transport = _fake(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 9}),
            "DOM.getBoxModel": json.dumps({"model": {"content": [10, 20, 50, 20, 50, 60, 10, 60]}}),
        }
    )
    client = CdpClient(transport)
    client.find_element("#save")
    assert transport.calls_of("DOM.getBoxModel") == [{"nodeId": 9}]
    assert transport.calls_of("DOM.querySelector")[0]["selector"] == "#save"


def test_natural_language_button_never_becomes_a_css_selector():
    # Review M3: "button" must not select the first <button> on the page; the
    # text/name walk (and then AX) handle natural language.
    transport = _fake(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 5}),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 10, 0, 10, 10, 0, 10]}}),
        }
    )
    client = CdpClient(transport)
    assert client.find_element("button") is None
    assert "DOM.querySelector" not in [m for m, _ in transport.calls]


def test_dom_miss_for_selector_target_runs_one_expression_then_selector():
    # Review L4: the DOM-miss path is exactly one Runtime.evaluate (the text
    # walk) followed by the selector lookup — there is no second expression.
    transport = _fake(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps({"nodeId": 0}),
        }
    )
    client = CdpClient(transport)
    assert client.find_element("#nope") is None
    methods = [m for m, _ in transport.calls]
    assert methods == ["Runtime.evaluate", "DOM.getDocument", "DOM.querySelector"]
    evaluations = transport.calls_of("Runtime.evaluate")
    assert len(evaluations) == 1
    assert "shadowRoot" in evaluations[0]["expression"]


# --------------------------------------------------------------------------
# AX tree rung
# --------------------------------------------------------------------------


def _ax_node(name, backend_id):
    return {
        "nodeId": "2",
        "role": {"value": "button"},
        "name": {"value": name},
        **({"backendDOMNodeId": backend_id} if backend_id is not None else {}),
    }


def test_find_in_ax_tree_matches_by_accessible_name():
    ax_tree = json.dumps(
        {
            "nodes": [
                {"nodeId": "1", "role": {"value": "RootWebArea"}, "name": {"value": "Doc"}},
                _ax_node("Save", 42),
            ]
        }
    )
    transport = _fake(
        {
            "Accessibility.getFullAXTree": ax_tree,
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    client = CdpClient(transport)
    point = client.find_in_ax_tree("Save")
    assert point is not None
    assert (point.x, point.y) == (50, 25)
    assert point.method == "ax_tree"


def test_ax_rung_sends_backend_node_id_param_not_node_id():
    # Review H1: `AXNode.backendDOMNodeId` is a DOM.BackendNodeId, so the box
    # model must be requested with `backendNodeId`, never `nodeId`.
    transport = _fake(
        {
            "Accessibility.getFullAXTree": json.dumps({"nodes": [_ax_node("Save", 42)]}),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    client = CdpClient(transport)
    client.find_in_ax_tree("Save")
    assert transport.calls_of("DOM.getBoxModel") == [{"backendNodeId": 42}]


def test_ax_rung_converts_to_screen_coordinates():
    transport = _fake(
        {
            "Accessibility.getFullAXTree": json.dumps({"nodes": [_ax_node("Save", 42)]}),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        },
        metrics=_metrics(
            screenX=100, screenY=50, outerW=1000, outerH=800, innerW=900, innerH=700, dpr=1.5
        ),
    )
    client = CdpClient(transport)
    point = client.find_in_ax_tree("Save")
    assert point is not None
    # Independent derivation (css centre (50, 25)): (100 + 100 + 50) * 1.5 = 375;
    # (50 + 100 + 25) * 1.5 = 262.5 -> int truncates to 262.
    assert (point.x, point.y) == (375, 262)


def test_find_in_ax_tree_returns_none_on_no_name_match():
    ax_tree = json.dumps({"nodes": [_ax_node("Cancel", None)]})
    transport = _fake({"Accessibility.getFullAXTree": ax_tree})
    client = CdpClient(transport)
    assert client.find_in_ax_tree("Save") is None


def test_ax_match_without_backend_node_id_is_skipped():
    ax_tree = json.dumps(
        {"nodes": [{"nodeId": "3", "role": {"value": "StaticText"}, "name": {"value": "Save"}}]}
    )
    transport = _fake({"Accessibility.getFullAXTree": ax_tree})
    client = CdpClient(transport)
    assert client.find_in_ax_tree("Save") is None


# --------------------------------------------------------------------------
# Malformed replies: normalised to CdpError, never AttributeError/TypeError (M2)
# --------------------------------------------------------------------------


def test_non_object_evaluate_reply_is_a_protocol_error():
    transport = _fake({"Runtime.evaluate": json.dumps([1, 2])})
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_element("Save")


def test_non_object_ax_tree_reply_is_a_protocol_error():
    transport = _fake({"Accessibility.getFullAXTree": json.dumps([1, 2])})
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_in_ax_tree("Save")


def test_null_ax_tree_reply_is_a_protocol_error():
    transport = _fake({"Accessibility.getFullAXTree": "null"})
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_in_ax_tree("Save")


def test_ax_tree_without_nodes_list_is_a_protocol_error():
    transport = _fake({"Accessibility.getFullAXTree": json.dumps({"nodes": None})})
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_in_ax_tree("Save")


def test_non_object_query_selector_reply_is_a_protocol_error():
    transport = _fake(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps({"root": {"nodeId": 1}}),
            "DOM.querySelector": json.dumps([1, 2]),
        }
    )
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_element("#save")


def test_non_object_document_reply_is_a_protocol_error():
    transport = _fake(
        {
            "Runtime.evaluate": json.dumps({"result": {"type": "undefined"}}),
            "DOM.getDocument": json.dumps([1, 2]),
        }
    )
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_element("#save")


def test_non_object_box_model_reply_is_a_protocol_error():
    transport = _fake(
        {
            "Accessibility.getFullAXTree": json.dumps({"nodes": [_ax_node("Save", 42)]}),
            "DOM.getBoxModel": json.dumps([1, 2]),
        }
    )
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_in_ax_tree("Save")


def test_malformed_viewport_metrics_is_a_protocol_error():
    # A metrics reply lacking the needed keys must not fabricate a point.
    transport = _fake(
        {"Runtime.evaluate": _rect_response(0, 0, 10, 10)},
        metrics=json.dumps({"result": {"type": "object", "value": {"screenX": 1}}}),
    )
    client = CdpClient(transport)
    with pytest.raises(CdpError):
        client.find_element("Save")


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


def test_discover_page_websocket_url_rejects_foreign_json_object():
    # Something other than Chrome answered with a JSON object instead of a list.
    opener = lambda url: json.dumps({"hello": "world"})  # noqa: E731
    with pytest.raises(CdpError) as excinfo:
        discover_page_websocket_url(port=9222, opener=opener)
    assert "not a JSON list" in str(excinfo.value)


def test_discover_page_websocket_url_rejects_list_of_non_objects():
    opener = lambda url: json.dumps([1, 2, 3])  # noqa: E731
    with pytest.raises(CdpError):
        discover_page_websocket_url(port=9222, opener=opener)
