"""Guards the frozen contracts. If these fail, every other ticket is at risk."""

from thera.contracts import (
    TIER1_TOOLS,
    TIER2_ONLY_TOOLS,
    ActionSequence,
    GroundingMethod,
    GroundingResult,
    HudState,
    InterruptLabel,
    Step,
    StepResult,
)


def test_screenshot_is_not_a_tier1_tool():
    assert "screenshot" not in TIER1_TOOLS
    assert "screenshot" in TIER2_ONLY_TOOLS


def test_amend_is_not_an_interrupt_label():
    assert [lbl.value for lbl in InterruptLabel] == [
        "abort",
        "steer",
        "enqueue",
        "ignore",
    ]


def test_step_result_ok_semantics():
    ok = StepResult(step=Step("bash", {"command": "true"}), exit_code=0)
    assert ok.ok
    failed = StepResult(step=Step("bash", {"command": "false"}), exit_code=1)
    assert not failed.ok
    no_grounding = StepResult(
        step=Step("gui_click", {"target": "Save"}),
        exit_code=0,
        reason="no_grounding",
    )
    assert not no_grounding.ok


def test_action_sequence_defaults():
    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://example.com"})])
    assert seq.confidence == 1.0
    assert seq.rationale == ""


def test_grounding_result_absent_has_no_method():
    missing = GroundingResult(found=False)
    assert missing.method is None
    found = GroundingResult(found=True, x=10, y=20, method=GroundingMethod.DOM)
    assert found.method is GroundingMethod.DOM


def test_hud_states_are_frozen():
    assert [s.value for s in HudState] == [
        "listening",
        "executing",
        "trying_again",
        "stopped",
        "done",
    ]
