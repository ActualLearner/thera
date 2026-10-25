"""Tier 1 — Fast Intent Path: transcript (+ PC profile) -> ActionSequence.

Nemotron-Nano via Nebius Token Factory, reached over httpx at the OpenAI-shaped
chat-completions route implied by `.env.example`. The model returns JSON, which
we parse and then validate against the frozen Tier-1 tool allowlist.

Design notes:
  * The HTTP client is injectable so tests never touch the network.
  * `validate_sequence` is the single schema gate; it rejects anything outside
    `TIER1_TOOLS` — notably `screenshot`, which is Tier-2-only (ADR-0006).
  * The model id is read from NEBIUS_TIER1_MODEL with a default, never a
    hardcoded id we cannot verify (the exact Nano id is unconfirmed).
  * Tier 2 is not built here: a planning failure raises PlannerError and stops.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Protocol, cast

import httpx

from thera.contracts import TIER1_TOOLS, ActionSequence, Step, Tool
from thera.memory.search import MemorySearchService

#: Sensible default model alias. Nebius Token Factory resolves these; if the id
#: drifts, set NEBIUS_TIER1_MODEL. We do not hardcode a dated snapshot.
DEFAULT_TIER1_MODEL = "nvidia/nemotron-nano"

#: Chat-completions suffix appended to NEBIUS_BASE_URL.
CHAT_COMPLETIONS_PATH = "/chat/completions"

#: Wall-clock budget for a Tier-1 plan. Well above the <500ms target so a slow
#: plan is measured, not aborted mid-flight; the number is the point.
DEFAULT_PLAN_TIMEOUT_S = 20.0


class PlannerError(RuntimeError):
    """Tier 1 could not produce a valid ActionSequence.

    Ticket 1 does not escalate — the caller reports this failure.
    """


class _HttpClient(Protocol):
    def post(self, url: str, **kwargs: Any) -> Any: ...


_ALLOWED_TOOLS_LINE = (
    "Allowed tools: " + ", ".join(sorted(TIER1_TOOLS)) + "."
)

_SYSTEM_PROMPT = """\
You are Thera's Tier-1 planner. Convert the user's spoken request into a
minimal, ordered ActionSequence of deterministic OS steps.

Respond with JSON only, matching:
{"steps": [{"tool": <tool>, "args": {...}}], "confidence": <0..1>, "rationale": "<short>"}

""" + _ALLOWED_TOOLS_LINE + """
Rules:
- Use the fewest steps that achieve the goal.
- Wire shapes (args):
  - xdg-open: {"target": "<url-or-path>"}
  - xdotool: {"action": "key"|"type"|"mousemove"|"click"|"windowactivate", ...}
    with {"key": "ctrl+s"} for key, {"text": "..."} for type,
    {"x": <int>, "y": <int>} for mousemove, {"button": <int>} for click, and
    {"window": "<x11-window-id>"} for windowactivate
  - wmctrl: {"action": "activate"|"close"|"minimize"|"maximize"|"move"|"resize",
    "window": "<id-or-title>", ...} with {"x", "y"} for move and
    {"width", "height"} for resize
  - bash: {"command": "<single command>"} — a small deny-by-default allow-list
    applies; chaining, substitution and redirection are rejected
  - gui_click: {"target": "<visible label>", "window_hint": "<title substring>"}
  - memory_search: {"query": "<keywords>"} — planning-time recall. When the user
    references a past turn or a date outside the Live Window/Compact Summary,
    a memory_search result (or an explicit no-result note) is supplied in the
    user message; use it and never invent an episode.
- Never use a tool outside the allowed list. Never emit a screenshot step.
- If the request is ambiguous, return your best single-step guess with a low
  confidence rather than an empty sequence."""


def _strip_code_fence(text: str) -> str:
    """Models sometimes wrap JSON in ```json ... ``` despite instructions."""
    text = text.strip()
    fence = re.match(r"^```[a-zA-Z]*\s*(.*?)\s*```$", text, re.DOTALL)
    if fence:
        return fence.group(1).strip()
    return text


def validate_sequence(sequence: ActionSequence) -> ActionSequence:
    """Schema gate. Rejects empty sequences and any tool outside TIER1_TOOLS.

    `screenshot` is a member of TIER2_ONLY_TOOLS and therefore fails here, which
    is exactly the guarantee the Vision Gate (ADR-0006) depends on.
    """
    if not sequence.steps:
        raise PlannerError("ActionSequence has no steps")

    for index, step in enumerate(sequence.steps):
        if step.tool not in TIER1_TOOLS:
            raise PlannerError(
                f"step {index}: tool {step.tool!r} is not allowed for Tier 1"
            )
        if not isinstance(step.args, dict):
            raise PlannerError(f"step {index}: args must be an object")

    if not 0.0 <= sequence.confidence <= 1.0:
        raise PlannerError(f"confidence {sequence.confidence!r} outside [0, 1]")

    return sequence


class Tier1Planner:
    """Nemotron-Nano-backed planner. One HTTP call per transcript."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        http_client: _HttpClient | None = None,
        timeout: float = DEFAULT_PLAN_TIMEOUT_S,
        memory: MemorySearchService | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("NEBIUS_API_KEY", "")
        self.base_url = (
            base_url
            if base_url is not None
            else os.getenv("NEBIUS_BASE_URL", "https://api.tokenfactory.nebius.com/v1")
        )
        self.model = (
            model
            if model is not None
            else os.getenv("NEBIUS_TIER1_MODEL", DEFAULT_TIER1_MODEL)
        )
        self.timeout = timeout
        self._http = http_client or httpx.Client(timeout=timeout)
        self._memory = memory

    # -- public API --------------------------------------------------------

    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        """Plan a transcript into a validated ActionSequence.

        Raises PlannerError on any failure — missing credentials, transport
        error, malformed model JSON, or schema violation.

        When a :class:`MemorySearchService` is injected, the deterministic
        implicit trigger runs first and its hits/miss note are folded into the
        user message. Memory is a data seam: a failed recall is already a
        labelled ``SearchMiss`` and never turns planning into a crash.
        """
        if not self.api_key:
            raise PlannerError(
                "NEBIUS_API_KEY is not set; cannot call Nebius Token Factory"
            )

        memory_context = (
            self._memory.planning_context(transcript)
            if self._memory is not None
            else None
        )
        request_body = self._build_request(transcript, pc_profile, memory_context)
        try:
            response = self._post(request_body)
        except PlannerError:
            raise
        except Exception as exc:  # network/transport/timeout
            raise PlannerError(f"Tier 1 request failed: {exc}") from exc

        content = self._extract_content(response)
        sequence = self._parse_sequence(content)
        return validate_sequence(sequence)

    # -- internals ---------------------------------------------------------

    def _build_request(
        self,
        transcript: str,
        pc_profile: dict | None,
        memory_context: str | None = None,
    ) -> dict:
        user_content = transcript
        if pc_profile is not None:
            user_content = (
                f"{transcript}\n\n"
                f"PC profile (installed apps and capabilities):\n"
                f"{json.dumps(pc_profile, ensure_ascii=False)}"
            )
        if memory_context:
            user_content = f"{user_content}\n\n{memory_context}"
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }

    def _post(self, request_body: dict) -> Any:
        url = self.base_url.rstrip("/") + CHAT_COMPLETIONS_PATH
        response = self._http.post(
            url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=request_body,
        )
        status = getattr(response, "status_code", 200)
        if status >= 400:
            raise PlannerError(f"Nebius returned HTTP {status}")
        return response

    @staticmethod
    def _extract_content(response: Any) -> str:
        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
        except Exception as exc:
            raise PlannerError(f"unexpected response shape: {exc}") from exc
        if not isinstance(content, str):
            # plan() promises malformed model output becomes PlannerError; a
            # null/object content would otherwise escape as AttributeError /
            # TypeError from _strip_code_fence downstream.
            raise PlannerError(
                f"model returned non-string content: {type(content).__name__}"
            )
        return content

    @staticmethod
    def _parse_sequence(content: str) -> ActionSequence:
        raw = _strip_code_fence(content)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PlannerError(f"model did not return valid JSON: {exc}") from exc

        if not isinstance(data, dict) or "steps" not in data:
            raise PlannerError("model JSON missing 'steps'")

        raw_steps = data["steps"]
        if not isinstance(raw_steps, list):
            raise PlannerError(
                f"model JSON 'steps' must be a list, got {type(raw_steps).__name__}"
            )

        # Validate field types explicitly: a non-string `tool` would pass Step
        # construction and explode later in validate_sequence with an
        # unhashable-type TypeError instead of a PlannerError.
        steps: list[Step] = []
        for item in raw_steps:
            if not isinstance(item, dict):
                raise PlannerError(
                    f"malformed step in model JSON: expected object, "
                    f"got {type(item).__name__}"
                )
            tool = item.get("tool")
            args = item.get("args", {})
            if not isinstance(tool, str):
                raise PlannerError(
                    "malformed step in model JSON: 'tool' must be a string, "
                    f"got {type(tool).__name__}"
                )
            if not isinstance(args, dict):
                raise PlannerError(
                    "malformed step in model JSON: 'args' must be an object"
                )
            # The Literal tool set is enforced downstream by
            # validate_sequence; parse time only guarantees the value is a
            # string, so this cast documents that contract split instead of
            # adding a second, differently-worded rejection here.
            steps.append(Step(tool=cast(Tool, tool), args=args))

        return ActionSequence(
            steps=steps,
            confidence=float(data.get("confidence", 1.0)),
            rationale=str(data.get("rationale", "")),
        )
