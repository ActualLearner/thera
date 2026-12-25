"""The planner against a pretend server: what it sends, and what it makes of the answers."""

import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from tests.world import FIREFOX_WINDOW, NOTES_WINDOW, snapshot
from thera.errors import ProviderError
from thera.plan import ACTIONS, MAX_STEPS, Step
from thera.planner import SYSTEM_PROMPT, Attempt, Planner, PlannerSetup
from thera.protocol import StepView, Turn

GROQ = "https://api.groq.com/openai/v1"
KEY = "gsk_made_up_key_for_tests"


def completion(content: object) -> httpx.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def problem(status: int, message: str = "", code: str = "", **headers: str) -> httpx.Response:
    body = {"error": {"message": message, "code": code}}
    return httpx.Response(status, json=body, headers=headers)


STEPS = [{"action": "open_app", "target": "Notes"}]
ANSWER = {"reply": "Opening it.", "steps": STEPS}


class Server:
    """Answers with the prepared responses, in order; the last one again and again."""

    def __init__(self) -> None:
        self.answers: list[httpx.Response | Exception] = [completion(ANSWER)]
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


@pytest.fixture
def server() -> Server:
    return Server()


Make = Callable[..., Planner]


@pytest.fixture
async def planner_for(server: Server) -> AsyncIterator[Make]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:

        def make(
            url: str = GROQ, key: str = KEY, now: Callable[[], float] = lambda: 0.0, **more: Any
        ) -> Planner:
            setup = PlannerSetup(url, "openai/gpt-oss-20b", key, **more)
            return Planner(lambda: setup, client, now)

        yield make


async def test_a_goal_becomes_a_plan(server: Server, planner_for: Make) -> None:
    plan = await planner_for().plan("open my notes", snapshot(NOTES_WINDOW))
    assert plan.steps == [Step("open_app", "Notes")]
    body = server.bodies[0]
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["messages"][1]["content"].endswith("Goal: open my notes")
    assert server.requests[0].headers["authorization"] == f"Bearer {KEY}"


def test_the_prompt_explains_every_action() -> None:
    assert [action for action in ACTIONS if action not in SYSTEM_PROMPT] == []


async def test_window_titles_stay_here_when_the_user_says_so(
    server: Server, planner_for: Make
) -> None:
    desktop = snapshot(FIREFOX_WINDOW)
    did = [StepView(f"Switch to {FIREFOX_WINDOW.title}", "done")]
    earlier = [Turn("1", "show me the offers", 1_700_000_000.0, state="done", steps=did)]
    await planner_for().plan("hi", desktop, earlier)
    await planner_for(share_titles=False).plan("hi", desktop, earlier)
    shared, private = (body["messages"][1]["content"] for body in server.bodies)
    assert FIREFOX_WINDOW.title in shared
    assert FIREFOX_WINDOW.title not in private
    assert "firefox" in private
    assert f"“show me the offers” → done: Switch to {FIREFOX_WINDOW.title}" in shared
    assert "“show me the offers” → done" in private


async def test_the_home_folder_and_user_name_are_not_sent(
    server: Server, planner_for: Make
) -> None:
    desktop = snapshot(NOTES_WINDOW)
    await planner_for().plan("hi", desktop)
    assert str(desktop.home) not in server.requests[0].content.decode()


async def test_a_second_try_says_what_went_wrong(server: Server, planner_for: Make) -> None:
    attempt = Attempt(("open_app Notes",), "open_app Gimp", "No app called “Gimp” is installed.")
    await planner_for().plan("edit", snapshot(), attempt=attempt)
    message = server.bodies[0]["messages"][1]["content"]
    assert "Done: open_app Notes. Failed: open_app Gimp" in message


async def test_a_full_model_hands_over_and_rests(server: Server, planner_for: Make) -> None:
    now = 0.0
    planner = planner_for(now=lambda: now)
    server.answers = [problem(429, "Rate limit", **{"retry-after": "120"}), completion(ANSWER)]
    await planner.plan("one", snapshot())
    await planner.plan("two", snapshot())
    now = 121.0
    await planner.plan("three", snapshot())
    models = [body["model"].removeprefix("openai/") for body in server.bodies]
    assert models == ["gpt-oss-20b", "gpt-oss-120b", "gpt-oss-120b", "gpt-oss-20b"]


@pytest.mark.parametrize(
    "gone",
    [
        problem(404, "The model does not exist", "model_not_found"),
        problem(400, "The model has been decommissioned", "model_decommissioned"),
    ],
)
async def test_a_retired_model_hands_over(
    server: Server, planner_for: Make, gone: httpx.Response
) -> None:
    server.answers = [gone, completion(ANSWER)]
    assert (await planner_for().plan("hi", snapshot())).reply == "Opening it."


async def test_other_servers_get_no_stand_in_model(server: Server, planner_for: Make) -> None:
    server.answers = [problem(404, "model not found")]
    with pytest.raises(ProviderError, match=r"localhost no longer offers this model"):
        await planner_for("http://localhost:11434/v1", key="").plan("hi", snapshot())
    assert len(server.requests) == 1
    assert "authorization" not in server.requests[0].headers
    assert "reasoning_effort" not in server.bodies[0]


async def test_a_server_without_schemas_gets_plain_json_mode(
    server: Server, planner_for: Make
) -> None:
    server.answers = [
        problem(400, "json_schema is not supported"),
        completion(f"```json\n{json.dumps(ANSWER)}\n```"),
    ]
    plan = await planner_for("http://localhost:11434/v1").plan("hi", snapshot())
    assert plan.reply == "Opening it."
    assert server.bodies[1]["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    ("answer", "kind", "words"),
    [
        (problem(401), "rejected", "Groq did not accept the key"),
        (problem(429, **{"retry-after": "7200"}), "limited", "in about 2 hours"),
        (problem(503), "unreachable", "Groq is having problems (HTTP 503)"),
        (httpx.ConnectError("no route"), "unreachable", "Check your internet connection"),
        (httpx.ReadTimeout("slow"), "unreachable", "took too long"),
        (httpx.Response(200, text="<html>"), "bad_answer", "makes no sense"),
        (httpx.Response(200, json={"choices": []}), "bad_answer", "not a plan"),
        (completion("I cannot do that"), "bad_answer", "not a plan"),
        (
            completion({"reply": "", "steps": [{"action": "sudo", "target": ""}]}),
            "bad_answer",
            "not a plan",
        ),
        (
            completion({"reply": "", "steps": STEPS * (MAX_STEPS + 1)}),
            "bad_answer",
            "Split it up",
        ),
    ],
)
async def test_every_problem_is_named(
    server: Server, planner_for: Make, answer: httpx.Response | Exception, kind: str, words: str
) -> None:
    server.answers = [answer]
    with pytest.raises(ProviderError) as caught:
        await planner_for().plan("hi", snapshot())
    assert caught.value.problem == kind
    assert words in str(caught.value)


async def test_a_missing_key_is_noticed_without_a_request(
    server: Server, planner_for: Make
) -> None:
    with pytest.raises(ProviderError, match="Add a Groq key"):
        await planner_for(key="").plan("hi", snapshot())
    assert server.requests == []


async def test_the_key_never_shows_up_in_a_message(server: Server, planner_for: Make) -> None:
    server.answers = [problem(400, f"bad header: Bearer {KEY}")]
    with pytest.raises(ProviderError) as caught:
        await planner_for().plan("hi", snapshot())
    assert KEY not in str(caught.value)


async def test_the_list_of_models_leaves_out_those_that_cannot_plan(
    server: Server, planner_for: Make
) -> None:
    names = ["whisper-large-v3", "openai/gpt-oss-20b", "meta/llama-guard-4", "a/chat"]
    server.answers = [httpx.Response(200, json={"data": [{"id": name} for name in names]})]
    assert await planner_for().models() == ["a/chat", "openai/gpt-oss-20b"]
    server.answers = [httpx.Response(200, json={"models": []})]
    with pytest.raises(ProviderError):
        await planner_for().models()
